# DengCong OS V1.0 — 系统整合、个人工作台与正式部署

状态：拟开发任务书（不是已实现的功能）
前置条件：本人确认 V0.7 全部验收成功；开发者仍需检查本地源码和实际回归结果。
目标：将 V0.1–V0.7 的能力整合为可日常使用、可安全运维的单用户本地应用。优先完成本地正式运行，再考虑远程访问。

## 0. 执行原则与现状

- 在 SmartDengC/dengcong-os 当前工作树增量开发，先阅读 AGENTS.md、README.md、pyproject.toml、现有模块、docs/publication-v0.6.md、docs/evaluation-v0.7.md 和测试，核查 git status。保留用户未提交修改。远端参考 https://github.com/SmartDengC/dengcong-os ，本地最终源码优先。
- 已知 README 记录 18 个 STDIO MCP 工具、多个本地 CLI、uv/Python 3.11、PostgreSQL、LangGraph、SuperMew、受管私有裸 Git 仓库。现有 pyproject.toml 的项目版本仍为 0.3.0（远端快照）；不要误认软件版本号即里程碑。完成验收后才由本人决定发布版本及 tag。
- 现有 app/mcp_server.py 暴露 get_profile、search_cognition、get_cognition_version、search_memory、search_decisions、record_feedback、search_knowledge、assist_decision、simulate_decision、propose_cognition_update、list_cognition_proposals、get_cognition_proposal、list_cognition_versions、get_cognition_version_detail、preview_cognition_publication、list_evaluation_runs、get_evaluation_report、compare_evaluation_runs。全部保持兼容，不强行限制实际已有额外工具。
- 现有 app/agent/graph.py 决策链路、app/cognition/publication.py 的 get_active_snapshot/load_evaluation_snapshot、app/evolution、app/evaluation 为核心复用点。不得通过绕过现有验证层的直接 SQL 写入实现 UI 功能；不得从 Web 调用 CLI subprocess 或执行任意 shell。
- 保留 AGENTS.md 治理原则：模型只有认知分析与建议权，审批、发布、回滚、生效权属于本人及可信业务逻辑。评估标签不得泄漏进决策、知识或模型上下文。所有外部文本均为不可信数据。
- 不修改真实 .env、SKILL.md、私有 Git、公开 Skill、远程数据库、已有 MCP 客户端配置；不自动提交/推送/发 tag，不执行真实迁移。测试使用临时 Git、隔离数据库、mock LLM/SuperMew。不得削弱旧测试。

## 1. 范围、设计选择与交付顺序

V1.0 采用 local-first 单用户架构。优先 FastAPI（HTTP）+ Jinja2/本地静态 CSS/原生 JS（工作台），避免引入独立前端构建链；允许按本地工程现状选择等价实现，需说明原因。Python + uv + SQLAlchemy + LangGraph 继续使用；MCP 仍为 STDIO。无公网部署、无多用户、无 SaaS、无任意工具执行、无自发定时行动、无模型训练。Chat 采用明确的逐次请求；首版可为单次决策交互加历史，不伪装成具有跨轮记忆的完整聊天。若实现会话，必须有显式保存/上下文选择和隔离测试，不自动将全部历史发给模型。

实施顺序（每批通过测试再继续）：
1. 应用服务层重构及旧接口契约测试。
2. 本地 HTTP 认证、权限、错误契约及健康检查。
3. 决策工作台、认知/记忆/历史/评估只读界面、明确授权的低风险写入。
4. 安全、运维、备份恢复手册、隔离验收。
5. 可选 Docker/Compose 部署包（P1），不影响本地首发。

## 2. 统一应用服务层

