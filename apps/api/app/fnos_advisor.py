"""Optional advice. Only local logic may test, activate or authorize a source."""
import asyncio
import json
import re
import time
from urllib.parse import unquote, urlsplit

from . import catalog, fnos_model, fnos_sites, fnos_sources, providers
from .fnos_catalog import Card

_FAILURES = (ValueError, OSError, RecursionError)
_PARAMETERS = {"q", "query", "kw", "wd", "word", "s", "keyword", "keywords", "search", "searchword", "search_query"}
_PLUGINS = ("pansearch", "panta", "jikepan")
_INDEX = '只返回一个 JSON 对象 {"index":0}，index 为选项从 0 开始的编号。无法判断时用 null。'


class DiscoveryError(ValueError):
    """Safe to display without disclosing remote messages or connection details."""


async def _chat(config: dict, prompt: str, data: list, *, batch: bool = False) -> dict:
    """A batch is reserved for the explicitly authorized native file-name classifier."""
    body = {"model": config["model"], "messages": [
        {"role": "system", "content": prompt},
        {"role": "user", "content": json.dumps(data, separators=(",", ":"))},
    ]}
    endpoint = fnos_model.endpoint(config["url"])
    if urlsplit(endpoint).hostname == fnos_model.DEEPSEEK:
        # Only the official endpoint gets vendor-specific parameters. Avoid a
        # second billed request on error or retrying with a different model.
        body.update(response_format={"type": "json_object"}, thinking={"type": "disabled"})
        if "json" not in prompt.lower():
            body["messages"][0]["content"] += " 只返回 JSON 对象。"
    async with asyncio.timeout(48 if batch else 32):
        raw = await fnos_sites.fetch(endpoint, payload=body, token=config["key"],
                                    **({"batch": True} if batch else {}))
    try:
        reply = json.loads(raw)
        if not isinstance(reply, dict) or reply.get("error"):
            raise ValueError
        content = reply["choices"][0]["message"]["content"]
        if not isinstance(content, str) or len(content) > 16384:
            raise ValueError
        # Some compatible gateways wrap one JSON object in Markdown. Do not
        # accept any surrounding explanation, a second result, or reasoning.
        fenced = re.fullmatch(r"\s*```(?:json)?\s*(\{.*\})\s*```\s*", content, re.I | re.S)
        result = json.loads(fenced[1] if fenced else content)
        if not isinstance(result, dict):
            raise ValueError
        return result
    except (TypeError, KeyError, IndexError, ValueError, RecursionError):
        raise DiscoveryError("服务已响应，但格式不兼容。请检查 Chat Completions 接口能否输出 JSON 对象。") from None


async def check_connection(config: dict):
    """Exercise the same JSON response contract as recommendations using a fixed fixture."""
    result = await _chat(config, "请选择唯一的选项。" + _INDEX, [{"kind": "json"}])
    if len(result) != 1 or type(result.get("index")) is not int or result["index"] != 0:
        raise DiscoveryError("服务已响应，但格式不兼容。已收到 JSON，模型未按固定样例返回结果。")


async def _pick(config: dict, prompt: str, options: list[dict]) -> int | None:
    if not config or not options:
        return None
    try:
        choice = await _chat(config, prompt + _INDEX, options)
    except _FAILURES:
        return None
    index = choice.get("index")
    if len(choice) == 1 and type(index) is int and 0 <= index < len(options):
        return index
    return None


async def choose(config: dict, options: list[dict]) -> int | None:
    """The model can only point to an existing same-origin form."""
    forms = []
    for rule in options:
        param = rule.get("parameter", "").lower()
        forms.append({"kind": "json" if rule.get("kind") == "json" else "html",
                      "parameter": param if param in _PARAMETERS else "other"})
    return await _pick(config, "选择最可能用于片名搜索的查询参数。", forms)


def _features(card: Card, item: fnos_sources.Candidate) -> dict:
    drive = item.key.partition(":")[0]
    # Discovery already checked eligibility. Limit quality hints to the requested episode.
    text = "\n".join([item.label, *item.files])
    selected = []
    if card.episode is not None:
        for path in item.files:
            markers = catalog.EPISODE.findall(path) + catalog.CHINESE_EPISODE.findall(path)
            if (card.season, card.episode) in {(int(s), int(e)) for s, e in markers}:
                selected.append(path)
    hints = "\n".join(selected) if card.episode is not None else text
    quality = "UHD" if re.search(r"(?i)\b(?:2160p|4k|uhd)\b", hints) else (
        "HD" if re.search(r"(?i)\b(?:1080p|720p|hd)\b", hints) else "unknown")
    return {"drive": drive if drive in providers.DRIVES else "other",
            "year_match": bool(card.year and card.year in fnos_sources._YEAR.findall(text.replace(card.title, ""))),
            "episode_match": bool(selected), "manifest": bool(item.files), "quality": quality}


