# DengCong OS V1.0 服务器部署与故障处理手册

> 整理日期：2026-12-10  
> 部署方式：Ubuntu + Python 3.11 + uv + Systemd + SSH 本地端口转发  
> 部署状态：用户已确认服务器部署成功。本文记录实际出现的诊断结果与推荐复现流程；未收到最终 doctor 输出、实际 service 文件或最终 SuperMew 地址，因此不将这些示例视为已核实的线上配置。

## 1. 部署架构与环境

```text
Mac / PC 浏览器
  http://127.0.0.1:8765
          │ SSH 加密隧道
          ▼
Ubuntu 云服务器
  127.0.0.1:8765
  Systemd → uv → DengCong OS Web (Uvicorn)
          ├── 远程 PostgreSQL（与原 Mac 共用）
          ├── 私有受管认知 Git 仓库（服务器本地）
          ├── SuperMew 知识库
          └── OpenAI-compatible 模型服务
```

| 项目 | 配置 |
| --- | --- |
| 服务器账号 | `ubuntu` |
| 主项目仓库 | `SmartDengC/dengcong-os` |
| 源码目录 | `/home/ubuntu/github/dengcong-os` |
| Python | 3.11（由 uv 管理） |
| Web 监听 | `127.0.0.1:8765` |
| Systemd 服务名 | `dengcong-os`（本文建议名称） |
| 数据库 | 现有远程 PostgreSQL，不新建、不覆盖 |
| 认知模式 | `managed` |
| 认知仓库 | `/home/ubuntu/dengcong-cognition-restored.git`（本文示例目录） |
| 客户端访问 | SSH 隧道 + Web Access Token |

V1.0 默认只允许回环监听，并精确校验 Host、Origin、CSRF。采用 SSH 隧道无需修改应用源码，也无需公开 8765 端口。本文聚焦这一原始部署方案，不包含另行讨论的 Caddy 公网 HTTPS 改造。

下文的 `SERVER_IP`、凭据、私有仓库路径均为待替换参数；命令分别标注在 Mac 或 Ubuntu 执行。

## 2. Ubuntu：准备运行环境

如源码已存在，直接进入目录；如未克隆，使用有仓库权限的 Git 凭据执行克隆：

```bash
# 仅在尚未安装依赖或 uv 时执行相应命令
sudo apt update
sudo apt install -y git curl ca-certificates
# uv 未安装时：使用官方安装器，先核对来源
curl -LsSf https://astral.sh/uv/install.sh | sh
export PATH="$HOME/.local/bin:$PATH"

# 仅首次克隆时执行
# mkdir -p ~/github && cd ~/github
# git clone https://github.com/SmartDengC/dengcong-os.git

cd /home/ubuntu/github/dengcong-os
uv python install 3.11
uv sync --locked
command -v uv
```

建议 Mac 和服务器保持兼容的项目版本，用 `git rev-parse HEAD` 核对提交。已有本地改动时先检查 `git status`，不要直接覆盖。

## 3. Ubuntu：配置环境变量

```bash
cd /home/ubuntu/github/dengcong-os
cp -n .env.example .env
chmod 600 .env
nano .env
```

参考配置（在已有 `.env` 中按需修改，保留实际有效值；不要直接用占位符覆盖原配置）：

```dotenv
# 沿用 Mac 的数据库连接配置；如 TLS CA 路径为 Mac 专用路径，改为服务器路径
DENGCONG_DATABASE_URL='postgresql+psycopg://USER:PASSWORD@DB_HOST:5432/DB_NAME?sslmode=verify-full&sslrootcert=/absolute/path/to/ca.pem&connect_timeout=10'

# 私有认知仓库在后续迁移完成后指向实际目录
DENGCONG_COGNITION_MODE=managed
DENGCONG_COGNITION_REPO=/home/ubuntu/dengcong-cognition-restored.git
# 原始 legacy Skill 的实际路径（如仍需使用）
DENGCONG_SKILL_PATH=/home/ubuntu/github/dengcong-skill/SKILL.md

DENGCONG_ENABLE_WEB=1
DENGCONG_WEB_HOST=127.0.0.1
DENGCONG_WEB_PORT=8765
DENGCONG_WEB_ACCESS_TOKEN='REPLACE_WITH_RANDOM_TOKEN'

# 按本人明确授权启用，不需要的开关保持 0
DENGCONG_ENABLE_MODEL_CONTEXT=1
DENGCONG_ENABLE_FEEDBACK=1
DENGCONG_ENABLE_EVOLUTION=1
DENGCONG_ENABLE_PUBLICATION=1
DENGCONG_ENABLE_EVALUATION=1
DENGCONG_ENABLE_EVALUATION_MODEL_CALLS=1
DENGCONG_ENABLE_SKILL_EXPORT=0

DENGCONG_LLM_URL='https://MODEL_HOST/v1/chat/completions'
DENGCONG_LLM_API_KEY='REPLACE_LOCALLY'
DENGCONG_LLM_MODEL='MODEL_ID'

SUPERMEW_RETRIEVE_URL='https://KNOWLEDGE_HOST/api/v1/knowledge/retrieve'
SUPERMEW_TOKEN='REPLACE_LOCALLY'
SUPERMEW_KNOWLEDGE_BASE_ID='KB_ID'
```