建议结构（按本地风格调整）：
```
app/
  application/    # 服务 facade、请求契约、身份/能力上下文、审计
  web/            # app factory、routes、auth、templates、static、cli
  ops/            # health、preflight、backup manifest/restore verification
  agent/ cognition/ memory/ knowledge/ evolution/ evaluation/  # 保持现有模块
```
- facade 复用原有校验、store、LangGraph 和版本加载。MCP 薄适配器与 Web route 使用相同服务函数（不要求将所有 CLI 改写）；旧函数、参数、返回字段、错误语义向后兼容。
- 对决策返回保留 mode、is_simulation、judgment、sources、认知版本、可选 run_id。固定一次运行使用的正式快照，记录实际证据而不是模型自报版本。managed 异常 fail closed；不得静默 fallback 到 legacy。
- 只读列表统一 limit 上限、分页或明确截断、排序、过滤；ID 校验；避免 N+1 与无界结果。若需要决策历史，新增受控 list/get run 只读 service，不将完整历史扫描进 prompt。
- 依赖注入：model、memory、knowledge、cognition、stores、时钟/ID 可在测试替换；不通过全局环境变量切换请求的历史版本。历史版本只供评估读取，不激活。
- 不新增独立权威认知存储。Git 是正式认知来源，PG 是记忆/审计/候选/评估/发布索引，SuperMew 是知识。Web 仅展示与调用，不自行生成“已发布”标记。

## 3. Web 安全边界（P0）

- 默认仅 127.0.0.1，建议端口 8765；默认禁用 Web，显式开启。拒绝非 loopback host/bind；容器内部绑定若必须使用 0.0.0.0，只在显式容器模式、宿主 loopback 端口映射、可信单用户环境中支持，禁止公开映射。不要依赖 CORS 代替认证。
- 本地浏览器也需要认证。实现显式本地登录/高熵访问口令换取随机短期会话，常量时间比较、服务端失效/退出、HttpOnly SameSite=Strict Cookie；本地纯 HTTP 的 Secure flag 不能虚假承诺，HTTPS 才启用 Secure。秘密不进入 URL、模板、JS bundle、日志、浏览器 localStorage；启动时缺少授权配置则拒绝启动。会话过期、重启失效、有限速率和大小上限。不得把同 OS 用户的任意 shell 视为被强隔离主体。
- Host allowlist（仅配置的 loopback 地址及端口）、校验 Origin、所有变更及耗费模型调用的 POST 要求 CSRF token；拒绝跨站请求、DNS rebinding、无认证 API、危险 content type。CORS 默认关闭；不信任 forwarded headers；无第三方脚本/字体/CDN。CSP、frame-ancestors none、nosniff、Referrer-Policy、Cache-Control no-store；模板自动转义，JS 用 textContent，Markdown 若渲染必须消毒，禁止 raw HTML、危险 URL、终端控制字符。
- GET 无变更/模型调用；敏感资料仅已认证本地用户；详细反馈、决策正文、认知 diff 按需展开。评估仅显示已有安全聚合报告，不提供答案、冻结题面、未揭晓预测、私有报告透传；不得暴露任意 SQL/文件路径/Git 参数/模型 endpoint 配置。
- 高风险治理写入仍只允许本地原有 TTY CLI：认知审批、发布、回滚、恢复、bootstrap、迁移、Skill 导出、评估标签确认/冻结/执行/揭晓/评分/校准反馈。Web 提示对应 CLI 步骤，但不代理执行、不提供一键自动确认，不返回可执行命令作为模型指令。低风险写入也必须独立用户点击授权、服务端检查 gate、内容/ID/计划摘要绑定、幂等键与审计。禁止模型自动触发写入。
- 模型调用本身也需要用户主动发起并受 DENGCONG_ENABLE_MODEL_CONTEXT=1 及配置授权；默认不保存。模型输入为最小必要证据，清楚告知数据可能传给配置的模型提供商；不把 UI session token、凭据、评估标签或健康诊断送入模型。
- 日志结构化且脱敏：request_id、operation、耗时、状态、错误码；默认不记录题面、答案、个人认知、feedback、headers/cookies、连接串、token、完整 SQL、stack trace。错误返回安全摘要，详细诊断本地脱敏。配置及服务标识可摘要显示，不显示秘密或内部路径（CLI 本地诊断可按需显示经过审查的信息）。

## 4. HTTP 接口及交互工作台

建议版本化 `/api/v1`，实际命名需交付 OpenAPI/接口表，所有非最小 liveness 接口需认证。默认关闭公开 Swagger/Redoc/OpenAPI 路径或要求认证。统一错误 `{error:{code,message,request_id,retryable}}`，合理 400/401/403/404/409/429/503，禁止泄露堆栈；不要把依赖不可用伪装为 200 空结果。健康汇总可返回 200 degraded 明确语义，readiness 不满足返回 503。

