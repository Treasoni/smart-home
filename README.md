# smart-home

智能家居项目的开发仓库。目前已配置 Codex 和 Claude Code 共用的规则、技能与任务文档。家庭设备和运行数据保留在本地。

## 首次使用

在项目根目录使用 Python 3.10 或更高版本。以下命令以 Python 3.12 为例。

```sh
python3.12 .ai/agent.py sync
python3.12 .ai/agent.py doctor
python3.12 .ai/agent.py check
```

首次同步会按版本锁获取并校验 Rulesync，生成当前机器的客户端配置。重新加载客户端后，从[任务表](docs/ai/tasks.md)和[进度](docs/ai/progress.md)接手工作。修改共享规则时请参考[同步指南](.ai/guides/sync.md)。

## 提交前检查

新文件默认被 Git 忽略。需要共享时，先确认文件不含私人信息，再在 [.gitignore](.gitignore) 中按路径放行。例如，若新增一份已脱敏的示例，可加入 `!/examples/config.example.yaml`。

已跟踪文件的修改仍会被 Git 记录。用 `git diff --cached` 检查待提交内容，尤其是共享文档和配置。请将令牌、设备标识、家庭地址、真实配置、备份和日志留在本地。

模板来源与许可见[第三方许可](THIRD_PARTY_NOTICES.md)。
