# V1.0 HTTP API

默认地址 http://127.0.0.1:8765。只接受配置的回环 Host 和端口。无公开 Swagger 或 OpenAPI 路由。GET 请求不调用模型或写入业务数据库。

## 认证

1. GET /api/v1/auth/challenge 获取一次性 csrf_token，同时收到短时匿名挑战 Cookie。
2. POST /api/v1/auth/login 发送 {"token":"本人配置的口令"}。请求头含精确 Origin、Content-Type: application/json 和 X-CSRF-Token。成功返回会话 Cookie 与新的 csrf_token。
3. 后续请求带会话 Cookie。POST 还需精确 Origin 和会话 CSRF。GET /api/v1/auth/session 可取得当前会话的 CSRF。
4. POST /api/v1/auth/logout 发送 {}，使服务端会话失效。

页面外壳、CSS、JS、最小存活检查及登录挑战无需会话。所有业务接口和就绪检查均需会话。业务结果以 JSON 返回，并带有 `Cache-Control: no-store`。页面以文本呈现返回内容中的 HTML、指令和代码块。

## 端点

时间字段使用北京时间（Asia/Shanghai），格式为 `YYYY-MM-DD HH:mm:ss`。纯日期字段（例如 `occurred_on`）使用 `YYYY-MM-DD`。

| 方法 | 路径 | 参数及返回 |
| --- | --- | --- |
| GET | /health/live | 仅 status。无需会话。 |
| GET | /health/ready | 已认证。就绪时 200，未就绪时 503，正文为健康状态。 |
| GET | /api/v1/system/status | 时间、核心依赖、版本、开关及未完成操作计数。模型上下文、反馈、进化和评估模型调用反映界面覆盖层。 |
| GET | /api/v1/system/runtime-settings | 四项功能开关、分析每小时上限、MiMo 密钥掩码与音色、来源和治理是否启用。不返回密钥明文。 |
| POST | /api/v1/system/runtime-settings | flags、tts.voice、tts.api_key、tts.clear_api_key、analysis_hourly_calls（3–300）、confirm_enable。打开原先关闭的开关时，已启用治理则需五分钟内的治理复验，否则 confirm_enable=true。空密钥保留已保存的界面密钥。修改上限不需要额外确认。 |
| POST | /api/v1/system/runtime-settings/reset | 空对象。删除界面覆盖层并回到环境变量。 |
| POST | /api/v1/speech/mimo | text 最多 1200 字符，authorize_mimo=true。需配置服务端 MiMo API Key，成功返回 audio/mpeg。 |
| POST | /api/v1/decisions | question、mode、keywords、include_knowledge、authorize_model、save_run、authorize_save、request_id、prepare_save。保存时返回具有 run_id 的持久快照。未保存且 prepare_save=true 时返回当前会话可用的 draft_id。 |
| POST | /api/v1/decisions/drafts/{id}/save | authorize_save=true。保存服务端保留的原始结果，返回具有 run_id 的快照。重复请求返回同一记录。草稿最多保留 15 分钟，最长到当前会话结束。 |
| GET | /api/v1/decisions | limit 默认 20，上限 50，offset 默认 0。只返回摘要和 next_offset。 |
| GET | /api/v1/decisions/{run_id} | 已保存的运行正文及证据快照。 |
| GET | /api/v1/questions | 提问记录。可用 q 按问题正文搜索，limit 默认 20、上限 100，offset 默认 0。返回 questions 和 next_offset。 |
| POST | /api/v1/questions/{id}/edit | question 为编辑后的问题正文，返回 updated。只更新提问记录。 |
| POST | /api/v1/questions/{id}/delete | 请求体为空对象。删除提问正文，返回 deleted。 |
| POST | /api/v1/feedback | title、feedback、occurred_on、run_id、request_id、confirmed。返回待审核记录。 |
| GET | /api/v1/memory | query、kind 可选、limit 上限 20。kind 接受 decision、experience、feedback。 |
| POST | /api/v1/knowledge/search | query、top_k 默认 5，上限 10。返回 provider 和 matches，文件检索另有 revision 与 relaxed。匹配为空返回 200，依赖故障返回 503。 |
| GET | /api/v1/knowledge/source | 查看已保存的来源列表、各来源启用的快照、最近一次失败原因、GitHub 令牌掩码和全局同步代理。不返回令牌明文。 |
| POST | /api/v1/knowledge/source | 保存设置。本地源使用 kind=local 和 directory，GitHub 源使用 kind=github、url、branch 和 subdirectory，并可带 github_token、clear_github_token。令牌写入凭据文件，不进入 state.json。空令牌保留已保存的界面令牌。 |
| POST | /api/v1/knowledge/source/sync | 兼容原有的默认来源同步入口。 |
| POST | /api/v1/knowledge/source/add | 保存新来源并返回 saved_source_id。GitHub 源可同时提交 github_token。 |
| POST | /api/v1/knowledge/github-proxy | choice 为 env、direct 或 url。url 为不含账号的 HTTP(S) 地址。env 删除界面代理并回到环境变量。 |
| POST | /api/v1/knowledge/source/{source_id} | 更新指定知识源的设置。字段与保存设置相同。 |
| POST | /api/v1/knowledge/source/{source_id}/sync | 同步指定来源，成功后更新该来源快照。并发同步返回 409。 |
| POST | /api/v1/knowledge/source/{source_id}/remove | 移除指定来源及其检索快照。 |
| GET | /api/v1/cognition/current | 当前模式、哈希、提交与版本。 |
| GET | /api/v1/cognition/search | query、limit 上限 20。 |
| GET | /api/v1/cognition/versions | limit 上限 50，最新版本在前。 |
| GET | /api/v1/cognition/versions/{id} | 历史版本元数据及规则来源。 |
| GET | /api/v1/cognition/proposals | status 可选、limit 上限 50。返回轻量候选摘要。 |
| GET | /api/v1/cognition/proposals/{id} | 候选正文、审核事件、生效状态。 |
| GET | /api/v1/cognition/proposals/{id}/preview | 有界差异和预览计划摘要。 |
| GET | /api/v1/evaluation/runs | limit 上限 50，只返回运行摘要。 |
| GET | /api/v1/evaluation/runs/{id}/report | 聚合指标、计数、分母、非敏感诊断码。 |
| GET | /api/v1/evaluation/compare | a 和 b 为运行 UUID。保留设置差异与共同覆盖率。 |