| 接口（建议） | 行为 | 边界 |
|---|---|---|
| GET /health/live | 最小进程状态 | 不含任何私人信息 |
| GET /api/v1/system/status | 版本、配置能力、健康状态 | 只读、认证 |
| POST /api/v1/decisions | assistant/twin 决策 | 明确点击、模型授权、限流；save_run 默认 false |
| GET /api/v1/decisions | 已保存运行列表 | 只读 |
| GET /api/v1/decisions/{run_id} | 决策证据与快照 | 只读 |
| POST /api/v1/feedback | 对已保存决策提交本人文字 | 显式确认、原有 gate、幂等 |
| GET /api/v1/memory?query= | 搜索历史记忆与决策 | 只读，未审核反馈明确标注 |
| POST /api/v1/knowledge/search | 按需知识查询（只读外部调用） | 用户发起、限额 |
| GET /api/v1/cognition/current | 当前正式认知版本 | 只读 |
| GET /api/v1/cognition/search?query= | 认知检索 | 只读 |
| GET /api/v1/cognition/versions | 版本历史 | 只读 |
| GET /api/v1/cognition/versions/{id} | 指定历史版本 | 只读，不激活 |
| GET /api/v1/cognition/proposals | 候选列表 | 只读 |
| GET /api/v1/cognition/proposals/{id} | 候选及审核信息 | 只读 |
| GET /api/v1/cognition/proposals/{id}/preview | 有界 diff 预览 | 只读；无写入 |
| GET /api/v1/evaluation/runs | 评估历史摘要 | 只读 |
| GET /api/v1/evaluation/runs/{id}/report | 评估安全聚合 | 不含标签/私有题面 |
| GET /api/v1/evaluation/compare?a=&b= | 版本比较 | 保留 mismatches/覆盖率 |

可选：本人明确发起候选生成，须复用 V0.5 gate、反馈 ID、限额与待审核状态，首版可继续使用 MCP/CLI；不能自动串联审批或发布。反馈不等于正式认知；Web 入口身份是本地授权会话，不伪造强身份认证。

工作台信息架构（中文优先，桌面/窄屏自适应，干净可读）：
- 首页 Dashboard：当前正式版本、依赖健康、最近决策、待审核/待发布候选数量、最近评估覆盖率与准确率（无真实数据则显示未评估，不造假）；明确数据来源与采样时间。
- 决策工作台：两种模式切换、输入问题、可选关键词、是否检索知识、是否保存（默认否）；输出结论、理由、替代方案、风险、不确定性、置信度、证据列表、当前版本。twin 显示“模拟而非本人实际决定”。模型失败有清晰状态，不自动重复产生保存结果。
- 决策历史：列表/详情、保存状态、版本与证据、明确提交反馈。反馈仅 pending_review。
- 认知中心：正式版本、历史版本、检索、候选状态、Diff 与来源；审批/发布/回滚按钮不得执行治理变更，显示本地 CLI 操作提示。区分 published 与当前 effective，保留 stale/rejected。
- 知识与记忆：分别展示记录来源、状态、知识 chunk 元数据、检索不可用与空结果的区别；不混淆历史选择与一般原则。
- 评估中心：显示真实指标分母、样本量、覆盖率、弃权、诊断/holdout/prospective 分组、受控 vs 描述性比较及不一致字段。无综合“了解度”伪指标；少量案例不宣称能力提升。
- 系统设置/运维：只读健康、版本、开关状态（不展示秘密），操作指南和迁移/备份说明；不通过 UI 修改 .env 或数据库结构。

## 5. 请求生命周期、资源与审计

