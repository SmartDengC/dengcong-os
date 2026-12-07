# V0.5 认知进化引擎

用户可显式保存一次决策，将反馈关联到该运行，再生成一条待审核的认知候选。批准后的候选为 `approved_pending_publication`，`effective=false`。原决策工作流仍从现有 Skill 和已确认的历史记录取证，候选发布留给 V0.6。

## 初始化与备份

升级前核对目标数据库连接和权限，并通过现有 PostgreSQL 备份流程取得可恢复备份。现有库应已包含 `personal_memory`。新建隔离测试数据库可先执行 `app.memory.cli init`。由用户在确认目标连接后手动执行：

```bash
uv sync
uv run --env-file .env python -m app.evolution.cli init
```

初始化可重复执行，只添加 `decision_runs`、`cognition_proposals`、`cognition_review_events` 及其约束和索引。MCP 启动不执行迁移。应用回退时可关闭进化开关并恢复旧应用版本，保留新增表和审计记录。确需恢复迁移前数据库时，先在隔离数据库验证备份，再由数据库管理员安排恢复。应用没有删表回滚命令。

在本人维护的本地配置中按需开启 `DENGCONG_ENABLE_EVOLUTION=1`。记录反馈仍需 `DENGCONG_ENABLE_FEEDBACK=1`。已有的 `DENGCONG_ENABLE_MODEL_CONTEXT=1` 只适合可信模型端点，配置见 [V0.4 模型说明](agent-v0.4.md)。无需重新注册同一 MCP 服务器，修改本地配置后重启客户端即可。手动启动命令如下，STDIO 模式通常由客户端启动：

```bash
uv run --env-file .env python -m app.mcp_server
```

## MCP 接口

| 工具 | 参数与结果 |
| --- | --- |
| `assist_decision`、`simulate_decision` | `question`、`keywords=None`、`include_knowledge=True`、`save_run=False`。旧调用保持原结果。显式保存成功时追加 `run_id`。 |
| `record_feedback` | 原参数 `title`、`feedback`、`occurred_on`。新增可选 `run_id`、`feedback_type`、`request_id`。返回记忆记录，`id` 是 `feedback_id`。同一个 `request_id` 应只用于重试同一条反馈。 |
| `propose_cognition_update` | `feedback_id`。返回 `candidate`、`no_change` 或 `insufficient_evidence` 之一。只有 `candidate` 会返回候选 ID 或复用同一反馈、Skill 内容和分析版本的已有候选。 |
| `list_cognition_proposals` | `status=None`、`limit=10`，上限 50。返回有界候选列表。 |
| `get_cognition_proposal` | `proposal_id`。返回候选正文、证据引用、版本及审核事件。 |

反馈身份仍标为 `mcp_client_unverified`，状态为 `pending_review`。决策快照只保留判断引用过的证据片段、允许的来源元数据和各数据源状态。模型会接收限定范围的反馈、相关 Skill 片段和历史记录。模型输出的候选必须引用本次反馈和当前 Skill，引用旧规则时还须提供实际章节和原文。CLI 审批以 Skill 内容哈希判断版本是否过期，Git commit 仅用于追溯。

## 联调步骤

1. 初始化隔离数据库，在可信本地 MCP 客户端连接同一服务器。使用 `ClientSession.list_tools()` 或客户端工具列表查看十二个工具。
2. 调用 `simulate_decision(question="为了学习 RAG 原理，我应该自己实现还是使用成熟框架？", keywords=["RAG", "效率", "学习"], save_run=true)`，保留 `run_id`。输出是模拟。
3. 用户确认反馈内容后，调用 `record_feedback`。保留原三个必填参数，关联上一步的 `run_id`，可传 `feedback_type="exception"` 和该次提交的 `request_id`。用返回的 `id` 调用 `propose_cognition_update`。
4. 调用 `list_cognition_proposals` 和 `get_cognition_proposal` 检查候选、原规则、证据和不确定性。
5. 由可信本地用户在交互终端自行运行以下命令。批准或拒绝时需要填写理由，并输入终端显示的精确确认文本。

   ```bash
   uv run --env-file .env python -m app.evolution.cli list --status pending_review
   uv run --env-file .env python -m app.evolution.cli show PROP_ID
   uv run --env-file .env python -m app.evolution.cli approve PROP_ID
   uv run --env-file .env python -m app.evolution.cli reject PROP_ID
   ```

   用户对同一候选应只选择批准或拒绝之一。审批只允许从 `pending_review` 发起。Skill 内容变化时，批准会把旧候选标为 `stale`，保留原文并提示重新生成。CLI 依赖本地系统信任，无法强认证操作者身份。AI 或自动化不得代为运行审核命令。

6. 批准后检查 `approved_pending_publication`、`effective=false` 和审计记录，再运行一次原决策工具，确认其证据仍来自原认知。SuperMew 返回 `unavailable` 时独立排查认证和网络。外部模型、远程 PostgreSQL 与 SuperMew 联调不属于默认 pytest 验收。

应用测试使用临时 SQLite、测试 Skill 和假模型。SQLite 与 PostgreSQL 的事务、时区和锁实现不同，在目标环境迁移前用隔离 PostgreSQL 实例验证其权限和并发行为。
