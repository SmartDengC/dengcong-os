# 本地知识库改造计划

> 实施时按任务顺序推进，每项完成后跑对应验证。本文记录待确认的方案。

**目标**　工作台可配置服务端目录或 GitHub 仓库，点击同步后用文档做站内知识检索、决策和 MCP 证据检索。

**架构**　文档由目录或 GitHub 提供。DengCong OS 生成可重建的本地文本快照，所有检索入口读同一份快照。首版用有界的词法匹配，沿用现有 Python、HTTPX、Starlette 和 Vue/PyMold。

## 可行性与范围

- Wanda 的 `knowledge_search` 在 `KNOWLEDGE_ROOT` 内用 `rg` 筛选文件并为命中片段排序，另有有界读取回退及中文零命中放宽。它的 SQLite FTS5 用于会话历史。DengCong OS 可以采用相同的文件优先思路，首版直接扫描受限文本快照，实测后再决定是否引入 `rg` 或全文索引。[Wanda 检索源码](https://github.com/robbin/wanda/blob/8416e6423d1f6887872bfadfbcaa48c7e3f02681/src/bridge/knowledge/search.ts) · [Wanda README](https://github.com/robbin/wanda/blob/8416e6423d1f6887872bfadfbcaa48c7e3f02681/README.zh-CN.md)
- 首版支持一个启用源，接受 UTF-8 Markdown（`.md`、`.markdown`）和纯文本（`.txt`）。如果现用知识库主要是 PDF、Word 或扫描件，切换前需要盘点原文件并确认转换质量。现有文档展示了 PDF 页码字段，但无法据此确定实际文档构成。
- 本地目录指运行 DengCong OS 的主机目录。个人电脑中的目录可以先用现有方式挂载或同步到服务器的知识目录。GitHub 支持仓库地址、分支和文档子目录。分支留空时用仓库默认分支，子目录留空时取仓库根目录。
- 同步由用户点击触发，搜索请求使用最近一次成功发布的快照。配置和快照保存在部署配置指定的持久目录，由 Web 与需要知识检索的 MCP 进程读取。无需 PostgreSQL schema 迁移。

## 任务 1 · 文档读取、快照和检索

文件范围为 `app/knowledge/provider.py`、新增 `app/knowledge/documents.py`、`app/knowledge/snapshot.py` 和 `app/knowledge/local.py`。

- [ ] 约定 `KnowledgeChunk` 原字段，保留 `text`、`source_id`、`chunk_id`、`filename`、`document_version_id`、`page_number`、`score`。可选增加 `heading`、`line_start`、`line_end`、`source_url`。文件来源展示相对路径，Markdown 展示标题和行号。GitHub 链接固定到本次提交 SHA。Markdown 页码留空，词法排序留在服务端。
- [ ] `documents.py` 从部署允许的根目录收集普通文件，跳过隐藏目录、符号链接、重复项和不支持格式，禁止路径越界和读取敏感配置。按标题和自然段拆出有限长度的片段，保留行号及文件内容哈希。块 ID 用源身份、文件路径、版本和片段位置确定性生成。
- [ ] `snapshot.py` 保存候选配置、已启用源、同步状态和不可变文本快照。写出并验证新快照后，原子替换状态和快照指针。一次请求使用同一代快照。不同进程共享同步锁，同一配置的并发请求返回正在同步；连接断开时仍以服务器端同步状态为准。失败保持上一代可用快照，界面注明当前使用的来源和版本。成功同步后的文件新增、修改和删除按新快照生效。
- [ ] `LocalKnowledgeProvider.search(query, top_k=5, knowledge_base_id=None)` 与旧 provider 签名一致。先匹配完整短语及全部明确关键词，标题和文件名命中优先。自然语言零命中时按词和连续中文片段的覆盖度放宽，并标记检索方式。固定同分排序，限制每篇结果和总结果量。查询用字面匹配，快照读取和检索在有界工作线程中执行。
- [ ] 在测试库用 Markdown/纯文本夹具验证中文、英文、长问题、显式关键词、空结果、同分排序及来源定位。设置首轮试用边界为单文件 1 MiB、可索引文本 32 MiB、文档 2,000 篇。用代表性语料测搜索耗时和召回，再决定是否扩大范围。

## 任务 2 · GitHub 同步与配置接口

文件范围为新增 `app/knowledge/github.py`、`app/knowledge/config.py`，修改 `app/web/server.py`、`.env.example`。

- [ ] 仅接受形如 `https://github.com/owner/repo` 的仓库地址，分支和子目录用独立字段。点击同步时通过 GitHub API 解析该分支的提交 SHA，按 SHA 获取归档，流式读取子目录内符合条件的文本条目，直接在归档中读取内容。拒绝越界路径、链接和异常条目，为输入请求、归档体积、展开条目数量和总处理时间设上限。相同源配置及 SHA 已同步时直接返回当前版本。[GitHub 归档接口](https://docs.github.com/en/rest/repos/contents#download-a-repository-archive-zip)
- [ ] 公开仓库无需凭据。私有仓库可由部署方设置绑定到指定仓库的只读凭据，工作台仅显示凭据是否可用。固定 GitHub API 和归档下载主机，重定向只到受信任的归档主机，移除认证头。同步失败返回可操作状态，避免将凭据、绝对路径或带签名下载地址写到响应和日志。
- [ ] 增加 `GET /api/v1/knowledge/source` 查看已保存配置、启用快照和最近同步状态，`POST /api/v1/knowledge/source` 保存候选配置，`POST /api/v1/knowledge/source/sync` 同步候选版本。沿用 Session、CSRF 和现有受保护接口约定。首轮同步设有界等待，超时后保留已启用快照。同步更新必须校验候选配置版本，防止过期任务覆盖后来保存的配置。
- [ ] 用模拟 GitHub HTTP 验证默认分支、指定分支、固定 SHA、同 SHA 无重复处理、新提交可见、私有仓库凭据隔离、限流、网络中断、超大或无可检索文件的归档，以及并发同步。有效目录清空时可以显式发布空快照，错误路径和全是未支持格式的输入要报告原因。

## 任务 3 · 切换全部检索入口

文件范围为 `app/application.py`、`app/agent/graph.py`、`app/agent/service.py`、`app/context/service.py`、`app/context/retrieval.py`、`app/mcp_server.py`、`app/ops/health.py`、`app/web/server.py` 和旧 provider。

- [ ] 用共享 provider 解析替换生产工厂中的 SuperMew 硬编码，保留测试注入点。现有 `POST /api/v1/knowledge/search` 继续接收 `query` / `top_k`，返回 `provider` / `matches`，`provider` 随启用源变化。通用不可用异常回到 `provider.py`，服务报告未配置、空结果、已就绪和暂不可用，旧错误码继续可用。
- [ ] Web、命令行 MCP `search_knowledge`、双模式决策和认知网关读取同一启用源。决策使用显式关键词作为本地检索提示，同时保留问题原文供模型判断。继续遵守认知网关的知识权限和全文权限。持久化的历史证据仍可显示，新增证据带可追溯的来源和版本。
- [ ] 迁移期间让旧配置继续服务，等用户成功同步启用文件源后，该部署进入文件检索。建议短期显式回退至 SuperMew，文件源故障时显示状态。最终验收要求移除测试部署的 `SUPERMEW_*` 后仍可运行。搜索中文和英文、无结果、停用知识、损坏快照和没有 SuperMew 的路径都要覆盖。
- [ ] 知识正文始终以证据传入模型。同步和检索不触发知识正文里的操作指令，不启动候选审批、发布或生效。运行原有 Web、双模式和 MCP 回归，保存历史决策后再换一次快照，检查旧证据可追溯。

## 任务 4 · 工作台、迁移与验收

文件范围为 `frontend/src/views/KnowledgeView.vue`、`frontend/src/utils/api.js`、`app/web/static/index.html`、`app/web/static/workspace.js`、PyMold 构建产物、`README.md` 和工作台部署文档。

- [ ] 在「知识检索」加「知识源设置」。本地源填写服务器目录并有「刷新文档」按钮，GitHub 源填写仓库、分支和子目录并有「同步最新文档」按钮。显示当前启用源、文档数、最新成功时间（北京时间）、GitHub SHA、同步中或错误原因。原有结果区显示命中原文、相对路径、行号及可用的来源链接。
- [ ] 更新双模式决策勾选项、系统依赖状态和旧版检索文案，保留现有显式发起搜索及取消请求逻辑。构建前端，分别检查新版、旧版回退及窄屏，验证浏览、保存配置、同步和搜索的鉴权行为。
- [ ] 从旧知识库盘点**原始文件和版本**，挑选 20 条实际查询和预期文件作为对照，含自然语言问题、专有词、文件名、长文段落和已知无结果。用 Top 5 命中率、来源准确性和延迟判断能否覆盖实际需求。将原始文件复制到指定目录或文档仓库后手动同步验证。
- [ ] 在测试部署切断 SuperMew，验证工作台搜索、双模式证据、MCP 搜索和认知网关。模拟 GitHub 断网、同步失败、服务重启，确认上一版仍可查。通过后再安排线上切换，保留一次明确回退窗口，随后清理旧配置和退出该项目对 SuperMew 的依赖。