生成 Web 访问口令（仅在首次配置或主动轮换时执行，妥善保存结果）：

```bash
uv run --locked python -c 'import secrets; print(secrets.token_urlsafe(32))'
```

注意：不要提交 `.env`、真实 Token、数据库密码、模型 API Key 或认知仓库到公开 Git 仓库。模型上下文开启意味着选中的个人证据可能发送给所配置的可信模型。

## 4. Ubuntu：检查数据库与表结构

```bash
uv run --locked --env-file .env python -m app.web.cli doctor
```

本次实际部署中数据库、Core、Publication、Evaluation 和 Web Schema 已经全部正常，因此无需重复初始化。`doctor` 退出码非零可能只是 `ready: false`，不代表 Python 启动失败。

如其他环境确实缺少表结构，先备份并在隔离库验证，再按缺失模块执行显式迁移。下面是**仅供新环境或缺失模块使用**的顺序，不是本次已有共享数据库需要重复执行的步骤：

```bash
uv run --locked --env-file .env python -m app.memory.cli init
uv run --locked --env-file .env python -m app.evolution.cli init
DENGCONG_ENABLE_PUBLICATION=1 uv run --locked --env-file .env python -m app.cognition.cli init
DENGCONG_ENABLE_EVALUATION=1 uv run --locked --env-file .env python -m app.evaluation.cli init
DENGCONG_ENABLE_WEB=1 uv run --locked --env-file .env python -m app.web.cli init
```

认知、评估和 Web 等迁移可能要求交互式确认，按实际提示输入；Web 初始化确认文本为 `init web-schema-1`。不要为了消除认知故障而重新 bootstrap 或删除历史表。

## 5. 迁移 Mac 私有认知 Git（本次关键步骤）

### 5.1 Mac：停止写入并确认原认知状态

迁移期间停止 Mac 和 Ubuntu 两端 Web、MCP 写调用、认知发布和评估任务；建议使用 PostgreSQL 服务商备份或 `pg_dump` 创建同一停写窗口的备份。两端共用一个 PostgreSQL，正常迁移不需要执行 `pg_restore`。

如果 Ubuntu 已经启动服务，可先在 Ubuntu 执行 `sudo systemctl stop dengcong-os`。

在 Mac 的 `dengcong-os` 项目目录执行：

```bash
uv run --locked --env-file .env python -m app.cognition.cli doctor
```

要求 `status: ok`。若 Mac 也显示 `recovery_required`，先按第 9.1 节处理，不要继续打包错误状态。

### 5.2 Mac：生成清单并打包

```bash
umask 077
uv run --locked --env-file .env python -m app.web.cli backup-manifest \
  > ~/dengcong-backup-manifest.json
```

确认命令成功后再执行：

```bash
COG_REPO=$(uv run --locked --env-file .env python -c 'import os; print(os.environ["DENGCONG_COGNITION_REPO"])')
printf '%s\n' "$COG_REPO"
ls -ld "$COG_REPO"

tar -czf ~/dengcong-cognition.tar.gz -C "$COG_REPO" .
(cd "$HOME" && shasum -a 256 dengcong-cognition.tar.gz dengcong-backup-manifest.json > dengcong-migration.sha256)
```

必须归档完整的私有 bare Git 仓库，包括 objects、refs、config、受管标记及保留包，不是仅复制 SKILL.md，也不是只 clone 普通 `dengcong-skill` 仓库。`backup-manifest` 要求 managed 认知已就绪、相关 schema 正常、Web 与 Evaluation 无待处理写入；如果失败，先排查而不是传输空清单。

### 5.3 Mac：上传文件

