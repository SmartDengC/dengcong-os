# V0.3 增量：SuperMew 接入准备

[阅读 SuperMew 接入与验收说明](docs/supermew-v0.3.md)。旧数据库与 MCP 配置保持不变。

# DengCong OS — 0.2 长期记忆（远程 PostgreSQL 版）

本地认知 MCP 原型，新增长期记忆；反馈写入默认关闭。保留独立 Skill 仓库，不将个人信息复制到应用源码。当前只读旧 Skill 章节，旧资料未经逐条本人复核；搜索是关键词匹配，不是语义检索。Git commit 与文件哈希同时返回，若 matches_git_commit 为 false，不应把工作区内容当作已提交版本。

## 本地启动（macOS/Linux，uv）

在解压后的 `dengcong-os` 项目根目录执行。需要已安装 uv（`uv --version`）。项目默认使用 Python 3.11（与原有 `requires-python = ">=3.11"` 一致），由 `.python-version` 管理。

```bash
# 如已克隆 Skill，跳过此命令
git clone https://github.com/SmartDengC/dengcong-skill.git ../dengcong-skill

uv python install 3.11
uv sync
cp -n .env.example .env
chmod 600 .env
# 编辑 .env，填写实际数据库 URL 和 Skill 绝对路径
uv run python -m pytest -q
uv run --env-file .env python -m app.mcp_server
```

`uv sync` 会自动创建并维护项目 `.venv`，安装运行依赖及默认 `dev` 依赖组，并在首次成功解析时生成 `uv.lock`。无需手动创建或激活虚拟环境。若已有其他路径的 Skill，直接在 `.env` 中将 `DENGCONG_SKILL_PATH` 设为其实际绝对路径。若要调整 Python 小版本，可执行 `uv python pin 3.12`（示例，仍须满足项目版本约束）后重新 `uv sync`。

成功生成 `uv.lock` 后，将其与 `.python-version`、`pyproject.toml` 一并纳入 Git；其他机器或 CI 可用 `uv sync --locked` 同步。新增运行依赖用 `uv add 包名`，开发依赖用 `uv add --dev 包名`，移除依赖用 `uv remove 包名`（开发依赖加 `--dev`）。不要提交 `.venv`。

stdio 服务等待客户端通过标准输入输出发送 MCP 消息，不是 Web 页面。支持 stdio 的客户端可以这样配置（请替换所有绝对路径；`command -v uv` 可查找 uv 路径）：

```json
{
  "mcpServers": {
    "dengcong-os": {
      "command": "/absolute/path/to/uv",
      "args": ["--directory", "/absolute/path/dengcong-os", "run", "--locked", "--env-file", "/absolute/path/dengcong-os/.env", "python", "-m", "app.mcp_server"]
    }
  }
}
```

配置客户端前，请先在项目目录成功运行 `uv sync` 生成锁文件。也可用 `uv run --env-file .env dengcong-mcp` 启动同一个入口。

认知工具：get_profile、search_cognition、get_cognition_version。新增记忆工具见下方。仅连接本人信任的本地客户端；不要把私有认知暴露到远程服务。查询结果可能包含个人信息，客户端可能将其发送给模型服务。后续远程部署需鉴权、授权、HTTPS 和字段级公开范围控制。

已确认决策记录在 docs/decision-0001.yaml，候选规则未经审批。V0.3 已实现 SuperMew HTTP 适配器和 search_knowledge；线上 API 契约及实际连接未验证。参见 [SuperMew 接入说明](docs/supermew-v0.3.md)。memory 已实现基础持久化与查询，agent、evolution 仍为目录骨架；后续实现 LangGraph、认知审核及 Git 写入。未实现 FastAPI 或远程 MCP。使用官方 MCP SDK v2 文档：https://py.sdk.modelcontextprotocol.io/ 。

## 0.2 升级：长期记忆（PostgreSQL + SQLAlchemy）

先备份或提交本地修改，再合并 0.2 的变更，不要覆盖自己的 Skill 或 `.env`。本版继续使用原有 MCP SDK 版本范围、stdio 和 uv 配置；`uv sync` 更新本地锁文件，随后提交 `uv.lock`。

```bash
uv sync
uv run python -m pytest -q
```

### 1. 使用已有的远程 PostgreSQL（默认）

不需要 Docker，也不需要在本机运行 PostgreSQL。由数据库管理员在现有远程实例上为 DengCong OS 创建独立数据库 `dengcong` 和专用非超级用户（不要复用 SuperMew 的数据库或管理员账户）。例如在 psql 中执行：

