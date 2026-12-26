# Workflow Routing

Use this rule file to decide which named workflow to use and where to find active run state.

## Workflow Directory Layout

```text
.ai/workflows/{workflow-id}/workflow.md        # workflow definition
.ai/workflows/{workflow-id}/state-template.md # state file template
workspace/workflow-runs/*.workflow.md                   # active run state
```

## Available Workflows

<!-- workflow-routing:generated:start -->
| Workflow ID | Required | When To Use | Positive Triggers | Excludes | Definition | State File Pattern |
| --- | --- | --- | --- | --- | --- | --- |
| `development` | yes | 实现新功能、复杂修改或跨模块重构，需要分阶段验证和交接 | 开发新功能; 新增功能; 跨模块重构; 复杂修改; implement feature; cross-module refactor | 只读咨询; 小修复; 文档调整; 单独发布; 发布准备 | `.ai/workflows/development/workflow.md` | `workspace/workflow-runs/development-{task}.workflow.md` |
| `release` | yes | 仅在用户明确要求准备或执行版本发布时启用 | 准备发布; 发布版本; 发版; prepare release; cut release | 咨询发布方式; 只改文档; 普通功能开发; 未要求发布 | `.ai/workflows/release/workflow.md` | `workspace/workflow-runs/release-{task}.workflow.md` |
| `shared-assets` | no | Review and generate declared shared agent assets | 同步共享资产; 检查同步冲突; shared asset synchronization | platform-only edits; read-only explanation | `.ai/workflows/shared-assets/workflow.md` | `workspace/workflow-runs/shared-assets-{task}.workflow.md` |
<!-- workflow-routing:generated:end -->

## Routing Rules

- Before any action that changes project files, runs project commands, or calls external services, choose the matching `workflow_id` from the table.
- Match the user's original request against positive triggers and exclusions. A matching `Required: yes` workflow cannot use the ordinary execution path.
- If multiple workflows match, choose the more specific workflow; if the route remains ambiguous, ask the user before acting.
- If a matching run already exists under `workspace/workflow-runs/`, resume it instead of creating a duplicate.
- Completed run states follow the repository retention policy; use changelogs, release notes, or ADRs for durable history.
- If no run exists, create a named state file from the workflow's `state-template.md`.
- Name state files after the task or feature, not `todo.md`, unless the project has exactly one workflow.
- Every phase must read the active state file before acting.
- Phase state must be changed only through `.ai/agent.py workflow`.
- Each workflow directory must have a `routing.yaml`; it is the source of truth for the generated table above.
- After creating, changing, renaming, or deleting a workflow, run `.ai/agent.py sync`. Use `.ai/agent.py check` in pre-commit or CI.

## Active Runs

| State File | Workflow ID | Task | Current Phase | Status | Notes |
| --- | --- | --- | --- | --- | --- |
| | | | | | |