```bash
scp ~/dengcong-cognition.tar.gz \
    ~/dengcong-backup-manifest.json \
    ~/dengcong-migration.sha256 \
    ubuntu@SERVER_IP:~/
```

### 5.4 Ubuntu：校验、解压及配置

```bash
cd "$HOME"
sha256sum -c dengcong-migration.sha256
```

仅在散列校验全部通过时执行（新目录已存在时停止并选择另一新目录，不覆盖）：

```bash
umask 077
mkdir -m 700 ~/dengcong-cognition-restored.git && \
  tar -xzf ~/dengcong-cognition.tar.gz -C ~/dengcong-cognition-restored.git

cd /home/ubuntu/github/dengcong-os
cp -p .env .env.bak
nano .env
```

确认：

```dotenv
DENGCONG_COGNITION_MODE=managed
DENGCONG_COGNITION_REPO=/home/ubuntu/dengcong-cognition-restored.git
DENGCONG_ENABLE_PUBLICATION=1
```

认知仓库必须使用真实绝对路径，不使用符号链接，不嵌套在其他 Git 工作区内，且服务账号具有所需读写权限。

### 5.5 Ubuntu：版本一致性验收

```bash
uv run --locked --env-file .env python -m app.cognition.cli doctor
uv run --locked --env-file .env python -m app.web.cli restore-verify \
  --manifest ~/dengcong-backup-manifest.json
```

预期：认知 `status: ok`，恢复验证 `verified: true`；版本 ID、Git Commit、正文 SHA-256、schema revision 与清单匹配。

**重要：后续只允许一个权威受管认知 Git 仓库执行发布。** Mac 与 Ubuntu 的 Git 仓库是独立副本，即使共用 PostgreSQL，也不会自动同步 Git ref。切换到服务器后，停止 Mac 端对旧副本的发布、回滚、bootstrap、recover 等写入；未来切回 Mac 前须重新同步完整仓库并验证。

## 6. Ubuntu：知识库和模型联调

### 6.1 SuperMew 地址

若 SuperMew 与 DengCong OS 在同一服务器，且端口确认为 8010：

```bash
sudo ss -lntp | grep ':8010'
curl -I --max-time 5 http://127.0.0.1:8010/docs
```

本地连通后可以使用：

```dotenv
SUPERMEW_RETRIEVE_URL='http://127.0.0.1:8010/api/v1/knowledge/retrieve'
```

保留实际已验证的端口及接口路径。若在另一台服务器，使用其可信 HTTPS 检索地址；仅有 HTTP 时应使用安全隧道或为知识服务配置 HTTPS，不应放开公网 HTTP 校验。

### 6.2 实际检索验证

```bash
cd /home/ubuntu/github/dengcong-os
uv run --locked --env-file .env python - <<'PY'
import asyncio
from app.knowledge.supermew import SuperMewProvider

async def main():
    provider = SuperMewProvider.from_env()
    results = await provider.search("RAG", top_k=3)
    print("检索成功，返回数量:", len(results))

asyncio.run(main())
PY
```

返回数量大于 0 表示该次检索命中；返回 0 不一定是故障，可换成已确认入库的关键词。此命令不输出凭据或原文，但会向知识服务发送查询。

### 6.3 Web doctor

```bash
uv run --locked --env-file .env python -m app.web.cli doctor
```

期望 `ready: true`、认知及各核心表检查 `ok`、Model 和 Knowledge 至少为 `not_tested`（配置构造通过），并核对 `pending_operations`。模型的真正验证在登录工作台后执行一次不保存的辅助决策，核对返回结果和证据来源。

## 7. Ubuntu：Systemd 持久化部署

### 7.1 前台试运行（可选）

```bash
cd /home/ubuntu/github/dengcong-os
uv run --locked --env-file .env python -m app.web.cli serve
```

另开终端执行 `curl -I http://127.0.0.1:8765/`；检查能否收到 HTTP 响应。完成后在前台终端按 Ctrl+C 停止，避免与 Systemd 重复占用端口。

### 7.2 创建服务

```bash
command -v uv
sudo nano /etc/systemd/system/dengcong-os.service
```

示例（若 `command -v uv` 结果不同，修改 ExecStart 为实际绝对路径；如已有服务文件，先核对，不盲目覆盖）：

