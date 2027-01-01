# Skill Invocation

## 技能列表
<!-- skill-registry:managed ["atk-frontend-design","digest","maintain-learnings","prompt-cache-optimizer"] -->

#### 未分类

| 技能 | 触发场景 | 关键触发词 |
|------|----------|-----------|
| `atk-frontend-design` | Plan, build, refine or review web UI. Use for page layouts, visual direction | Plan, build, refine or review web UI |
| `digest` | 自我学习阶段。回顾本次会话，记录真实发生的学习点和错误到 .learnings/； | 自我学习阶段 |
| `maintain-learnings` | 维护 .learnings/ 经验库，把过多或反复出现的学习记录、错误日志、规则失效问题聚类诊断，追溯并修改对应 skill、模板、hook、校验脚本或项目规则； | 维护 .learnings/ 经验库，把过多或反复出现的学习记录、错误日志、规则… |
| `prompt-cache-optimizer` | 审计并优化 LLM 提示缓存命中率、输入 token、延迟与调用成本。 | 优化缓存命中、降低 token 成本、审计 LLM 调用、提示词缓存优化、优化 AI 调用费用 |

### 1. 分析意图

根据用户请求选择最合适的可复用 skill 或模板。

### 2. 使用可选的第三方技能

本机已启用 `mattpocock/skills` 时，排查难复现的问题可用 `diagnosing-bugs`，先写测试再实现可用 `tdd`，审查指定基线以来的变更可用 `code-review`，编写助手使用的文档可用 `writing-for-agents`。

按需读取当前客户端对应的 `SKILL.md`。Codex 在 `.agents/skills/<名称>/` 查找，Claude Code 在 `.claude/skills/<名称>/` 查找。以当前项目会话列出的技能和调用方式为准。新安装后重新打开项目会话。
