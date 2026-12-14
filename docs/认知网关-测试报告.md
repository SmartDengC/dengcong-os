# Cognition Gateway 测试报告

2026-12-13，本地 macOS 环境，虚拟环境安装的 MCP SDK 为 `2.3.0`。

```bash
uv --cache-dir /private/tmp/dengcong-gateway-uv-cache run --locked --no-sync python -m pytest -q -rs
git diff --check
```

全量回归 137 通过、5 跳过，耗时 127.45 秒。`git diff --check` 通过。

| 验收项 | 结果 |
| --- | --- |
| 1–5，读取正式认知、多词去重、请求内版本一致、发布后即时可见、`empty` | Git + SQLite 集成通过。在首个请求读取补充知识时执行真实发布，该请求保留原快照，下一请求读取新版本。 |
| 6–7，不一致时拒绝未验证正式认知、过滤待审反馈和候选 | 集成通过。破坏测试数据库中的投影后，正式来源返回 `recovery_required` 且版本为空，已授权记忆和知识仍返回。待审候选和发布记录状态符合预期。 |
| 8–9，权限、凭据、限额和超时 | STDIO 和 HTTP 自动化通过。验证来源级拒绝、`401` / `403` / `413` / `429` / `504`、检索数量上限、Host/Origin、独立撤销以及响应预算。 |
| 10，只读且无需模型 | 集成通过。模型工厂设为调用即失败，并检查发布账本和待审候选状态。 |
| 11，既有 MCP、CLI 与 Web 回归 | 本地可运行用例通过。PostgreSQL 参数化用例在当前沙箱跳过。 |
| 12，两个独立 Agent 读取同一版本 | 两个独立 Bearer 凭据的 SDK `ClientSession` 通过锁定 SDK 的 Streamable HTTP ASGI 入口，分别调用两个正式工具，得到相同版本 ID、Git commit 和正文哈希。两端的记忆授权结果各自正确。原生 Codex 与 Claude Code 联调仍待验证。 |

## 部署环境待验收

- **真实 PostgreSQL。** 5 个跳过项覆盖评估、发布、Gateway 和 Web 集成。诊断确认沙箱拒绝 `initdb` 所需的 `shmget`，未启动 PostgreSQL。具备 PostgreSQL 的环境中应复跑全量命令，确认这 5 项通过。
- **HTTPS 和原生客户端。** 当前沙箱拒绝回环端口绑定，当前主机也没有 Caddy 或 systemd 验证工具。部署后验证模板并启动服务，使用 Codex 和 Claude Code 的独立凭据分别调用 `get_cognition_version` 和 `get_personal_context`。在同一已发布版本下比对三项版本字段，撤销一端令牌后验证另一端仍可读。参见 [部署与接入说明](cognition-gateway.md)。