```ini
[Unit]
Description=DengCong OS V1.0 Web Workbench
Wants=network-online.target
After=network-online.target

[Service]
Type=simple
User=ubuntu
Group=ubuntu
WorkingDirectory=/home/ubuntu/github/dengcong-os
Environment=HOME=/home/ubuntu
Environment=PYTHONUNBUFFERED=1
ExecStart=/home/ubuntu/.local/bin/uv run --locked --env-file .env python -m app.web.cli serve
Restart=on-failure
RestartSec=5
UMask=0077

[Install]
WantedBy=multi-user.target
```

这里使用 uv 的 `--env-file` 加载项目配置，不额外在 unit 中复制密码或 Token。确保项目、uv 和认知仓库均能被 `ubuntu` 用户访问。服务启动不执行数据库初始化。

### 7.3 启动并验证

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now dengcong-os
sudo systemctl status dengcong-os --no-pager
sudo journalctl -u dengcong-os -n 50 --no-pager
sudo ss -lntp | grep ':8765'
```

预期服务 `active (running)`，端口只监听 `127.0.0.1:8765`。若服务已经运行且刚修改 unit 或 `.env`，执行 `sudo systemctl restart dengcong-os` 使配置生效。

## 8. Mac / PC：SSH 隧道访问工作台

在本地电脑（不是 Ubuntu 服务器）运行：

```bash
ssh -N -T \
  -o ExitOnForwardFailure=yes \
  -o ServerAliveInterval=30 \
  -o ServerAliveCountMax=3 \
  -L 127.0.0.1:8765:127.0.0.1:8765 \
  ubuntu@SERVER_IP
```

浏览器打开：<http://127.0.0.1:8765/>，使用 `.env` 中的 Web Access Token 登录。SSH 终端保持运行；关闭终端或按 Ctrl+C 会断开隧道，但不会停止服务器的 Systemd 服务。

可选：将配置加入本地 `~/.ssh/config`：

```sshconfig
Host dengcong-os
    HostName SERVER_IP
    User ubuntu
    LocalForward 127.0.0.1:8765 127.0.0.1:8765
    ExitOnForwardFailure yes
    ServerAliveInterval 30
    ServerAliveCountMax 3
```

以后执行 `ssh -NT dengcong-os` 即可。

注意：V1.0 精确校验 `Host` 与 `Origin`，默认必须使用 `http://127.0.0.1:8765`，不要改成 `localhost`、服务器 IP 或任意其他本地端口。若本地 8765 被占用，先停止占用进程；如需更改端口，应同时修改服务配置、隧道两端端口及浏览器地址。

云安全组只需允许可信来源访问 SSH 端口（默认 22），不需要新增开放 8765、5432 或 SuperMew 端口。推荐 SSH 密钥认证，勿将 SSH 转发绑定到 `0.0.0.0`。

## 9. 本次部署故障记录与解决方法

### 9.1 Cognition：`recovery_required`

**实际现象（2026-12-09 的首次服务器 doctor）：**

```json
{
  "milestone": "V1.0",
  "status": "degraded",
  "ready": false,
  "version": null,
  "checks": {
    "database": {"status": "ok", "dialect": "postgresql"},
    "core_schema": {"status": "ok"},
    "publication_schema": {"status": "ok", "revision": 1},
    "evaluation_schema": {"status": "ok", "revision": 1},
    "web_schema": {"status": "ok", "revision": 1},
    "cognition": {"status": "recovery_required"},
    "model": {"status": "not_tested"},
    "knowledge": {"status": "unavailable"}
  },
  "pending_operations": {"evaluation": 0, "web": 0}
}
```

**原因分析：** 数据库连接与 schema 均正常，直接阻碍 `ready: true` 的是认知模块。受管认知版本同时依赖 PostgreSQL 的版本账本和本地私有 Git 的活动 ref、manifest 与 Git 对象。Mac 当时无法使用，私有认知 Git 尚未迁移，是当时最可能的原因；由于未提供独立 cognition doctor 的实际错误详情，不能断言具体是哪一项校验失败。

**处理：** Mac 恢复使用后，按第 5 节迁移完整私有认知仓库，执行 `cognition doctor` 和 `restore-verify`。

若再次出现故障，优先执行只读检查：

```bash
uv run --locked --env-file .env python -m app.cognition.cli doctor
grep -E '^DENGCONG_(COGNITION_MODE|COGNITION_REPO|SKILL_PATH)=' .env
```

- Git ref 与数据库不匹配、仓库缺失或版本对象缺失：核对路径、文件权限和备份，恢复匹配的完整仓库；不要重新 bootstrap、强制修改 ref 或直接更新数据库账本。
- 若 doctor 返回待恢复 `operation_id`：在已确认对应权威仓库、备份且停止其他写入的前提下，按 V0.6 文档检查操作状态，并由本人确认 `recover`：

  ```bash
  uv run --locked --env-file .env python -m app.cognition.cli recover OPERATION_ID
  ```

  此命令要求交互确认、理由及正确的操作 UUID；它不是修复缺少 Git 仓库的通用命令。
