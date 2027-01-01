# DengCong OS

DengCong OS 是运行在本地的个人认知与决策 MCP 服务。客户端可以读取独立 Skill 仓库中的认知资料、查询 PostgreSQL 中的长期记忆，并按需检索本地或 GitHub 文档并连接模型服务来辅助或模拟决策。个人认知资料由独立的 Skill 仓库和 Git 管理。

决策可以按用户要求保存，保存后可关联反馈并生成认知更新候选。本人可通过本地 CLI 或已启用治理的受管 Web 工作台审核候选，批准后进入待发布状态。发布只生成一个待生效版本。本人可选做评估，再单独授权生效或撤销。已有受管实例需先停写、备份完整 Git 仓库与数据库并执行发布账本第 2 版迁移。V0.6 支持私有 Git 版本、完整发布差异、人工发布与恢复、历史回滚和脱敏导出。默认继续读取 legacy Skill。迁移、受管配置、CLI 和 MCP 验收见 [V0.6 发布与运维](docs/v0.6-认知版本管理与发布.md)。

## V1.0 本地工作台

首次使用先备份并执行显式迁移，再由本人开启本地 Web。运行命令、恢复演练与真人验收见 [工作台部署手册](docs/工作台-v1.0-部署手册.md)，接口和鉴权见 [HTTP API](docs/工作台-HTTP接口.md)。原有 STDIO MCP 继续独立运行。

工作台使用原生 ES 模块，部署时一并更新 `app/web/static` 和服务端静态资源清单，无需前端构建。可选浏览器回归测试使用 Node.js 22、`playwright-core` 和本地 Chrome，运行 `node tests/workbench_browser.cjs`。可通过 `CHROME_BIN` 指定浏览器路径，脚本也接受解压后的 wheel 静态目录作为参数。所有接口均使用模拟数据。

### 本地启动 Web 工作台（8766 端口）

在 `.env` 中配置 `DENGCONG_WEB_ACCESS_TOKEN` 后，从项目根目录运行：

```bash
DENGCONG_ENABLE_WEB=1 DENGCONG_WEB_HOST=127.0.0.1 DENGCONG_WEB_PORT=8766 \
  uv run --locked --env-file .env python -m app.web.cli serve
```

