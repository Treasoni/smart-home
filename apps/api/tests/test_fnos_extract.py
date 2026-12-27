"""Only attributed, unambiguous videos can leave an isolated collection."""
from pathlib import PurePosixPath

import pytest

from app.fnos_catalog import Card
from app.fnos_drive import File
from app.fnos_extract import matches, suggested_name


EPISODE = Card(id="sample-orbit", kind="tv", title="回声航线", year="2026", season=2, episode=13)
MOVIE = Card(id="sample-autumn", kind="movie", title="第七个秋天", year="2025")


def entry(path):
    return File("demo", PurePosixPath(path).name, 1200000, path)


@pytest.mark.parametrize(("card", "path"), [
    (EPISODE, "合集/回声航线.2026.S02E13.1080p.mp4"),
    (EPISODE, "回声航线.2026/Season 02/回声航线.S02E13.4K.mkv"),
    (EPISODE, "回声航线 (2026)/回声航线第2季第13集.国语.高清.mkv"),
    (EPISODE, "回声航线.2026.s02.e13.WEB-DL.x265.mp4"),
    (EPISODE, "回声航线.2026.S02E13.2160p.H.265.HDR10.mkv"),
    (MOVIE, "合集/第七个秋天 (2025).1080p.MKV"),
    (MOVIE, "第七个秋天 2025/第七个秋天.4K.mkv"),
    (MOVIE.model_copy(update={"title": "1917", "year": "2019"}), "1917.2019.1080p.mkv"),
])
def test_matching_original_names_do_not_need_renaming(card, path):
    file = entry(path)
    assert matches(card, file)
    assert suggested_name(card, file) == file.name


@pytest.mark.parametrize("path", [
    "回声航线.2026/Season 02/E13.mkv",
    "回声航线.2026 第2季/第13集.mkv",
    "分享/回声航线 (2026)/第 2 季/13.mkv",
    "回声航线 2026/S02E13.1080p.mkv",
    "回声航线.2026/S02/EP013.mkv",
    "回声航线.2026/Season 02/回声航线.E13.mkv",
    "回声航线.2026/第二季/第十三集.mkv",
    "回声航线 (2026) 第二季全集/13.1080p.mkv",
])
def test_bare_stems_require_identity_to_be_preserved_at_destination(path):
    file = entry(path)
    assert not matches(EPISODE, file)
    assert suggested_name(EPISODE, file) == "回声航线.2026.S02E13.mkv"


@pytest.mark.parametrize("path", [
    "回声航线.2026/S01/E13.mkv", "回声航线.2026/S02/E14.mkv",
    "回声航线.2026/E13.mkv", "回声航线/第2季/第13集.mkv",
    "其他剧.2026/Season 02/E13.mkv", "回声航线.2026/其他剧/S02E13.mkv",
    "回声航线.2026/Season 02/别的剧.S02E13.mkv", "回声航线.2026/Season 02/第13集.片段.mkv",
    "回声航线.2026/S02/E13-E14.mkv", "回声航线.2026/S02/13-14.mkv",
    "回声航线.2026/S02/S01E13.mkv", "回声航线.2026/S01/回声航线.2026.S02E13.mkv",
    "第1季/回声航线.2026.S02E13.mkv", "回声航线.2026.S02E13-14.mkv",
    "第一季/回声航线.2026.S02E13.mkv", "回声航线.2026/第二季/第十四集.mkv",
    "第十二季/回声航线.2026.S02E13.mkv", "特别篇/回声航线.2026.S02E13.mkv",
    "回声航线.2026.S02E13E14.mkv", "回声航线.2026.S02E13 + 第13集.mp4",
    "回声航线.2026.第2季第13-14集.mp4", "回声航线.2026.S02E13.上.mkv",
    "回声航线.2026/Specials/S02E13.mkv", "回声航线.2026.S02E13.混剪.mkv",
    "预告/回声航线.2026.S02E13.1080p.mp4", "回声航线.2026.S02E13.sample.mkv",
    "花絮/回声航线.2026/S02E13.mkv", "番外/回声航线.2026/S02E13.mkv",
    "回声航线.2026.S02E13.mkv.exe", "回声航线.2026.S02E13.srt",
    "回声航线.2026.S02E13.mkv.mp4", "回声航线.2026.S02E13.2023.mkv",
    "回声航线.S02E13.mkv", "回声航线2.2026.S02E13.mkv", "回声航线.2.2026.S02E13.mkv",
    "2025/回声航线.2026.S02E13.mkv", "2026/S02/E13.mkv",
])
def test_conflicting_or_incomplete_episode_evidence_is_ignored(path):
    assert suggested_name(EPISODE, entry(path)) is None


@pytest.mark.parametrize("path", [
    "第七个秋天.2025.续集.mkv", "第七个秋天.2025.II.mkv", "第七个秋天 2.2025.mkv",
    "第七个秋天 2025/其他影片.mkv", "第七个秋天 2025/正片.mkv", "第七个秋天.2025.第13集.mkv",
    "第七个秋天.2025.S02E13.mkv", "Season 02/第七个秋天.2025.mkv", "第七个秋天.2025.预告.mkv",
    "第七个秋天.2025.解说.mkv", "第七个秋天.mkv", "第七个秋天.2024.mkv",
])
def test_movies_require_an_exact_name_and_year(path):
    assert suggested_name(MOVIE, entry(path)) is None


@pytest.mark.parametrize("prefix", [
    "/", "../", "合集/./", "合集//", "..\\", "C:/", "%2e%2e/", "%252e/", "a%2fb/",
    "．．/", "非法／目录/", "控制\n字符/", "\u202e/", "a/b/c/d/e/", ".hidden/",
])
def test_path_is_relative_and_bounded(prefix):
    assert suggested_name(EPISODE, entry(prefix + "回声航线.2026.S02E13.mkv")) is None


def test_no_implicit_whole_series_or_inconsistent_file_metadata():
    name = "回声航线.2026.S02E13.mkv"
    assert not matches(EPISODE.model_copy(update={"season": None, "episode": None}), entry(name))
    assert not matches(EPISODE, File("demo", name, 100, "其他名称.mkv"))
    assert not matches(EPISODE, File("demo", name, 0))
    assert not matches(EPISODE, File("demo", name, -1))


def test_two_versions_stay_distinct_and_other_episodes_are_excluded():
    names = ["回声航线.2026.S02E13.1080p.mp4", "回声航线.2026.S02E13.4K.mkv", "回声航线.2026.S02E12.4K.mkv"]
    assert [f.name for f in map(entry, names) if matches(EPISODE, f)] == names[:2]