- 若原私有 Git 暂不可用：可另行评估只读/不保存的 legacy 临时方案，使用可信的原始 SKILL.md 并关闭进化、反馈、发布和导出。它不是正式认知恢复，不建议用于替代原有正式版本。

### 9.2 Knowledge：SuperMew HTTP 地址被拒绝

**实际报错（Ubuntu 执行知识库检索测试）：**

```text
File "/home/ubuntu/github/dengcong-os/app/knowledge/supermew.py", line 42, in __init__
    raise ValueError("Use HTTPS or a loopback SSH tunnel for SuperMew")
ValueError: Use HTTPS or a loopback SSH tunnel for SuperMew
```

**根因：** `SuperMewProvider.from_env()` 在构造 Provider 时拒绝非回环明文 HTTP 地址，尚未发起 HTTP 检索。因此这不是 401、网络超时或知识库无内容问题。源码只接受 HTTPS，或者 `127.0.0.1`、`localhost`、`::1` 上的 HTTP。

**处理：** 核对 `.env` 中 `SUPERMEW_RETRIEVE_URL`，按第 6 节改为同机回环地址或可信 HTTPS 地址。保留原有效接口路径、Token 和知识库 ID，重新执行真实检索测试。最终实际采用的 URL 未记录，本文不虚构线上配置。

| 后续异常 | 排查方式 |
| --- | --- |
| `Invalid SuperMew endpoint` | 核对 URL 格式、主机名，不能包含账号密码、query 或 fragment |
| `SuperMew token and knowledge base ID are required` | 核对 Token 和知识库 ID 非空 |
| `HTTP 401` | 核对 Bearer Token 是否有效 |
| `HTTP 403` | 核对知识库及接口访问授权 |
| `HTTP 404` | 核对实际 API 路径及反向代理路由 |
| `network or timeout error` | 核对监听端口、DNS、TLS 证书与服务可达性 |
| `response does not match the retrieval contract` | 核对返回 JSON 的 docs、text、filename 等字段 |
| `reported degraded retrieval` | 排查 SuperMew 自身检索降级 |

不建议在源码中删除地址安全校验，也不要将 Token 通过公网明文 HTTP 发送。

### 9.3 Model：`not_tested`，以及总体状态 `degraded`

这并不一定是故障。V1.0 的 `app/ops/health.py` 仅尝试构造外部 Provider，不发起模型或知识库真实请求。

- `ready` 取决于数据库、Core、Web、Evaluation、Cognition 等必要检查；managed 模式还需要 Publication Schema。
- Model 和 Knowledge 的 `not_tested` 表示配置构造通过、未实际联网验证。
- 即便真实调用成功，doctor 仍可能保持 `not_tested` 和总体 `degraded`，这是当前健康检查实现的语义。
- `skill_export: false` 是功能开关关闭，不是部署失败。

预期就绪结果（示例，非本次最终实测日志）：

```json
{
  "status": "degraded",
  "ready": true,
  "checks": {
    "database": {"status": "ok", "dialect": "postgresql"},
    "core_schema": {"status": "ok"},
    "publication_schema": {"status": "ok", "revision": 1},
    "evaluation_schema": {"status": "ok", "revision": 1},
    "web_schema": {"status": "ok", "revision": 1},
    "cognition": {"status": "ok"},
    "model": {"status": "not_tested"},
    "knowledge": {"status": "not_tested"}
  },
  "pending_operations": {"evaluation": 0, "web": 0}
}
```

### 9.4 其他常见运维问题（预防性记录，非本次实测故障）

| 问题 | 处理 |
| --- | --- |
| Systemd `203/EXEC` | 检查 uv 绝对路径、执行权限、服务账号 |
| Systemd 启动后退出 | `journalctl -u dengcong-os -n 100 --no-pager`，核对工作目录和 `.env` |
| `Address already in use` | 使用 `ss -lntp` 找到占用服务端 8765 的进程，停止重复的前台实例 |
| SSH 本地端口转发失败 | 检查本地 8765 占用、SSH 登录权限、服务端允许端口转发的配置 |
| 浏览器连接拒绝 | 核对 Systemd 运行状态、服务器端监听、SSH 隧道状态 |
| `invalid_host` / 403 | 使用精确的 `http://127.0.0.1:8765`，核对 Origin、CSRF、权限和授权 |
| 401 | 重新登录，检查 Web Token；服务重启后旧会话失效 |
| 409 / 请求写入结果不明确 | 先查历史及原请求 UUID，不要盲目换新 UUID 重试 |