服务仅监听本机回环地址。打开 [http://127.0.0.1:8766/](http://127.0.0.1:8766/)，使用配置的口令登录。按 `Ctrl+C` 停止服务。

## 本地启动

在 macOS 或 Linux 上安装 uv，然后在项目根目录执行。项目通过 `.python-version` 默认使用 Python 3.11。

```bash
# 已有本地 Skill 时跳过克隆
git clone https://github.com/SmartDengC/dengcong-skill.git ../dengcong-skill

uv python install 3.11
uv sync --locked
cp -n .env.example .env
chmod 600 .env
```

在本地编辑 `.env`。将 `DENGCONG_SKILL_PATH` 设为实际的 `SKILL.md` 绝对路径。使用记忆或候选工具时，还需设置 `DENGCONG_DATABASE_URL` 并初始化对应的表。文档知识源和模型服务的配置见下方的功能文档。请将凭据保存在本地 `.env` 中。

### 初始化长期记忆

可以使用已有的远程 PostgreSQL。为 DengCong OS 准备独立数据库和专用非超级用户，并授予目标 schema 所需的建表和读写权限。`.env.example` 提供了 `sslmode=verify-full` 和 CA 证书路径示例，直连时按数据库服务商要求配置 TLS，并对连接串中的密码特殊字符做 URL 编码。

```bash
uv run --env-file .env python -m app.memory.cli check
uv run --env-file .env python -m app.memory.cli init

# 可选：导入示例决策并验证搜索
uv run --env-file .env python -m app.memory.cli import-decision docs/示例决策-0001.yaml
uv run --env-file .env python -m app.memory.cli search Python --kind decision
```

`check` 只检查连接，`init` 用于创建基础记忆表。导入后搜索 `Python` 应命中 `DEC-0001`。同一记录可以重复导入，同 ID 的不同内容会报错。使用决策保存或候选功能前，按 [V0.5 认知进化说明](docs/v0.5-认知进化引擎.md) 备份数据库并初始化相关表。

### 接入 MCP 客户端

服务使用 STDIO，通常由可信的本地 MCP 客户端启动。将示例中的 uv、项目和 `.env` 路径替换为实际绝对路径，可用 `command -v uv` 查找 uv。

```json
{
  "mcpServers": {
    "dengcong-os": {
      "command": "/absolute/path/to/uv",
      "args": [
        "--directory", "/absolute/path/dengcong-os",
        "run", "--locked",
        "--env-file", "/absolute/path/dengcong-os/.env",
        "dengcong-mcp"
      ]
    }
  }
}
```

修改配置后重启客户端，可先调用 `get_cognition_version` 检查 Skill 是否可读。若需在终端手动启动，可执行 `uv run --locked --env-file .env dengcong-mcp`，进程会等待客户端通过标准输入发送 MCP 消息。

外部 Agent 可通过独立只读服务按任务读取已验证的 managed 认知和获授权的上下文。工具契约、远程认证、部署和客户端配置见 [Cognition Gateway](docs/认知网关-设计与接口.md)。

## MCP 工具

以下 18 个工具由本仓库的 [MCP 服务](app/mcp_server.py) 注册。

| 工具 | 用途与使用条件 |
| --- | --- |
| `get_profile` | 读取本地 Skill 的身份卡和来源信息。身份卡为旧资料，尚未逐条复核。 |
| `search_cognition` | 按空格分隔的关键词匹配本地 Skill 章节，返回命中内容和来源哈希。 |
| `get_cognition_version` | 返回 Skill 的内容哈希、Git 提交及工作区内容是否与该提交匹配。 |
| `search_memory` | 按文字查询长期记忆，包括经历、已确认的历史决策和待审核反馈。 |
| `search_decisions` | 按文字查询已确认的历史决策，供回顾当时的选择。 |
| `record_feedback` | 用户明确同意后写入待审核反馈，可关联已保存的决策运行。需启用 `DENGCONG_ENABLE_FEEDBACK=1`，传入进化相关的可选参数时还需启用 `DENGCONG_ENABLE_EVOLUTION=1`。 |
| `search_knowledge` | 从已启用的知识源检索相关文档片段，作为参考证据。 |
| `assist_decision` | 汇总相关证据，分析备选方案、风险与不确定性，给出辅助决策建议。 |
| `simulate_decision` | 根据可用证据模拟用户可能作出的选择，并说明理由与不确定性。 |
| `propose_cognition_update` | 分析指定反馈。证据支持变更时，生成或复用一条待审核候选。需启用进化写入和模型调用。 |
| `list_cognition_proposals` | 查看已保存的候选，可按审核状态筛选。 |
| `get_cognition_proposal` | 按 ID 查看候选正文、证据、基准 Skill 版本及本地审核记录。 |
| `list_cognition_versions` | 只读查询受管版本历史。 |
| `get_cognition_version_detail` | 只读查询指定受管版本及规则来源。 |
| `preview_cognition_publication` | 只读查看待发布候选的有界差异和计划摘要。 |
| `list_evaluation_runs` | 只读查询有界评估运行摘要。 |
| `get_evaluation_report` | 只读查看得分、覆盖率与偏差汇总。 |
| `compare_evaluation_runs` | 只读查看两次运行的配对指标。 |

- **模型调用**需要配置可信的模型端点，并设置 `DENGCONG_ENABLE_MODEL_CONTEXT=1`。授权后，所选的个人资料和证据可能发送给模型服务。决策工具可用 `include_knowledge=false` 跳过知识库检索。
- **决策保存**默认关闭。仅在用户明确要求保存时传入 `save_run=true`，同时启用 `DENGCONG_ENABLE_EVOLUTION=1` 并完成数据库初始化。保存成功后返回 `run_id`，可用于关联后续反馈。
- **候选审核**通过本地 CLI 完成。MCP 的候选列表和详情是只读查询，需要已初始化的候选表。批准后的候选状态为 `approved_pending_publication`，仍待发布。

## 功能文档

- [性能与质量回放](docs/性能与质量回放.md)介绍离线基准、证据质量对照与可选的耗时和 Token 统计。

- [文档知识库](docs/文档知识库.md)介绍服务器目录、GitHub 同步与本地检索。
- [V0.3 SuperMew 知识库](docs/v0.3-SuperMew知识库适配.md)介绍检索接口、认证配置和联调。
- [V0.4 双模式决策](docs/v0.4-双模式决策引擎.md)介绍模型配置、证据来源和调用示例。
- [V0.5 认知进化](docs/v0.5-认知进化引擎.md)介绍数据库初始化、反馈关联和候选审批。
- [V0.6 发布与运维](docs/v0.6-认知版本管理与发布.md)介绍受管版本、显式迁移、发布恢复、回滚和脱敏导出。
- [V0.7 认知评估](docs/v0.7-认知评估与校准.md)介绍题面与标签隔离、显式迁移、历史版本 A/B、评分及反馈桥接。

## 测试

```bash
uv run --locked python -m pytest -q
```

自动化测试使用临时 SQLite、测试 Skill、临时 Git 仓库和模拟服务。若本地支持 PostgreSQL 初始化和 Unix socket，会额外在一次性实例验证迁移与发布锁。远程数据库、SuperMew 与模型联调步骤见对应的功能文档。
