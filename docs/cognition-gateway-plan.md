# Cognition Gateway 开发简报

让 Codex、Claude Code 和自建 Agent 能按任务读取最新正式认知，并在授权后获取相关历史记忆和知识。`dengcong-skill` 可以调用同一接口，替代定期分发完整个人 Skill 的流程。

## 范围

- **P0 个人上下文服务。** 在 `app/context` 定义请求协议、聚合、检索与权限策略。请求包括 `task`、`keywords`、`purpose`、来源开关和有界检索数量。响应返回版本、Git commit、正文哈希、分类证据、来源状态和警告。默认只检索相关正式认知。记忆、知识和完整证据正文同时受客户端授权与请求范围约束。
- **P0 MCP 接入。** 为现有 STDIO 服务增加 `get_personal_context`。独立只读服务提供 `get_personal_context` 和 `get_cognition_version`。维持现有 MCP、CLI、Web 工作台的兼容性和安全校验。
- **P1 远程接入。** 使用 Streamable HTTP MCP，建议监听 `127.0.0.1:8766`，由 Caddy 提供 HTTPS，使用独立 systemd 单元。首版为每个远程客户端签发独立、可撤销的 Bearer 令牌，由服务端将凭据映射到客户端身份和最小权限。实现访问审计、限流、请求大小限制及超时。
- **P1 版本与检索约束。** 每次查询读取当前已校验的 managed 版本，全程使用同一快照。正式发布后的新查询应读取新版本。多关键词结果需要去重、稳定排序，并限制证据条数、单条长度和总响应长度。区分 `empty`、`unavailable`、`skipped`、`recovery_required`。
- **认知治理。** 保留 Git + PostgreSQL 和现有审批、发布与恢复流程。Gateway 不调用大模型、不修改业务数据。未审核反馈、未发布候选及证据中的字段均不得改变真实状态或成为正式认知。数据库和私有 Git 仓库仅供服务内部访问。
- **交付与验收。** 交付代码、技术设计、工具与权限契约、自动化测试报告、部署模板、三个客户端的接入说明和 `dengcong-skill` 接口文档。覆盖用户要求的 12 项验收，包括并发发布期间版本一致、发布后立即可见、不一致时拒绝返回、来源越权、非法凭据和超限、既有功能回归，以及两个独立 Agent 读取相同版本、Git commit 与正文哈希。

## 仓库初查

