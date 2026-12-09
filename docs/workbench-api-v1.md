# V1.0 HTTP API

默认地址 http://127.0.0.1:8765。只接受配置的回环 Host 和端口。无公开 Swagger 或 OpenAPI 路由。GET 请求不调用模型或写入业务数据库。

## 认证

1. GET /api/v1/auth/challenge 获取一次性 csrf_token，同时收到短时匿名挑战 Cookie。
2. POST /api/v1/auth/login 发送 {"token":"本人配置的口令"}。请求头含精确 Origin、Content-Type: application/json 和 X-CSRF-Token。成功返回会话 Cookie 与新的 csrf_token。
3. 后续请求带会话 Cookie。POST 还需精确 Origin 和会话 CSRF。GET /api/v1/auth/session 可取得当前会话的 CSRF。
4. POST /api/v1/auth/logout 发送 {}，使服务端会话失效。

页面外壳、CSS、JS、最小存活检查及登录挑战无需会话。所有业务接口和就绪检查均需会话。业务结果以 JSON 返回，并带有 `Cache-Control: no-store`。页面以文本呈现返回内容中的 HTML、指令和代码块。

## 端点

| 方法 | 路径 | 参数及返回 |
| --- | --- | --- |
| GET | /health/live | 仅 status。无需会话。 |
| GET | /health/ready | 已认证。就绪时 200，未就绪时 503，正文为健康状态。 |
| GET | /api/v1/system/status | 时间、核心依赖、版本、开关及未完成操作计数。 |
| POST | /api/v1/decisions | question、mode、keywords、include_knowledge、authorize_model、save_run、authorize_save、request_id。返回模式、结论、证据。保存时返回具有 run_id 的持久快照。 |
| GET | /api/v1/decisions | limit 默认 20，上限 50，offset 默认 0。只返回摘要和 next_offset。 |
| GET | /api/v1/decisions/{run_id} | 已保存的运行正文及证据快照。 |
| POST | /api/v1/feedback | title、feedback、occurred_on、run_id、request_id、confirmed。返回待审核记录。 |
| GET | /api/v1/memory | query、kind 可选、limit 上限 20。kind 接受 decision、experience、feedback。 |
| POST | /api/v1/knowledge/search | query、top_k 默认 5，上限 10。匹配为空返回 200，依赖故障返回 503。 |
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

保存需要额外明确 authorize_save=true 及 request_id UUID。反馈需要保存的 run_id 和 confirmed=true。请求编号应该为当前操作生成，并在明确重试时保持原值。Web 写入不会修改候选审核或发布状态。Web 无认知审批、发布、回滚、恢复、导出、评估执行或标签接口。

普通错误正文为 {"error":{"code":"invalid_input","message":"请求参数或格式无效。","request_id":"生成的编号","retryable":false}}。错误码覆盖 400 输入/Host、401 认证、403 授权、404 记录或路由、409 冲突或已尝试、413 大小限制、415 媒体类型、429 限流、503 依赖未就绪。请求体上限 32 KiB，响应上限 1 MiB。恢复失败时，先核对既有记录再决定是否产生新请求。
