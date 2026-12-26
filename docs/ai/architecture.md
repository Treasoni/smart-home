# 项目架构

## 技术栈

项目协作工具依赖 Python 3.10+ 和 Git。Rulesync 版本由 `.ai/rulesync.lock.json` 固定。

## 目录与模块

Rulesync 从 `.ai/` 读取共享规则和技能，根据 `rulesync.jsonc` 生成 Codex、Claude Code 入口和本机设置。任务和进度保存在 `docs/ai/`，个人学习记录与工作流运行记录保留在本地。

## 扩展与验证

运行 `python3.12 .ai/agent.py check` 检查配置和交接文档。公共配置维护见[同步指南](../../.ai/guides/sync.md)。