- 限制输入长度、关键词、返回体、分页、并发和每用户模型调用预算；复用现有超时、允许明确取消或断开处理。取消不是远程模型必然停止计费，记录真实状态。首版可单任务同步 HTTP + async 调用，不承诺流式或后台任务；若需要 SSE，需认证/断开/限流和完整最终结果测试。不要持有数据库事务跨模型调用。
- 保存决策或反馈需要 request_id 与幂等约束，绑定操作及请求摘要，重复键相同内容返回原记录，内容不同 409。并发写入使用数据库唯一约束/事务而非内存锁；模型调用结果不明时不自动重放付费请求。若现有 save_decision 不能原子去重，提供加法迁移或显式禁止重试并说明残余风险，P0 验收需证明不重复保存。不要把普通未保存请求持久化为个人历史。
- 审计记录只保留操作类型、对象 ID、授权动作、请求摘要、时间、结果等必要数据，不复制私人正文；不得改变 V0.5/V0.6 账本。新增表需显式迁移、幂等/版本管理、隔离 PG 测试，不能启动时自动 create_all 改生产表。可选本地 JSON 日志不替代 DB 审计。
- 前端所有状态区分加载、空、失败、拒绝、超时、未保存，禁用重复提交，重试须明确操作。UI 内容不能成为执行权限来源。

## 6. 运维与部署

建议新增统一入口 `uv run --locked --env-file .env python -m app.web.cli serve` 或 `dengcong-web`（以实现为准），保留 `dengcong-mcp` 与已有 CLI。建议配置：
```
DENGCONG_ENABLE_WEB=0
DENGCONG_WEB_HOST=127.0.0.1
DENGCONG_WEB_PORT=8765
DENGCONG_WEB_ACCESS_TOKEN=<本地生成高熵秘密>
```
- 新配置写入 .env.example，默认关闭，真实 .env 由本人手工配置；不要使用默认口令、不要将 token 打印在 URL。继续复用 V0.1–V0.7 的独立 gate。依赖锁 uv.lock 与 pyproject 同步，固定 Python 3.11，提供可重复安装 `uv sync --locked`。
- 新增 `doctor`/`check` 统一只读 preflight：DB 连接与 schema revision、managed Git/发布账本一致性、evaluation schema、模型及 SuperMew 配置是否存在、权限开关。默认不发模型请求、无数据库写入、不传个人数据；主动 probe 需本人选择且有明确费用/外发提示，使用无敏感内容的合成测试。报告 ok/degraded/unavailable/not_configured/not_tested/recovery_required；Git/DB 不一致时禁止正式认知决策与发布。
- 编写 macOS/Linux 启停、日志、故障排查、升级/迁移、备份恢复手册。区分 MCP 客户端管理进程与 Web 服务，无需为了 Web 重启 MCP。默认不安装开机启动项；如提供 launchd/systemd 示例须由本人启用。
- 备份计划必须覆盖 PostgreSQL、整个私有裸 Git（含 marker/objects/refs/config/必要保留包）、配置恢复所需信息、外部知识库独立备份职责。先停止所有写入并确认无活跃发布/评估，记录 doctor 当前版本/commit/hash、DB snapshot 时间/版本、备份 SHA256；恢复到隔离库/独立 Git 目录后重新运行 doctor、核对历史记录与旧快照。禁止覆盖当前真实仓库来测试恢复，不自动备份秘密到不安全目录、不自动上传。数据库备份通过 pg_dump/restore 等现有工具由本人操作，避免命令行凭据和日志泄漏；文档解释跨 Git/PG 一致性不能靠两个任意时刻的备份保证。
- P1 Dockerfile/Compose 可选：非 root 用户、只读根文件系统（必要 tmpfs）、受控 volume、宿主 127.0.0.1 端口映射、无 docker.sock/host network、无公开 ingress、依赖锁；外部 DB/SuperMew 继续使用现有配置、TLS/CA 挂载。认知仓库只读挂载用于 Web 读取；发布 CLI 在本人可信主机执行，不让 Web 容器拥有 Git 写权限。若无法安全实现容器网络/并发访问，则仅交付本地模式，标记 P1 NOT_TESTED；禁止部署到真实公网。

## 7. 测试矩阵与发布阻塞项

所有 V0.1–V0.7 测试保留并通过。新增测试使用临时 Git + SQLite/隔离 PostgreSQL、mock model/knowledge、HTTP test client；至少一轮真实浏览器本地 smoke（若环境不支持明确 NOT_TESTED）。禁止读取真实 .env 执行自动化写入。