async def recommend(config: dict, card: Card, candidates: list[fnos_sources.Candidate]) -> tuple[int, str] | None:
    """Give a review hint only. Never modify the evidence or verdict."""
    if not config:
        return None
    eligible = [(i, _features(card, item)) for i, item in enumerate(candidates)
                if item.verdict == "review" and (item.expires_at is None or item.expires_at > time.time())]
    pick = await _pick(config, "优先选择年份、季集符合且有文件清单的候选，其次考虑片源清晰度。",
                       [features for _, features in eligible])
    if pick is None:
        return None
    index, features = eligible[pick]
    facts = [message for key, message in (("year_match", "标有目标年份"), ("episode_match", "标有目标季集"),
                                          ("manifest", "附文件清单")) if features[key]]
    if features["quality"] != "unknown":
        facts.append("标有 " + features["quality"])
    if not facts:
        return None
    return index, "AI 建议先核对这条分享。" + "、".join(facts) + "，仍需检查实际文件。"


def _suggestion(row: dict, ai: bool, reason: str) -> dict:
    kind = row.get("kind", "auto")
    if kind == "plugin":
        plugin = row.get("plugin")
        if ai or not isinstance(plugin, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,31}", plugin):
            raise ValueError
        url = parameter = ""
        name = "PanSou · " + plugin if len(plugin) <= 31 else plugin
    else:
        url, parameter = row.get("url"), row.get("parameter", "")
        if (kind not in ("auto", "html", "json") or not isinstance(url, str)
                or not url.isprintable() or len(url) > 512 or not isinstance(parameter, str)
                or parameter and not re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]{0,31}", parameter)):
            raise ValueError
        url = fnos_sites.public_url(url)
        plugin = ""
        name = urlsplit(url).hostname[:40]
    if not ai and isinstance(row.get("name"), str) and re.fullmatch(r"[\w ·.-]{1,40}", row["name"]):
        name = row["name"].strip() or name
    return {"name": name, "url": url, "plugin": plugin, "kind": kind, "parameter": parameter, "reason": reason}


def _suggestions(data, reason: str, *, key: str = "", ai: bool = False) -> list[dict]:
    rows = data.get("sources") if isinstance(data, dict) else data
    if not isinstance(rows, list):
        raise ValueError
    suggestions = []
    for row in rows[:100]:
        if not isinstance(row, dict):
            continue
        try:
            result = _suggestion(row, ai, reason)
        except ValueError:
            continue
        if key and any(key in unquote(value) for value in result.values()):
            continue
        suggestions.append(result)
    return suggestions


async def discover(config: dict | None, catalog: str, title: str) -> list[dict]:
    """Return unverified proposals only. The separate admin probe owns the test title."""
    del title
    suggestions = []
    if catalog:
        try:
            raw = await fnos_sites.fetch(fnos_sites.public_url(catalog))
            suggestions = _suggestions(json.loads(raw), "共享目录推荐，请先试搜。")
            if not suggestions:
                raise ValueError
        except _FAILURES:
            raise DiscoveryError("共享目录读取失败，请核对 HTTPS 地址和目录格式。") from None
    if config:
        try:
            data = await _chat(config, '推荐最多五个允许公开检索授权网盘分享的搜索站点。仅返回 JSON 对象 '
                               '{"sources":[{"kind":"html","url":"https://example.org/search","parameter":"q"}]}。'
                               '网址不含凭据、查询和片段，kind 仅允许 html、json 或 auto。不能确认时返回空列表。', [])
            proposals = _suggestions(data, "AI 建议，站点和权限尚未核实。", key=config["key"], ai=True)
            suggestions.extend(proposals[:5])
        except _FAILURES:
            if not suggestions:
                raise DiscoveryError("AI 推荐暂不可用，请检查模型设置或使用共享目录。") from None
            for item in suggestions:
                item["reason"] = "AI 暂不可用，已采用共享目录。请先试搜。"
    if not catalog:
        suggestions.extend(_suggestions([{"kind": "plugin", "plugin": name} for name in _PLUGINS],
                                        "PanSou 插件示例，请先确认服务已安装并启用。"))
    unique = {}
    for item in suggestions:
        unique.setdefault((item["url"], item["parameter"], item["plugin"]), item)
    return list(unique.values())[:10]