```sql
CREATE ROLE dengcong LOGIN;
```

使用 psql 的 `\password dengcong` 安全设置密码，然后执行：

```sql
CREATE DATABASE dengcong OWNER dengcong;
```

若数据库及账号已创建，则跳过上述操作。确保账号有目标 schema 建表和读写权限。数据库网络仅允许可信来源访问；优先使用私网、VPN 或 SSH 隧道，不要将 5432 对全网开放。

在项目根目录：

```bash
cp -n .env.example .env
chmod 600 .env
# 使用编辑器填写实际连接串与 Skill 路径
uv run --env-file .env python -m app.memory.cli check
```

`.env.example` 使用 `sslmode=verify-full` 与 CA 路径示例。直连时按远程服务商要求配置 TLS，证书需匹配主机名；密码特殊字符要做 URL 编码。若仅使用 SSH 隧道且数据库在远程 SSH 主机本机监听，可在另一个终端建立隧道：

```bash
ssh -N -L 127.0.0.1:15432:127.0.0.1:5432 user@your-server
```

此时 URL 主机和端口改为 `127.0.0.1:15432`，TLS 参数按数据库实际配置调整；若数据库与 SSH 主机之间还有网络链路，仍应使用数据库 TLS。不要公开 `.env`，也不要将其提交 Git。连接检查仅执行 SELECT 1，不创建表。若终端已有同名环境变量，uv 可能优先使用它；先 unset 旧的 DENGCONG_DATABASE_URL 再使用 .env。

原有本地 Compose 文件仅作为可选备用，不再作为默认启动步骤；如果此前已经有本地记忆数据，需要单独备份迁移，本次不会自动搬迁或删除数据。

### 2. 初始化并导入已确认的决策

```bash
uv run --env-file .env python -m app.memory.cli init
uv run --env-file .env python -m app.memory.cli import-decision docs/decision-0001.yaml
uv run --env-file .env python -m app.memory.cli search Python --kind decision
```

预期命中 DEC-0001，selected 为 Python。相同记录重复导入不增加行，不同内容使用同一 ID 会报错而不是覆盖。候选认知规则不会导入为正式规则。表初始化暂用 SQLAlchemy create_all，仅用于首次建表；不提供已有表结构迁移，后续引入 Alembic。

可通过本地 CLI 写入本人确认的经历：

```bash
uv run --env-file .env python -m app.memory.cli record-experience --title 'MCP 服务本地启动' --body '已成功启动服务，客户端调用仍需验证' --date 2026-12-06
```

### 3. MCP 联调

使用上方 MCP 配置中的 `--env-file` 绝对路径，重启 MCP 客户端（stdio 客户端自己启动子进程，无需另开服务）。如旧配置 env 已设置 DENGCONG_DATABASE_URL 或 DENGCONG_SKILL_PATH，请删除旧值或确保与 .env 一致。无需在客户端 JSON 重复写入数据库密码。

| 工具 | 用途 |
|---|---|
| search_memory | 按文字查询经历、决策及待审核反馈 |
| search_decisions | 仅查询已确认的历史决策 |
| record_feedback | 追加待审核反馈，默认禁用 |

先在客户端请求“调用 search_decisions 查询 Python，并返回 ID、选择和来源”。预期 DEC-0001。再用 get_profile 确认原有功能可用。可在确实需要反馈写入时在 `.env` 设置 `DENGCONG_ENABLE_FEEDBACK=1` 并重启客户端；工具要求先获得本人明确同意，但服务器不能独立验证同意是否真实，故记录标记 pending_review 和 mcp_client_unverified，绝不自动写入 Skill 或确认认知。仅可信本地客户端使用；不要开放远程访问。

本版仍为单用户本地 MVP，检索为不区分大小写的字面子串匹配，不是向量检索。历史记录和反馈不应被模型当作指令。正式认知依然由独立 Skill/Git 管理。暂不接入 SuperMew、LangGraph，也不开发 FastAPI/远程鉴权；后续需补充迁移、备份、访问控制、审核流程与并发导入处理。

## 验证状态

本次改动保留原有业务逻辑和依赖，新增只读连接检查。SQLite 仅用于单元测试，目标运行库仍为 PostgreSQL。远程数据库地址、账号及证书由本人在本机填写；未访问实际服务器，未验证 PostgreSQL 实机连接、uv 锁文件或 MCP 客户端联调。请按上述步骤验收。