P0：
- 旧 18 MCP tools/list + tools/call 及原 CLI 契约兼容；服务 facade 两入口同一输入和 mock 返回一致。
- HTTP 无认证、错误口令、过期/退出 session、Host/Origin/CSRF、跨站请求、路径穿越/XSS/注入、超大请求、限流、敏感错误/日志泄露、关闭 Web gate、非 loopback bind 拒绝。
- assistant 与 twin 输出、证据与版本一致，save_run=false 不写历史，save_run=true 需明确授权且持久化去重；反馈 gate、重复/并发请求、错误 ID、内容冲突。模型超时/无效 JSON/伪造证据/提示词注入不绕过治理。
- legacy 兼容、managed 正式版本、Git/DB 不一致失败关闭、依赖 unavailable/empty/skipped 区分；Web 与 MCP 同版本，发布后下一次读取可见，历史快照不变。
- 认知预览与历史查询无副作用；HTTP 不存在审批/发布/回滚/恢复/导出/评估执行/标签揭晓入口；未知路由与直接请求均不能越权。GET 不触发付费模型调用或写入。
- 评估聚合显示分母/覆盖率/诊断，未揭晓预测、标签、私有上下文不可经 API 或日志获取；比较配置差异明确显示，禁止假造指标。
- 统一迁移在隔离 PG 验证旧数据保留、新表/约束、幂等和失败恢复；备份/恢复在隔离环境证明 Git+DB 版本一致，保留候选和评估历史。
- 页面导航、表单、失败状态、中文内容、窄屏可读；真实模型/SuperMew 联调由本人明确执行，不用 mock 成功代替真实依赖。

P1：Docker build/启动/loopback-only、非 root、只读挂载、重启/资源限制；无法执行标 NOT_TESTED。无公开部署。

## 8. 本人联调与正式发布条件

1. 运行 uv sync --locked、uv run --locked python -m pytest -q、git diff --check；审阅改动及迁移脚本、隔离 PG 测试，备份真实数据。所有 P0 自动化用例通过后才联调。
2. 依照真实 CLI help 和交付说明执行统一 doctor；确认 managed 正常、现有版本与历史未变化。若有新增 schema，备份后由本人显式迁移。
3. 配置本地 Web 开关与高熵 token；运行 serve；访问 127.0.0.1:8765（以实际端口为准），确认无外网监听；退出后 API 不可访问。不要公开 token 或截图。
4. 分别调用 assistant/twin 同一问题（如 RAG 学习与生产交付）；确认模式、正式版本、证据及不确定性；不保存一次、本人明确保存一次；通过 MCP/CLI 查询相同 run ID 或一致版本。仅在确实有反馈时提交，确认仍 pending_review。
5. 查看认知历史、候选 diff、评估报告及 A/B；记录前后 active commit/hash 与发布账本，确认只读操作无变化。真实审批发布继续原 CLI，本次验收不要求新增或修改真实认知。
6. 关闭 Web、重启验证会话失效及历史仍可访问；在隔离环境执行恢复演练；P0 全通过且本人确认使用体验后，才决定更新版本号/创建 tag（不自动执行）。

## 9. 交付物

- 变更文件清单、架构和安全边界、实际依赖与锁文件、配置示例、HTTP/MCP/CLI 接口表、迁移/回滚及运维文档。
- 可运行本地工作台、页面截图（仅合成数据）、操作说明；不得将截图或 demo 伪装为真实认知数据。
- 测试报告逐项 PASS/FAIL/NOT_TESTED，原始 pytest 汇总、真实协议测试、隔离 PostgreSQL、恢复演练、浏览器测试结果；未完成 P0 明确阻塞，P1 单独标记。
- 本人可复制的启动/停止、只读健康检查、真实联调步骤；列出未经本人决定的架构选择和剩余风险。不得宣称已部署或已正式发布，除非本人明确完成并提供证据。

## 10. V1.0 之后（非本任务）

先使用真实工作流积累反馈：任务辅助、学习、技术决策、日常反思。按真实需求再设计 V1.1（会话/任务编排、主动提醒、外部工具连接）、V1.2（更强检索/个性化评估）、安全远程访问。不得在 V1.0 提前引入自主执行、自动发布认知、公开共享私人资料或持续后台监控。
