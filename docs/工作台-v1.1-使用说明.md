# DengCong OS V1.1 工作台

## 使用流程

1. 在「双模式决策」勾选模型授权并运行。可以提前勾选保存，也可以查看结论后点击「保存本次结果」。保存当前结果不会再次调用模型。保存成功后点击「提交反馈」，进入已有决策的反馈表单。查看未保存结果时，请在刷新或关闭页面前完成保存。
2. 点击「查看这条反馈」或从「反馈管理」打开它。勾选模型授权后点击「分析反馈」。关闭页面后可回来查看结果。重启中断的任务可通过「重试分析」另行授权。
3. 从分析结果打开候选，核对原规则、证据、适用条件和不确定性。选择批准或拒绝，填写理由并输入独立治理凭证。批准后候选显示为待发布。
4. 打开「查看发布差异」，核对版本和完整 Diff。输入页面要求的确认文本、发布理由和独立治理凭证。成功回执显示正式版本和 Git 提交，可打开版本历史。
5. 若显示「需要恢复」，打开「认知进化」中的「发布恢复」。核对操作和 Git 引用，再输入恢复凭证、确认文本和理由。Git 未推进且数据库一致时可取消操作。Git 已推进且准备记录一致时可补齐数据库。出现无法校验的引用时保留阻断并交给运维检查。

## 安全与数据

- `DENGCONG_ENABLE_WEB_GOVERNANCE` 默认关闭。启用后需配置独立的 `DENGCONG_WEB_GOVERNANCE_TOKEN`。服务器继续监听回环地址并通过 SSH 转发访问。工作台保留会话、Host、Origin 和 CSRF 校验。
- Web 审核要求五分钟内重新验证治理凭证。发布和恢复各自需要重新验证，操作确认仅限当前会话与具体计划，最长两分钟并且只消费一次。发布及恢复也受既有 `DENGCONG_ENABLE_PUBLICATION` 开关约束。
- 模型调用另需本人授权并受模型和进化开关约束。工作台一次运行一个反馈分析。单次最多三次模型请求，含一次针对格式或证据引用错误的修正。默认每小时最多 30 次实际发起的分析调用，可用 `DENGCONG_WEB_ANALYSIS_HOURLY_CALLS` 配置 3–300 次。
- PostgreSQL 记录分析尝试、模型调用账目、审核事件、治理回执和授权审计。应用日志仅记录路由、状态及安全错误码。候选只有在人工审批和成功发布后才能进入正式认知；服务器上的私有认知 Git 是版本权威。
- 迁移用新表 `web_analysis_attempts`、`web_analysis_calls` 和 `web_governance_operations` 并写入工作台修订 2。修订 1 和业务记录保留。原 CLI 和 MCP 接口继续可用，Git manifest 格式保持兼容。升级期间暂停旧版 CLI、MCP 和 Web 写入，使各入口统一使用新协调逻辑。旧程序的迁移器及部分发布路径无法处理修订 2 或 Web 审批；需要回退时，以升级前匹配的 Git 与数据库快照为准。

## Ubuntu 升级

模型默认读取超时为 60 秒。较长的非流式请求可在服务的 `.env` 中配置 `DENGCONG_LLM_READ_TIMEOUT_SECONDS=120` 后重启服务。可配置范围为 10–240 秒，连接超时为 5 秒。Web 决策开启知识检索时，总时限至少为模型读取时限加 60 秒。反馈分析的每次模型调用额外预留 5 秒连接时间，已发起的调用照常计入预算。

如下命令按现有部署示例使用 `dengcong-os` 服务、`/home/ubuntu/github/dengcong-os` 和端口 8765。用部署时实际收到的 V1.1 Git 提交或标签替换 `V11_REF`。在数据库备份命令中使用自己的 PostgreSQL 客户端连接配置，保持现有 TLS 校验。

```bash
cd /home/ubuntu/github/dengcong-os
git status --short
sudo systemctl stop dengcong-os
umask 077
backup_dir="$HOME/dengcong-backups/v11-$(date +%Y%m%d-%H%M%S)"
mkdir -p "$backup_dir"
uv run --locked --env-file .env python -m app.web.cli backup-manifest > "$backup_dir/manifest.json"
cognition_repo=$(uv run --locked --env-file .env python -c 'import os; print(os.environ["DENGCONG_COGNITION_REPO"])')
git -C "$cognition_repo" bundle create "$backup_dir/cognition.bundle" --all
PGSERVICE=dengcong-backup pg_dump --format=custom --file="$backup_dir/dengcong.dump"

git fetch origin
read -r -p 'V1.1 Git 提交或标签: ' V11_REF
git switch --detach "$V11_REF"
uv sync --locked
uv run --locked --env-file .env python -m app.web.cli init
```

迁移时输入命令提示的 `init web-schema-2`。在部署端设置独立的 6–20 字符可打印口令，或使用 43–128 字符的 URL 安全随机令牌，将以下字段加入已有的私有 `.env`，保持文件权限 0600。使用已有的受管认知与模型配置。

```dotenv
DENGCONG_ENABLE_WEB_GOVERNANCE=1
DENGCONG_WEB_GOVERNANCE_TOKEN='替换为独立随机凭证'
DENGCONG_WEB_ANALYSIS_HOURLY_CALLS=30
```

```bash
chmod 600 .env
uv run --locked --env-file .env python -m app.web.cli doctor
sudo systemctl start dengcong-os
sudo systemctl status dengcong-os --no-pager
curl --fail http://127.0.0.1:8765/health/live
```

在操作电脑使用现有 SSH 隧道，或运行 `ssh -N -L 127.0.0.1:8765:127.0.0.1:8765 ubuntu@SERVER`。登录工作台并检查「系统运维」。如果 Git 与数据库不一致，先恢复或由本人通过现有 `app.cognition.cli doctor`、`recover` 核对操作，避免从浏览器或服务器强制覆盖正式认知。回退时停止服务，从同一次备份恢复 Git 和 PostgreSQL，切回旧程序并运行其 `restore-verify --manifest` 后再启动。

接口路径、参数与错误详见 [工作台 API](workbench-api-v1.md)。
