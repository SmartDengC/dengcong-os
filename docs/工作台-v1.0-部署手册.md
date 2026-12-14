# DengCong OS V1.0 本地工作台

工作台将原有决策、认知、记忆、知识、认知进化与评估聚合在本地浏览器中。Starlette 和 Uvicorn 提供 HTTP，原生 HTML、CSS、JS 渲染页面，无前端构建链或第三方脚本。原 STDIO MCP 的 18 个工具及既有 CLI 继续使用。

## 架构与权限

| 层 | 职责 |
| --- | --- |
| 应用服务 | MCP 与 HTTP 共享 app.application 中的业务入口，调用已有 LangGraph、存储和版本验证。 |
| HTTP 与 UI | 固定回环监听，服务端认证及授权，页面使用文本节点展示所有不可信内容。 |
| 私有 Git | 提供已验证的正式认知版本。受管 Git/数据库不一致时决策失败关闭。 |
| PostgreSQL | 保存长期记忆、决策、审核与评估。Web 追加一套显式迁移的写入凭据，保存操作类型、请求摘要、对象 ID、操作者和时间。 |
| SuperMew 和模型 | 仅由用户主动发起。健康检查只验证本地配置及数据，不探测外部服务。 |

Web 所有实际决策均需要主动授权，默认不保存。保存决策与反馈要用稳定 UUID 重试键。提交或重试前须明确检查内容。相同键、相同内容且完成时返回原记录。内容不同或操作已尝试且未完成时返回 409。先持久化占位，再请求模型，最后用一笔事务保存业务记录及完成状态。中断后同一键不会重放付费请求。未保存决策不写个人历史。

审批、发布、回滚、恢复、bootstrap、导出、评估执行及标签操作均在本人操作的既有本地 CLI 完成。HTTP 没有这些业务端点。评估页只复用已聚合的评分与比较结果。反馈进入待审核队列，并标记为经本地 Web 会话提交。MCP 仅应接入可信本地客户端。

## 启停与配置（macOS / Linux）

安装现有锁文件的环境，保留 Python 3.11。按照既有 README 完成核心数据库、V0.6 与 V0.7 的显式初始化。

~~~bash
uv sync --locked
uv run --locked --env-file .env python -m app.web.cli doctor
~~~

在目标数据库已有备份后，由本人在交互终端开启 Web 开关并执行迁移。确认文本为 init web-schema-1。

~~~bash
DENGCONG_ENABLE_WEB=1 uv run --locked --env-file .env python -m app.web.cli init
~~~

迁移只新增 web_schema_revision 和 web_operations，可重复执行。应用启动不建表。旧应用可继续运行并保留新表及审计。应用回退时停止新 Web 服务并禁用开关。数据回退先到独立库恢复并验证，避免覆盖正在使用的数据。

| 配置 | 默认 | 用法 |
| --- | --- | --- |
| DENGCONG_ENABLE_WEB | 0 | 本人显式设为 1 后启动或迁移。 |
| DENGCONG_WEB_HOST | 127.0.0.1 | 只接受 127.0.0.1 或 ::1 字面地址。 |
| DENGCONG_WEB_PORT | 8765 | 浏览器必须使用匹配的地址及端口。 |
| DENGCONG_WEB_ACCESS_TOKEN | 未设置 | 从可信本地密码工具生成随机口令，或用 Python 的 secrets.token_urlsafe(32)。在个人配置中保管。 |
| DENGCONG_ENABLE_MODEL_CONTEXT | 0 | 独立控制向可信模型发送所选证据。 |
| DENGCONG_ENABLE_EVOLUTION / DENGCONG_ENABLE_FEEDBACK | 0 | 控制保存及反馈。工作台不会替用户开启。 |

配置由本人修改。启动命令如下，默认打开 http://127.0.0.1:8765/。使用 Ctrl+C 停止。MCP 仍由 MCP 客户端管理，Web 启停不需要重启 MCP。默认不安装开机启动项。

~~~bash
uv run --locked --env-file .env python -m app.web.cli serve
~~~