若确有未完成的 Web 写操作，在停止全部 Web 进程、确认业务历史及原请求编号后，由本人按需执行：

```bash
uv run --locked --env-file .env python -m app.web.cli pending
DENGCONG_ENABLE_WEB=1 uv run --locked --env-file .env python -m app.web.cli reconcile REQUEST_ID
```

`reconcile` 只关闭相应未完成 Web 记录，不重新调用模型，不替代业务历史核对。

## 10. 日常运维速查

在 Ubuntu 上执行：

```bash
# 启停与重启
sudo systemctl start dengcong-os
sudo systemctl stop dengcong-os
sudo systemctl restart dengcong-os
sudo systemctl status dengcong-os --no-pager

# 日志
sudo journalctl -u dengcong-os -n 100 --no-pager
sudo journalctl -u dengcong-os -f

# 系统与认知健康检查
cd /home/ubuntu/github/dengcong-os
uv run --locked --env-file .env python -m app.web.cli doctor
uv run --locked --env-file .env python -m app.cognition.cli doctor
```

### 项目更新

更新前核对发布说明、工作区、数据库兼容性并做好备份；涉及 schema 变更时按对应版本文档单独执行迁移。

```bash
cd /home/ubuntu/github/dengcong-os
git status --short
# 确认没有未处理改动，并选定可信版本后执行：
sudo systemctl stop dengcong-os
git pull --ff-only
uv sync --locked
uv run --locked python -m pytest -q
uv run --locked --env-file .env python -m app.web.cli doctor
# 确认测试通过、ready 为 true 后再启动
sudo systemctl start dengcong-os
sudo systemctl status dengcong-os --no-pager
```

任一步失败则停止后续更新步骤，排查原因。不要盲目回滚数据库；应用代码回退也必须满足 schema 兼容性。

### 备份原则

定期备份 PostgreSQL 与完整私有认知 Git；停止相关写入后在同一时间窗口生成 backup-manifest、数据库备份、认知归档及 SHA-256 校验文件。数据库与 Git 应成对保留，配置及密钥单独安全备份，避免将归档暴露于公网。恢复演练应在隔离数据库与独立 Git 目录进行。

## 11. 最终验收清单

用户已确认部署成功，下列清单用于复现或后续升级复核，不代表每项均有实际执行日志。

- [ ] Python 3.11、uv 与锁文件依赖安装完成。
- [ ] PostgreSQL 连接和四项 schema 检查正常。
- [ ] 私有认知 Git 已完整迁移，cognition doctor 为 `ok`。
- [ ] restore-verify 返回 `verified: true`。
- [ ] SuperMew 实际检索成功，返回结果符合预期。
- [ ] Web doctor 为 `ready: true`。
- [ ] Systemd 服务运行并设为开机启动。
- [ ] Web 只监听回环地址，未公开 8765。
- [ ] SSH 隧道建立，浏览器登录正常。
- [ ] 在本人授权下完成一次不保存的辅助决策，验证大模型。
- [ ] 服务重启后历史记录仍可读取，原会话按预期失效。
- [ ] Mac 旧认知仓库不再与服务器并行执行发布写入。

## 12. 参考源码与项目文档

- [DengCong OS 仓库](https://github.com/SmartDengC/dengcong-os)
- [V1.0 工作台部署手册](https://github.com/SmartDengC/dengcong-os/blob/main/docs/workbench-v1.0.md)
- [V0.6 认知版本管理与发布](https://github.com/SmartDengC/dengcong-os/blob/main/docs/publication-v0.6.md)
- [V0.3 SuperMew 适配器](https://github.com/SmartDengC/dengcong-os/blob/main/docs/supermew-v0.3.md)
- [Web CLI](https://github.com/SmartDengC/dengcong-os/blob/main/app/web/cli.py)
- [健康检查实现](https://github.com/SmartDengC/dengcong-os/blob/main/app/ops/health.py)
- [Web 安全校验](https://github.com/SmartDengC/dengcong-os/blob/main/app/web/security.py)
- [SuperMew Provider](https://github.com/SmartDengC/dengcong-os/blob/main/app/knowledge/supermew.py)

