# DengCong OS V0.4 — 双模式决策引擎

## 升级

基于此前交付的 V0.3 压缩包，不包含你本地未提交的变更。先检查 `git status`，备份或提交现有代码；使用 diff 或 Codex 合并本包中的 `app/mcp_server.py` 和 `pyproject.toml`，保留本地已完成的 SuperMew 对接修改。新增 `app/agent/service.py`、`app/agent/graph.py`、`tests/test_agent.py`、本说明以及 `docs/agent-env.example`。无需覆盖 `.env`、`uv.lock`、Skill 或重新初始化数据库。若手动合并依赖，可执行 `uv add 'langgraph>=1,<2'` 并保留其他本地依赖。

```bash
uv sync
uv run python -m pytest -q
```

交付环境使用既有 Python 3.13 环境执行测试，25 passed, 2 skipped（LangGraph 未安装，因此两项图集成测试跳过）。未运行真实模型、MCP SDK、远程数据库或真实 SuperMew。你的 Python 3.11 环境应安装依赖并复测；成功后提交 uv.lock。不可将未执行的测试视为通过。

## 模型配置

将 `docs/agent-env.example` 中的配置项追加到你已有的 `.env`，替换为自己的可信 OpenAI-compatible Chat Completions 服务。URL 是完整 `/chat/completions` 地址，支持 HTTPS 或 loopback HTTP（例如 SSH 隧道）。不要用 SuperMew 的登录 Token 代替模型 API Key。不要公开或提交真实密钥。

`DENGCONG_ENABLE_MODEL_CONTEXT=1` 表示你明确允许将查询及选中的个人认知、历史记忆和知识库原文发送给所配置的模型服务。仅连接可信模型与 MCP 客户端；工具输出也包含选中的证据原文。如果不希望传递知识库内容，调用时设 `include_knowledge=false`。此开关只控制知识库检索，不会关闭认知和记忆发送。不开启总开关时决策工具拒绝模型调用，其他七个工具不受影响。若服务不支持 Chat Completions 的文本 JSON 输出，需适配，不允许伪造结果。

## 运行与验证

重启 Codex（已注册的 STDIO MCP 由客户端自行启动，启动参数应包含 `uv run --env-file .env`）。执行 `/mcp`，确认新增 `assist_decision` 和 `simulate_decision`。

测试提示词一：调用 `assist_decision`，question 为“下一次用于学习 Agent 底层原理的个人项目应该选 Java 还是 Python？”，keywords 为 `["Java","Python","Agent","学习"]`，include_knowledge 为 true。返回 judgment 和 sources，区分历史事实、建议与推断。

测试提示词二：使用同一个问题和关键词调用 `simulate_decision`。验证 `is_simulation=true`，并说明推断的不确定性。实际召回结果取决于本地数据；`DEC-0001` 是预期可命中的历史决策，不强制模型推荐 Python。

测试提示词三：不修改真实服务，仅使用单元测试中的 mock 检查知识源不可用的情况，验证 `sources.knowledge.status=unavailable` 且高置信度被降为中等。模拟无个人证据时分身置信度应为 low；引用不存在的 ID 时拒绝输出。

## 实现范围

LangGraph StateGraph：START -> 三个检索节点（并行）-> 汇合 -> synthesize -> END。每个来源状态独立，ok/empty/unavailable/skipped。读取 Skill 一次，记录 Git commit、内容 SHA256、工作区与 commit 是否相符。记忆只读已记录经历及历史决策，不将 pending feedback 作为认知规则。复用现有 SuperMewProvider，不直接操作其数据库。按 query 及可选 keywords 搜索，仍是关键词匹配；无自动查询改写。每个证据最多 1800 字符，认知最多 5 条、记忆 6 条、知识 5 条，显式标记截断。模型返回 JSON，由 Pydantic 校验并验证 evidence_ids 是否在本次证据中。引用存在不代表语义一定正确，仍需人工核对；confidence 为定性判断，不是统计概率。源故障只返回安全状态，不公开原始异常。当前未做持久化运行日志、自动重试、自动写入记忆、决策审批、认知进化、独立 FastAPI 或持久 checkpoint；这些留给后续版本。同步数据库调用通过线程执行，连接/查询超时仍依赖已有数据库配置。未实现正式多租户鉴权，不对公网暴露 MCP。

参考：https://reference.langchain.com/python/langgraph/graph/state/StateGraph