登录口令通过 JSON 交换短期会话，Cookie 为 HttpOnly / SameSite=Strict。本地纯 HTTP 的 Cookie 不设置 Secure，服务不接受 TLS 终止代理或转发头。会话 30 分钟到期，服务重启或退出会使其失效。写入、外部检索和模型 POST 校验精确 Origin、CSRF 和 JSON Content-Type。浏览器持久存储仅存主题偏好。登录频率每分钟最多 6 次尝试，单进程模型请求每小时最多 30 次且一次仅运行一个，知识请求每分钟最多 20 次。停止等待不能保证外部供应商终止计费。

工作台将 JSON 操作日志写到本地标准错误流。日志只含操作名、内部请求 ID、状态、耗时及安全错误码。Uvicorn 访问日志默认关闭。诊断报告中的 `not_tested` 表示外部依赖未被调用，`unavailable` 表示当前配置或依赖不可用。健康探测和自动启动均不发送真实题目。

| 故障 | 操作 |
| --- | --- |
| 401 / 会话过期 | 重新登录。重启后需要重新认证。 |
| 403 | 核对本地地址、独立业务开关、授权勾选和 CSRF。 |
| 409 / 写入结果不明 | 先检查决策历史。不要用新请求编号盲目重发。 |
| 503 / recovery_required | 停止正式认知决策，按 V0.6 手册由本人检查并恢复。 |
| 503 / 迁移或依赖不可用 | 用 doctor 核对版本与配置。空数据与依赖失败分别显示。 |

如本地 Web 中断留下待确认写入，停止所有 Web 进程，核对历史与请求编号，再在交互终端确认关闭。关闭只把未完成的 Web 记录标为失败，不重跑模型、不修改业务记录。

~~~bash
uv run --locked --env-file .env python -m app.web.cli pending
DENGCONG_ENABLE_WEB=1 uv run --locked --env-file .env python -m app.web.cli reconcile REQUEST_ID
~~~

## 备份与隔离恢复

1. 停止 Web 与其他写入者，包括 MCP 写调用、发布 CLI 和评估运行。确认 V0.6 doctor 正常且无待恢复操作。用 backup-manifest 记录当前 version_id、commit、内容 SHA-256 与数据库版本。
2. 在同一停写窗口，使用 PostgreSQL 服务配置备份数据库，并归档整个私有 bare Git，包括 marker、objects、refs、config 和保留包。单独记录 PostgreSQL 版本、备份 UTC 时间和各文件 SHA-256。配置及钥匙放在本人受控的独立安全位置。SuperMew 由相应服务管理员单独备份。
3. 在隔离实例恢复数据库到新名称，将 Git 解包到独立目录。恢复前核对归档散列。配置隔离实例的 DB URL、Git 路径及 managed 模式，再执行 restore-verify。确认历史决策、候选审核事件和评估报告仍可读取。
4. 由本人决定是否切换环境。Git 和数据库从两个任意时刻备份无法保证一致。

~~~bash
uv run --locked --env-file .env python -m app.web.cli backup-manifest > ./backup-manifest.json
pg_dump --dbname=service=dengcong --format=custom --file=./dengcong.dump
tar -C /absolute/private-parent -cf ./cognition.tar dedicated-private-cognition.git
shasum -a 256 backup-manifest.json dengcong.dump cognition.tar

# 在独立数据库和目录中恢复
pg_restore --exit-on-error --dbname=service=dengcong_isolated ./dengcong.dump
uv run --locked --env-file /absolute/isolated.env python -m app.web.cli restore-verify --manifest ./backup-manifest.json
~~~

## 本人验收

1. 审阅测试和迁移，核对备份后运行 doctor、init、serve。使用本机回环地址登录，并确认退出后 API 为 401。
2. 对同一学习或交付问题分别运行辅助决策和数字分身，核对证据、模式、认知版本。先不保存一次，再明确保存一次，比较工作台历史与 MCP 当前版本。
3. 有本人反馈时明确提交，确认仍为 pending_review。对同一请求编号验证不会新增第二条记录。
4. 查看认知历史、待审候选、Diff、评估覆盖率及 A/B。核对同一 Git commit/hash 和发布账本在只读浏览前后一致。
5. 停止并重启 Web，确认已有会话失效且历史保留。另在隔离环境完成 Git/PG 成对恢复。

首发只交付本地直接运行方式。Docker/Compose 为可选项，未交付容器部署包。公网接入、自动升级与正式发布不在这次运行范围内。

API 参数与错误契约见 [V1.0 HTTP API](workbench-api-v1.md)。