- [`uv.lock`](../uv.lock) 锁定 `mcp==2.3.0`。该版本用 `mcp.server.MCPServer`，支持 `run(transport="streamable-http")` 和 `streamable_http_app()`，默认路由为 `/mcp`。可用 `TokenVerifier` 校验 Bearer 令牌。建议将公共准入权限放在传输层，记忆、知识和完整正文等按请求选择的权限由服务层检查。[SDK 2.3.0 源码](https://github.com/modelcontextprotocol/python-sdk/blob/2118f14f8a19bc158d8a1cf90af58d85d187f849/src/mcp/server/mcpserver/server.py#L1288)
- Codex 可通过 `bearer_token_env_var` 获取独立令牌，Claude Code 的 HTTP MCP 支持 `Authorization` 请求头和环境变量插值。自建 Agent 发送各自的 `Authorization: Bearer …`。实机联调需确认两端分别鉴权、读取相同版本，并验证撤销其中一个令牌后另一个仍可访问。[Codex MCP 配置](https://learn.chatgpt.com/docs/config-file/config-reference) · [Claude Code MCP 配置](https://code.claude.com/docs/en/mcp#option-1-add-a-remote-http-server)
- [`app/application.py`](../app/application.py) 已提供共享 `Services`，其默认快照加载器也支持 legacy。建议 Gateway 使用显式 managed 读取入口，保留老调用方的 legacy 行为。
- [`app/cognition/publication.py`](../app/cognition/publication.py) 的 `PublicationService.current()` 会检查发布进行状态、managed Git ref 和数据库投影，并在返回前复核 ref。建议从一次成功读取构建快照，同时生成证据和版本元数据。
- [`app/agent/service.py`](../app/agent/service.py) 已有多词认知检索和分类证据逻辑，记忆检索限定 `decision` 和 `experience`。应评估复用它们的读能力，并核对哪些排序、状态和授权边界需要由 Gateway 自身负责。

## 查询行为

客户端通过基础认证后，逐个判断请求中的可选来源。显式请求未经授权的记忆或知识时，对应来源返回 `unauthorized` 和空证据列表，服务不查询该来源。正式认知和其他已授权来源继续按正常流程返回。未请求的来源返回 `skipped`。非法或失效的 Bearer 凭据仍在远程入口拒绝。

Git 与 PostgreSQL 不一致或存在未完成的发布操作时，正式认知返回 `recovery_required` 和空证据列表，版本、Git commit、正文哈希均为空。客户端仍可获得已请求且已授权的记忆和知识，证据保持各自的来源类别。正式认知通过校验但没有匹配时返回 `empty`，并保留本次已验证的版本元数据。可选来源连接失败或超时返回 `unavailable`。

## 实施方案

1. **固定正式认知快照。** 在现有发布读取路径上提供显式的 managed 快照入口，由共享 `Services` 注入 Gateway。用一次通过校验的 `Version.snapshot()` 生成正式证据和版本元数据。若校验过程中 ref 发生变动，只在请求时限内重新读取整个快照。每次查询重新读取。复用现有发布测试夹具，在 PostgreSQL 和 Git 上验证读取、并发发布、发布后可见，以及不一致时的部分返回。
2. **定义工具契约与检索。** 在 `app/context` 新增 `models.py`、`service.py`、`retrieval.py` 和 `policy.py`。默认关闭 `include_memory`、`include_knowledge` 和完整正文。建议增加显式的 `include_full_evidence`，由独立权限控制，仍受输出预算限制。`purpose` 记录调用目的，授权取自已认证的客户端身份。正式认知复用标题与正文匹配规则，按归一化关键词累计相关性、去重、稳定排序，再统一应用数量和长度限制。记忆沿用 `decision` 与 `experience`，知识沿用配置好的 SuperMew 检索契约。测试用例覆盖默认来源、无匹配、越权部分返回、证据归类和越界输入，并断言模型工厂及写入路径均未调用。
3. **注册两个 MCP 入口。** 现有 STDIO MCP 新增 `get_personal_context`。独立的 `app.context_mcp_server` 复用同一应用服务，只注册 `get_personal_context` 和 managed 版 `get_cognition_version`。测试两个入口的工具清单、版本与查询契约，保留原有工具的名称、参数及行为。
4. **接入远程传输。** 通过锁定 SDK 的 `/mcp` ASGI 应用接入 Streamable HTTP。服务端按独立凭据识别客户端和权限，记录客户端 ID、工具、结论、耗时与已验证版本等审计字段。测试凭据、原始令牌、任务内容和证据正文不会进入日志。采用 SDK 请求体上限，补充每客户端限流、查询及上游超时、序列化响应预算，验证越界请求被拒绝。部署模板使用独立 systemd 单元、回环 `8766` 和 Caddy HTTPS。给 Gateway 进程配置只读 Git 和最小数据库读权限，并覆盖代理后的 Host 与 Origin 校验。
5. **收齐验收证据。** 运行 `uv run --locked python -m pytest -q`，记录 MCP、CLI、Web 与 PostgreSQL 集成用例的结果和跳过原因。使用独立凭据从 Codex 和 Claude Code 各读一次，核对两端返回的版本 ID、Git commit 和正文哈希，并验证撤销其中一端后另一端仍可读。交付技术设计、工具契约、客户端权限与凭据运维说明、自动化测试报告、Systemd/Caddy 模板，以及 Codex、Claude Code、自建 Agent 和 `dengcong-skill` 接入文档。

## 延后

- 原生 OAuth 登录留待后续版本评估。首版以独立 Bearer 令牌完成远程接入验收。

