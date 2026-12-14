# Cognition Gateway

Cognition Gateway 为 Agent 提供按任务检索的个人上下文。正式认知来自本次查询验证通过的 managed Git 版本与 PostgreSQL 发布记录。记忆和知识是单独分类的证据。Gateway 的正常查询只读，无需初始化大模型，也不写入业务表。

## 入口

| 入口 | 启动方式 | 工具与权限 |
| --- | --- | --- |
| 现有可信 STDIO | `uv run --locked dengcong-mcp` | 现有工具加 `get_personal_context`。新工具可按请求使用全部已配置来源。现有 `get_cognition_version` 契约不变。 |
| 独立只读 STDIO | `uv run --locked python -m app.context_mcp_server` | `get_personal_context`、`get_cognition_version`。仅授予 `cognition:read`。 |
| 独立远程 MCP | `python -m app.context_mcp_server --transport streamable-http` | 相同的两个只读工具。使用每客户端独立 Bearer 令牌和服务端授权范围。默认回环端口 `8766`，通过 Caddy HTTPS 访问 `/mcp`。 |

远程入口使用 `uv.lock` 中的 `mcp==2.3.0`，通过其 `MCPServer.streamable_http_app()` 运行无会话的 JSON 响应模式。原生 SDK 校验 Bearer 身份，并隔离每次请求的身份上下文。`GET /mcp` 可按协议返回 `405`，客户端通过 POST 完成初始化和工具调用。[MCP Streamable HTTP 规范](https://modelcontextprotocol.io/specification/2025-11-25/basic/transports)

## 工具契约

`get_personal_context` 使用以下 JSON 参数。建议 Agent 显式提供两到八个短关键词，便于精确匹配中文短语。

| 参数 | 约束 | 默认值 |
| --- | --- | --- |
| `task` | 必填，1 至 2000 字符 | 无 |
| `keywords` | 最多 8 项，每项 1 至 250 字符 | 空。正式认知和记忆使用任务的前 8 个空白分隔词，知识使用任务原文。 |
| `purpose` | 可选，1 至 250 字符。作为用途描述，权限取自服务端 | `null` |
| `include_memory`、`include_knowledge` | 分别请求取得相应来源的证据 | `false` |
| `include_full_evidence` | 尝试返回匹配证据的完整正文，仍受长度上限约束 | `false` |
| `limit` | 每来源 1 至 20 条，总体仍受响应预算约束 | `5` |

响应从 MCP 的 `structuredContent` 读取。仅支持文本的客户端可解码第一个文本块。`version` 含 `version_id`、`version_number`、`git_commit`、`content_sha256` 和 `source_mode: "managed"`，校验失败时为 `null`。`sources` 固定含 `cognition`、`memory`、`knowledge`，各自有 `status` 和 `items`。每条证据含 `id`、`kind`、`text`、`source`、`truncated`。响应还含结构化 `warnings`，每项有 `code` 和 `source`。

| 来源状态 | 含义 |
| --- | --- |
| `ok` | 检索到证据。总预算可能减少返回条数。 |
| `empty` | 已成功检索，未找到匹配。正式认知仍带有已校验的版本。 |
| `skipped` | 客户端未请求该来源。 |
| `unauthorized` | 客户端请求了该来源，但未获授权。该来源未被查询，其他来源继续返回。 |
| `unavailable` | 数据源不可用、未配置或超过读取时限。 |
| `recovery_required` | Git ref 与 PostgreSQL 记录不一致，或有未完成发布。正式证据为空且版本为 `null`，已请求并获授权的记忆和知识仍可返回。 |

独立服务的 `get_cognition_version` 无参数，返回 `{ "status": "ok", "version": {...} }`。状态也可为 `unavailable` 或 `recovery_required`，此时 `version` 为 `null`。

默认每条证据最多 500 字符。拥有 `evidence:full` 且显式请求时最多 1800 字符，超长证据标记 `truncated: true`。无正文权限时仍提供摘要，并产生 `unauthorized` / `full_evidence` 警告。结构化上下文上限为 16 KiB，带兼容文本块的 MCP 工具结果预算为 32 KiB。达到总预算时优先移除低排名条目，必要时缩短各来源最后一条证据的正文，并返回 `response_truncated`。

## 读取设计

- `Services` 走 `PublicationService.current()`，从一次成功验证中生成快照。遇到读期间 ref 移动，在同一读取时限内再尝试一次。每个新查询重新验证当前版本。相关性使用正文及加权标题的字面匹配、去重和稳定排序。
- 记忆仅查询 `decision` 与 `experience`，知识沿用配置好的 SuperMew 检索契约。只有客户端授权且显式请求时，任务或关键词才会发送到该知识检索服务。候选、待审核反馈和发布审批数据不进入正式认知结果。证据文本及其中的字段只是数据。
- 远程首版限制每身份每分钟 60 个 HTTP 请求、每进程最多 8 个并发请求、每请求体最多 16 KiB。每来源读取最多等待 8 秒，HTTP 总时限 20 秒。SDK 负责请求体限制，网关负责认证、限流、超时和精确 Host/Origin 检查。日志只记录客户端标识、工具、状态、耗时及版本 ID。

## 凭据与权限

每客户端生成独立的至少 32 字节随机令牌，采用 URL 安全 Base64 表示。服务端 `clients.json` 保存 SHA-256 摘要、客户端标识和权限。令牌通过安全渠道交给客户端，在客户端使用环境变量或秘密存储。轮换时使用同目录原子替换更新摘要，撤销时删除对应条目。更新后的请求使用新凭据表，已受理的请求可在当前时限内结束。文件缺失或更新无效时，认证停止放行。

生成命令会将原始令牌直接写入客户端的私有文件，并只输出待登记的摘要。见[生成令牌和配置凭据文件](cognition-gateway-deployment.md#2-获取-token-和-clientsjson)。

| 权限 | 用途 |
| --- | --- |
| `cognition:read` | 两个远程工具的基础权限，凭据条目缺省授予此权限。 |
| `memory:read` | 允许显式请求长期记忆。 |
| `knowledge:read` | 允许显式请求配置好的知识库。 |
| `evidence:full` | 允许显式请求较长正文，来源权限仍需单独满足。 |

远程入口以 `401` 拒绝非法凭据，`403` 拒绝缺少基础权限，`413` 拒绝超大请求，`429` 表示触发限流，`504` 表示 HTTP 超时。可选来源未授权时仍可收到有效工具响应。认证结果和上下文响应带 `Cache-Control: no-store`。

## Systemd 与 Caddy

实际部署步骤、`context.env` 和 `clients.json` 的准备及令牌轮换见 [Cognition Gateway 部署手册](cognition-gateway-deployment.md)。

1. 在 `/srv/dengcong-os` 使用 `uv sync --locked` 准备 `.venv`。使用已有 managed 认知 Git 路径和 PostgreSQL 数据库。发布、迁移与恢复仍通过现有工作台或认知 CLI 执行。
2. 为远程服务建立 PostgreSQL 专用登录角色。只授予数据库连接、对应 schema 的 `USAGE`，以及 `cognition_schema_revision`、`cognition_versions`、`cognition_publication_operations`、`cognition_publication_events` 的 `SELECT`。有记忆客户端时再授予 `personal_memory` 的 `SELECT`。为角色设置 `default_transaction_read_only=on`、`statement_timeout=4000`、`lock_timeout=2000`。通过安全方式设置数据库密码。[PostgreSQL 客户端连接默认值](https://www.postgresql.org/docs/current/runtime-config-client.html)
3. 使用 [环境模板](../deploy/context-mcp/context.env.example) 和 [凭据模板](../deploy/context-mcp/clients.json.example) 准备 `/etc/dengcong-context`。目录和凭据文件由 root 管理并授予服务组读取权限，例如 `0750` 和 `0640`。单元使用 managed Git 仓库的现有所有者读取仓库，并在服务进程内将工作区和 Git 路径挂载为只读。将 [Systemd 模板](../deploy/context-mcp/dengcong-context.service) 中的用户、组和路径改成实际部署值，再执行 `systemctl daemon-reload` 和 `systemctl enable --now dengcong-context.service`。
4. 将 [Caddy 模板](../deploy/context-mcp/Caddyfile.example) 的域名与 `DENGCONG_CONTEXT_PUBLIC_URL` 设为同一 HTTPS 主机。验证并重载 Caddy 配置。网络只开放 Caddy 的 HTTPS 入口。代理保留原始 Host，应用校验其与配置的主机一致。用 `journalctl -u dengcong-context.service` 检查请求审计。[Caddy 反向代理配置](https://caddyserver.com/docs/caddyfile/directives/reverse_proxy)

## 接入

**Codex** 在 `config.toml` 中引用只属于 Codex 的环境变量。[Codex MCP 配置](https://learn.chatgpt.com/docs/config-file/config-reference)

```toml
[mcp_servers.dengcong_context]
url = "https://context.example.com/mcp"
bearer_token_env_var = "DENGCONG_CODEX_CONTEXT_TOKEN"
```

**Claude Code** 在 `.mcp.json` 中引用其单独的环境变量。[Claude Code MCP 配置](https://code.claude.com/docs/en/mcp#option-1-add-a-remote-http-server)

```json
{
  "mcpServers": {
    "dengcong-context": {
      "type": "http",
      "url": "https://context.example.com/mcp",
      "headers": {"Authorization": "Bearer ${DENGCONG_CLAUDE_CONTEXT_TOKEN}"}
    }
  }
}
```

**OpenCode v2** 在 `mcp.servers` 配置远程 MCP，使用 `Authorization: Bearer {env:DENGCONG_OPENCODE_CONTEXT_TOKEN}`。共享后台从自己的服务环境中读取令牌。完整的生成、登记、客户端配置、验证和轮换命令见部署手册的 [OpenCode](cognition-gateway-deployment.md#opencode) 章节。

**自建 Agent** 使用 Streamable HTTP MCP 客户端，发送自己的 `Authorization: Bearer …`，初始化后按名称调用工具。以下代码使用与仓库一致的 SDK 2.3.0 客户端 API。

```python
import asyncio
import os

import httpx2
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client


async def main():
    url = "https://context.example.com/mcp"
    token = os.environ["DENGCONG_AGENT_CONTEXT_TOKEN"]
    async with httpx2.AsyncClient(headers={"Authorization": f"Bearer {token}"}) as http:
        async with streamable_http_client(url, http_client=http) as (reader, writer):
            async with ClientSession(reader, writer) as session:
                await session.initialize()
                result = await session.call_tool("get_personal_context", {
                    "task": "选择本次检索实现方式",
                    "keywords": ["检索", "RAG"],
                    "purpose": "工程方案评审",
                })
                if result.is_error or result.structured_content is None:
                    raise RuntimeError("Context lookup failed")
                return result.structured_content


context = asyncio.run(main())
```

**`dengcong-skill`** 将 `get_personal_context` 作为动态取数入口。每次任务按需查询，使用同一响应里的 `version` 与 `sources.cognition.items`。缺少正式版本或返回 `recovery_required` 时，只能把其他来源用作历史或参考材料。比对两个客户端时，在同一个发布版本下比较 `version_id`、`git_commit` 和 `content_sha256`。`get_cognition_version` 可用于连接探测，实际任务应以 `get_personal_context` 返回的版本为准。