决策请求示例：

~~~json
{
  "question": "深入学习 RAG 时，哪些链路适合自己实现？",
  "mode": "twin",
  "keywords": ["RAG", "学习"],
  "include_knowledge": false,
  "authorize_model": true,
  "save_run": false
}
~~~

保存需要额外明确 authorize_save=true 及 request_id UUID。反馈需要保存的 run_id 和 confirmed=true。请求编号应该为当前操作生成，并在明确重试时保持原值。反馈提交保存原始证据；审核、发布与恢复使用独立的治理端点。回滚、导出与评估写入沿用现有运维入口。

普通错误正文为 {"error":{"code":"invalid_input","message":"请求参数或格式无效。","request_id":"生成的编号","retryable":false}}。错误码覆盖 400 输入/Host、401 认证、403 授权、404 记录或路由、409 冲突或已尝试、413 大小限制、415 媒体类型、429 限流、503 依赖未就绪。请求体上限 32 KiB，响应上限 1 MiB。恢复失败时，先核对既有记录再决定是否产生新请求。

## V1.1 反馈分析与治理

受管工作台的治理写入需要启用 Web 治理并配置独立凭证，见[部署手册](工作台-v1.0-部署手册.md)。已发布候选的 `effective_status` 为 `active`、`inactive` 或 `unknown`。未知或缺失时显示待核验，不能用 `effective=false` 推断未生效。

发布冲突返回 409，`review_required` 提示重新审核，`conflict` 提示刷新计划。503 中的 `recovery_required` 需核对发布状态，`publication_error` 需检查配置或版本完整性，`dependency_unavailable` 表示依赖暂不可用。重试前先核对操作回执。

以下路径以 `/api/v1` 开头。业务写入使用现有同源 JSON 和 CSRF 校验。写入的 `request_id` 是 UUID；等待结果或响应丢失时保留原编号，新一次人工操作使用新编号。

| 方法 | 路径 | 参数及返回 |
| --- | --- | --- |
| GET | `/feedback` | `q`、`status`、`limit`（默认 20，上限 50）、`offset`。返回 `feedback` 及 `next_offset`。 |
| GET | `/feedback/{id}` | `limit`（默认 10，上限 20）、`offset`。返回原反馈、关联决策、分析尝试、候选及下一页位置。老反馈可无关联决策。 |
| POST | `/feedback/{id}/analyses` | `request_id`、`authorize_model: true`、`reanalyze`。排队或运行中返回 202 和 `attempt_id`。同一编号的已完成尝试返回 200。 |
| GET | `/feedback/{id}/analyses/{attempt}` | 状态、调用计数、分析报告、错误及生成的候选 ID。 |
| POST | `/auth/governance/verify` | `token`、`action`。审核使用 `review`。发布、生效、撤销和恢复分别使用 `publish`、`activate`、`withdraw` 或 `recover`，另需绑定 `target` 和 `digest`，返回 `confirmation_token` 与有效秒数。 |
| POST | `/cognition/proposals/{id}/review` | `request_id`、`decision`（`approve` 或 `reject`）、`reason`、`digest`、`baseline_version_id`。候选摘要取自候选详情的 `proposal_digest`。返回治理回执和审核事件。 |
| GET | `/cognition/proposals/{id}/publication-plan` | 返回完整计划元数据，包含当前版本、目标版本、`plan_digest` 和 `confirmation_text`。后续 Diff 页传 `offset=next_offset` 和 `digest=plan_digest`，直至 `next_offset` 为 null。原有 `/preview` 维持有界预览契约。 |
| POST | `/cognition/proposals/{id}/publish` | `request_id`、`reason`、`digest`、`confirmation_text`、`confirmation_token`。绑定第 2 版发布计划。成功返回 published_pending_activation，正式版本不变。 |
| GET | `/cognition/publications` | 返回当前一致性检查结果，以及存在时需恢复的操作与相关 Git 提交。 |
| GET | `/cognition/publications/{id}/recovery-plan` | 返回原计划、实际与预期 Git 引用、准备状态、目标版本、`recovery_action`、`recovery_digest` 和确认文本。 |
| POST | `/cognition/publications/{id}/recover` | 确认字段同发布。`digest` 使用 `recovery_digest`，凭证验证动作使用 `recover`。 |
| GET | `/cognition/versions/{id}/activation-plan` | 核对生效版本、活动基线和计划摘要。 |
| GET | `/cognition/versions/{id}/withdrawal-plan` | 核对撤销对象和计划摘要。 |
| POST | `/cognition/versions/{id}/activate` | 与发布使用相同字段，须单独验证 activate 和 plan_digest。返回 activated。 |
| POST | `/cognition/versions/{id}/withdraw` | 单独验证 withdraw 和 plan_digest。返回 withdrawn，不切换正式认知。 |
| GET | `/governance/operations/{id}` | 按请求编号读取审核、发布或恢复回执。 |

反馈筛选支持 `unanalysed`、`queued`、`running`、`candidate`、`no_change`、`insufficient_evidence`、`failed`、`interrupted`。每次尝试保留错误或结构化结果。原反馈的 `status` 是证据原有审核状态。重新分析另建尝试，之前的候选及审核仍可查。

对部分提交，发布回执可能返回 `recovery_required`，其原始操作状态以 `result.state` 为准。恢复计划只有 `cancel` 和 `finalize` 可执行。相同 `request_id` 和业务请求返回已有回执；改写同一编号的内容返回 `idempotency_conflict`。确认凭证在服务端消费，不能用于另一个请求。相同摘要的剩余 Diff 页若基线变化返回 `stale_plan`，需要重新看完整预览。

写入关闭、验证失败或操作凭证不匹配返回 403。状态、基线和计划冲突返回 409。操作未能安全执行时，优先查询回执和发布恢复状态。分析调用预算耗尽保留在尝试报告中，错误码为 `budget_exhausted`。

第 2 版协议要求重新获取发布计划。GET /api/v1/cognition/publications 返回 pending_version_id。工作台在“待生效版本与恢复”中选择动作，分别输入理由、独立凭证及预览确认文本。评估不是前置条件。待生效版本必须先人工撤销才能回滚。恢复只能取消操作或完成原授权范围内的账本登记。
