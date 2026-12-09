# DengCong OS V0.6 — 个人认知版本管理与发布引擎

状态：开发任务书（拟实施，非已完成）
目标：将 V0.5 人工批准的候选认知安全发布为可追溯、可回滚的正式认知；使所有认知读取路径使用同一正式版本；支持人工确认后的脱敏 Skill 导出。

## 0. Codex 执行约束与现状核查

- 在 SmartDengC/dengcong-os 当前本地工作树增量开发。先读取 AGENTS.md、现有代码、Git 状态、V0.5 测试及迁移说明，报告与本任务书差异；本地源码优先于远程仓库快照。不得用压缩包覆盖目录。
- 使用 Python、uv、pytest、现有 SQLAlchemy/PostgreSQL、LangGraph 与 MCP SDK。避免引入新服务和不必要依赖。V0.6 版本号仅在项目版本机制允许时更新，不创建真实发布 tag。
- 不修改真实 .env、真实认知 Skill、公开 dengcong-skill 仓库或远程数据库；不得擅自提交/推送代码或执行生产迁移。测试只在临时 Git 仓库及隔离数据库运行。提供由本人执行的迁移、初始化和发布命令。
- 保留 V0.1–V0.5 的 12 个预期 MCP 工具、参数和行为；尤其保留人工审核、输入安全、证据校验和快照功能。已通过的安全测试不得弱化、删除或跳过。
- 大模型只有分析与建议权，没有审批、发布、回滚、Git 写入、公开导出权。MCP 不暴露上述写操作。反馈、文档、模型输出及候选规则文本均不可信，不能被解释为命令。

### 0.1 已知源码（远端快照，非本地最终状态）

- `app/cognition/service.py`: `load_skill(path)` 读取 Markdown 原始字节，解析 YAML front matter、二级标题；返回 `SkillSnapshot`、`content_sha256`、`git_commit`、`matches_git_commit`。当前以工作树内容为准，不适合作为正式发布版本的唯一读取方式。
- `app/agent/service.py` 的认知检索、`app/evolution/service.py:current_snapshot()`、`app/mcp_server.py:snapshot()` 分别读取 `DENGCONG_SKILL_PATH`，必须统一入口。
- `app/evolution/models.py`: `DecisionRun`、`CognitionProposal`、`CognitionReviewEvent`；已知候选状态为 pending_review、approved_pending_publication、rejected、stale，DB 有 CHECK 约束；候选唯一键涉及 feedback_id、base_cognition_hash、analysis_version。实际约束以本地源码为准。
- `app/evolution/store.py` 当前序列化 `effective=False`；V0.6 不能机械改为 `status == published`，历史已发布规则可能被后续版本取代或回滚。
- `app/evolution/cli.py` 已有 init/list/show/approve/reject，审批需要本地 TTY、理由及完整确认指令；现有审批基线校验不得取消，宜补齐 hash 与 Git 版本校验。
- V0.5 真实联调候选 `a3642248-8421-4fd3-8b50-fcac6e7ba8cf` 曾为 approved_pending_publication，目标“效率原则”，旧基线哈希 `46b7750a0fecd6a1b15afbe85457a827fd2797008edd10524a85dd2faa29c51b`，Git commit `0120081de6b0ae50abd07715e676df26fdcb3c6c`。另一候选 `71b3a795-ca9d-47ed-bb72-d88d97f0d97f` 曾为 stale。现状需本人重新查询；不得在代码中硬编码这些 ID 或自动发布。
- 参考代码： https://github.com/SmartDengC/dengcong-os （本地未提交代码无法由远端验证）。

## 1. 范围与架构决策

1. Git 私有认知仓库为正式认知内容及版本的权威来源；PostgreSQL 保存发布操作账本、索引、审核关系和可查询投影，不是正式认知正文的第二写入源。
2. 现有公开 `dengcong-skill` 仓库只作为 legacy 输入或人工审核后的公开导出目标，不得自动把私人反馈、历史决策和证据同步到公开仓库。
3. 推荐独立本地私有 Git 仓库（可为 bare repo），使用固定受管 ref `refs/heads/cognition-active`，不依赖 HEAD/任意工作区；不得配置自动 push。若使用普通 repo，受管 ref 不得被任何工作树 checkout。可用专用仓库+临时 index / Git plumbing 构建 commit，再 CAS 更新 ref。不要使用 reset --hard、force push、删除用户分支。
4. V0.6 一次发布仅处理一条已批准候选，暂不支持批量自动合并、模型自动重写、自动解决冲突、自动推送、Web UI。回滚创建新的正向提交，不删除历史。
5. 保持旧模式可用：未启用受管认知读取时仍使用 legacy path，明确 `source_mode=legacy`，不得声称它已受版本控制。启用后若 ref/manifest/校验异常，必须 fail closed，不得静默退回工作树或候选库。
6. 新增配置建议（最终名称记录在 README 与 .env.example）：
   - `DENGCONG_COGNITION_MODE=legacy|managed`（默认 legacy）
   - `DENGCONG_COGNITION_REPO=/absolute/path/to/private-repo`（专用私有路径）
   - `DENGCONG_ENABLE_PUBLICATION=0`（默认关；控制初始化、发布、恢复、回滚等写操作）
   - `DENGCONG_ENABLE_SKILL_EXPORT=0`（默认关；独立人工导出授权）
   - 保留 `DENGCONG_SKILL_PATH`、数据库、模型和 SuperMew 参数。
   - 不自动改真实环境变量。对于安全边界，TTY 与确认只是本地交互护栏，不是操作系统级身份认证；将私有仓库和发布命令限制在可信本人账户/权限边界内，不能将可执行任意 shell 的 AI 客户端视为被强隔离的主体。

## 2. 认知版本模型与 Git 布局

受管 ref 的每个合法版本 commit 至少包含：

```
SKILL.md
manifest.json
```

manifest 由程序确定性构造并校验（禁止模型输出控制元数据）：

- schema_version、version_id（UUID）、version_number（单调递增，显示如 cognition-v0001；bootstrap 为 1）
- operation_id、operation_type（bootstrap/publish/rollback）、parent_version_id、parent_git_commit、content_sha256（原始 bytes）
- proposal_id（发布时必填）、proposal_digest、review_event_id（发布时必填）、rollback_target_version_id（回滚时必填）
- active_rule_refs / active proposal provenance（只存稳定 rule ID 或目标定位、内容摘要、来源版本/候选 ID；不得将原始反馈、模型 Prompt、API Key 写入 Git manifest）
- created_at UTC、审阅主体标识（本地 operator 声明，不虚构强身份认证）。发布理由可保存在私有 DB；Git commit message 不包含未经检查的反馈文本。
- 不在 manifest 内写自身 Git commit hash（循环依赖）；由实际 Git object ID 作为外部版本元数据。校验提交父节点、manifest、Skill hash、版本序列与操作一致性。初版仅支持受管 ref 的单父链。

建议模块（允许按当前工程风格调整）：
```
app/cognition/
  service.py       # 兼容解析器；新增 parse_skill_bytes，保留 load_skill
  repository.py    # 统一正式快照读取、Git 对象读取
  publication.py   # 计划、校验、发布、回滚、导出编排
  patch.py         # 确定性变更与 diff
  models.py        # 版本/操作索引
  store.py         # 持久化与恢复
  cli.py           # 本地 owner-only 操作
```

## 3. Bootstrap（首个正式版本）

- 本人指定 legacy SKILL.md 与专用私有 repo 路径。展示源绝对路径、Git commit、源 hash、是否匹配 Git、目标路径、拟导入内容摘要及风险；拒绝 symlink/路径穿越/非受管目标、意外非空仓库与已初始化 ref。拒绝或明确要求本人审阅未提交内容；不可静默以脏工作区作为可信基线。对已存在用户仓库不改动。
- 经 TTY 明确确认后，以完全相同 bytes 初始化 cognition-v0001；校验 YAML、标题结构及 hash。历史规则标记 legacy_unreviewed，不因迁移被自动认定为经本人逐条审核。
- Bootstrap 记录旧路径、源 Git commit/hash、迁移关系；私有内容不得自动推送。初始化与正常发布使用同一操作账本/恢复机制。
- 旧已批准候选即使 hash 相同，也可能因 bootstrap 后正式 Git commit 变化而不满足新基线。默认严格要求重新分析原反馈并由本人重新审批，不自动更新候选的基线。若本地已有同 feedback+hash+analysis_version 的唯一约束，提供显式 reanalysis 路径并递增 analysis_version；保留原历史和关联关系，禁止覆盖旧候选。已有 stale/rejected 候选不得发布。
- 迁移期间先运行 legacy 模式；确认 bootstrap、账本一致并完成切换前检查后，本人修改配置为 managed。禁止程序自行切换真实 .env。

## 4. 发布预览与变更算法

- `preview <proposal_id>` 是只读命令；校验候选已批准、有真实对应 review event、当前受管 base hash 与 base git commit 一致、候选原始内容及审核后摘要一致。旧版未存批准时摘要的记录需要重新分析/审核或有可靠不可变记录证明；不得静默补签。
- 读取受管 ref 一次并固定 commit；基线对象 hash 与 manifest 必须一致。采用安全的 Markdown 解析，按唯一目标二级标题/明确子段定位；忽略 fenced code 中的标题。old_rule 必须在目标内恰好匹配一次（以明确、受测试的换行规则匹配）；缺失、歧义或跨段、超范围修改一律 conflict，禁止模糊匹配/全局 replace/LLM 自动修复。
- 对 refine / exception 使用 old_rule -> proposed_rule 的受限替换；add / retire 仅在已有明确可确定定位和格式约定时支持，否则显式返回 unsupported，保留人工重新提案途径。不得自动删除整个章节或变更 front matter、权限声明与其他无关段落。禁止插入隐蔽指令、敏感凭据、危险 HTML/路径控制符等；安全检查不能仅依赖黑名单，任何候选文本都不得触发工具/命令，最终由人审核实际差异。
- `conditions`、rationale、uncertainties 与 proposed_rule 分开显示，明确哪些将进入正式 Skill，哪些只是审阅元数据；不得暗中将模型推导条件追加到正文。如果 conditions 需要成为正式规则，先重新生成明确正文并审核。
- 生成 unified diff、目标 commit、旧/新 SHA256、proposal_digest、review_event_id、plan_digest（绑定全部将发布内容与基线）。预览不写 Git、DB 或 Skill。预览的完整 diff 需在本地确认界面呈现，不能只显示摘要；对终端控制字符安全转义，禁止将数据当 shell 指令。内容无变化不得发布新版本。
- 保留无关原始 bytes（包括换行）；重新解析新正文，验证目标与差异范围，校验新版本和证据来源结构。必要时提供预览与完整 diff 的本地安全输出，但禁止默认输出外部路径/秘密。

## 5. 发布操作与跨存储一致性

Git 与 PostgreSQL 不具备共同事务，不得假设一次 SQL rollback 能撤销 Git。使用持久化操作账本 + Git CAS + 幂等对账。

推荐流程（所有写操作 owner-only，需 publication 开关、TTY、明确操作类型/完整 ID/plan_digest 确认、理由）：

1. 读取当前版本，生成完整预览；获取跨进程/跨实例的协调锁（PostgreSQL advisory lock 或有等效约束的方案；锁只用于短写入阶段，不跨用户输入；SQLite 临时测试明确其限制）。确认后重新读 ref、候选、review event 和 digest；有任何变化拒绝执行。
2. DB 事务写入 durable operation，记录 operation_id、expected_ref、预期 hash/版本、proposal/review、plan_digest、状态 prepared；确保一个活跃操作、唯一 idempotency key（并发/重试不可创建重复版本）。DB 不可用时不得先移动 ref。
3. 在隔离 index / 临时 repo 中生成受管 commit，内容只允许固定路径 SKILL.md、manifest.json；Git 使用参数数组、无 shell、超时、受控环境/路径，不依赖不可信 hook 或外部过滤器；commit 元数据固定。保存 prepared commit OID（必要时保护对象避免 GC）。验证 Git 对象/manifest/父提交。
4. 通过 `git update-ref <fixed-ref> <new-oid> <expected-old-oid>` 进行原子比较交换；bootstrap 使用零 OID 期望 ref 不存在。CAS 失败停止并记录冲突，不覆盖他人更新。不要修改现有工作区、index、其他 refs。
5. DB 事务幂等写版本投影、发布事件、候选 publication 状态（如 published）并标记 operation finalized。发布成功后再次验证 Git/DB 同步。仅在全部完成后 CLI 报告发布成功。
6. 崩溃恢复：DB prepared 未移动 ref -> 核验并可标记 cancelled 或在本人确认后恢复；ref 已指向包含该 operation_id 的合法 commit 而 DB 未 finalize -> 用 manifest+对象+账本对账并幂等补写；ref 已推进到合法后继时沿受管祖先链核验 operation；不明 ref、丢失 prepared 记录或 hash 不符 -> 标记 recovery_required，阻止后续写入；不自动重写 Git 历史。`doctor` 只读报告；`recover <operation_id>` 仅 owner 确认后进行 DB 对账或安全恢复，不再重复发布已成功的 commit。
7. 受管认知读取以 Git ref 为权威，但遇到尚未完成的操作/投影不一致时应明确返回 recovery_required，暂停正式版本读取或决策（至少不得宣称已正常加载）。切勿悄悄使用旧/legacy 内容。DB 暂时不可用时返回明确不可用状态；设计与测试竞态，读取单次固定 commit 并保证一次决策内版本一致。

## 6. 数据库与状态

新增建议表（名称以本地惯例为准）：

- cognition_versions: version_id PK, version_number UNIQUE, git_commit UNIQUE, content_sha256, parent_version_id, operation_type, proposal_id nullable, rollback_target_version_id nullable, manifest digest, created_at。只保存索引/来源；版本不可变。
- cognition_publication_operations: operation_id PK, idempotency_key UNIQUE, proposal_id nullable, expected_git_commit, plan_digest, new_git_commit nullable, state (prepared/ref_updated/finalized/conflict/cancelled/recovery_required), reason, timestamps, error_code；约束并发活跃操作。
- cognition_publication_events: event_id, operation_id, version_id, action, previous_version_id, proposal_id, review_event_id, actor, reason, created_at；append-only，关联操作，去重。
- 扩展 cognition_proposals 的 CHECK 约束和 Python Literal / CLI filter / MCP schema（例如新增 published）。保留 approved_pending_publication/rejected/stale 等旧状态及审核事件；发布事件与审批事件职责分开。
- `status=published` 表示曾发布，不等于当前有效。根据当前正式 manifest 的 rule provenance 与内容校验计算 `effective`（同一规则被替换或回滚后可 false；保留历史记录）。如果 provenance 无法明确对应，返回 unknown/明确错误而非误报 true；需保证旧客户端兼容（例如旧 effective 布尔保守 false，附 effective_status）。
- 数据库迁移必须显式、幂等或有可追踪 schema revision；create_all 不会更新既有 CHECK 约束。遵循现有 Alembic/迁移约定，若无则提供可审计的版本化迁移 CLI；SQLite 测试与 PostgreSQL 隔离测试都要覆盖升级前数据保留。禁止 drop 旧表或生产自动执行。提供备份、升级前检查、失败恢复与回退说明；不要承诺 destructive downgrade 可无损恢复。

## 7. 正式认知统一读取与决策证据

- 将 get_profile/search_cognition/get_cognition_version、agent cognition node、evolution current_snapshot/审批基线、快照保存统一到 `get_active_snapshot()`（实际命名可改）。抽取 `parse_skill_bytes` 避免读取临时工作区。所有 managed 读取均来自受管 Git object；禁止读候选表来补正式认知。
- SkillSnapshot 增加 version_id、version_number、source_mode、git_commit、content_sha256、matches_git_commit 等向后兼容字段；规则 status 不因整个 Skill 发布而一刀切 approved，保留 legacy_unreviewed 与明确发布规则出处。
- 每次决策固定同一认知版本，并在返回及 DecisionRun 快照中记录 version_id、Git commit、hash、证据来源；旧快照保持不可变。发布后下一次工具调用读取新 ref（若缓存按 commit/hash 键且更新失效）；不用重启 MCP 才生效。
- 不将 pending/approved/stale 候选及未经审核反馈视为正式规则；长期记忆中的反馈仍是未验证数据。模型输出不得改变版本、状态或路径。
- 认知异常时 twin 必须明确无法基于正式认知模拟，不输出自信的个人判断；assistant 可显式降级但不可将降级结果冒充个人认知。

## 8. 回滚

- `rollback-preview <version_id>` 只读检查目标为受管链上的合法历史版本，显示当前->目标内容完整 diff、规则影响、理由与摘要。
- `rollback <version_id>` 经独立 TTY 确认后创建新版本：新的 version_id/number、parent 为当前版本、正文等于目标版本 bytes、active provenance 恢复目标快照；记录 rollback_target_version_id。遵循发布相同锁、CAS、账本、恢复机制。
- 不 reset --hard、不删除 commit、不回退版本编号、不改历史审批。旧候选不会因此变回 pending，不自动重新发布；后续规则变更基于新回滚版本重新分析。

## 9. 脱敏 Skill 导出

- `export-preview` 生成仅包含本人明确允许公开的章节/字段的独立 Skill 草稿（建议默认空 allowlist；以显式白名单而非单纯黑名单决定导出），展示完整输出/diff 与 digest；不包含原始反馈、私有历史决策、内部证据、审核理由、凭据、个人敏感信息、私有地址或内部项目细节；扫描可能秘密，风险未清除则拒绝。自动检测不能保证完全脱敏，仍必须人审。
- `export` 仅本地 TTY、独立开关和明确确认，导出到独立 staging 目录，默认不得覆盖现有文件、不得写受管 repo 或公开 Skill 仓库、不得跟随 symlink；不推送、不发布公开仓库、不触发网络操作。记录源版本/hash 和导出 hash（私有账本）。
- 公开仓库原有内容和私人认知库是不同边界；实际发布公开 Skill 由本人另行执行 Git 操作。

## 10. CLI / MCP 契约（拟定，实际名称需交付说明）

建议统一 `uv run --env-file .env python -m app.cognition.cli ...`：

| 子命令 | 行为 | 权限 |
|---|---|---|
| init | 只初始化/迁移 V0.6 DB 结构（显式执行） | 本人 |
| bootstrap --source PATH | 预览/导入首个受管版本 | 本人确认 |
| current | 当前正式版本及一致性状态 | 只读 |
| versions [--limit N] | 版本历史（分页/上限） | 只读 |
| show VERSION_ID | 版本详情及安全元数据 | 只读 |
| preview PROPOSAL_ID | 发布预览与完整 diff | 只读 |
| publish PROPOSAL_ID | 重新校验并发布 | 本人确认 |
| doctor | Git/DB/manifest/配置一致性 | 只读 |
| recover OPERATION_ID | 幂等恢复/对账 | 本人确认 |
| rollback-preview VERSION_ID | 回滚预览 | 只读 |
| rollback VERSION_ID | 新提交回滚 | 本人确认 |
| export-preview | 本地导出预览 | 只读 |
| export | 生成已人工确认的本地脱敏文件 | 本人确认 |

- 所有写操作默认禁用，禁止通过 `--yes`、环境变量或管道绕过交互确认。支持明确取消、非零退出码、结构化安全错误，日志不输出秘密。
- 原 12 个 MCP 工具保持；新增 3 个只读工具：`list_cognition_versions(limit=20)`、`get_cognition_version_detail(version_id)`、`preview_cognition_publication(proposal_id)`（只读预览，限制输出与权限；标注非生效内容；无任何 Git/DB 写入）。总计预期 15 个，若本地已有额外工具则检查预期集合而非强删。现有 get_cognition_version 增强当前正式版本元数据，保持旧字段。
- 不暴露 approve、publish、rollback、recover、bootstrap、export 等 MCP 写接口；发布计划及所有候选内容仅作为数据，不能执行。工具协议验证 tools/list + tools/call，不只是函数调用。

## 11. 测试矩阵与验收

在临时私有 Git repo、SQLite 临时 DB、隔离 PostgreSQL（若可用）、mock LLM/SuperMew 中测试；真实远程数据库不用于破坏性测试。所有 V0.5 测试继续通过。

P0（发布阻塞项）：
- bootstrap 原始 hash 一致、front matter 解析、legacy 状态保留、重复 bootstrap 拒绝、路径/非受管目标拒绝。
- pending/rejected/stale/缺 review event/审批摘要不一致/基线 hash 或 commit 不符均不得发布；旧基线重分析不覆盖旧记录。
- patch old_rule 匹配 0/多次、重复标题、fenced code、跨段、非法 front matter、无变化、未知类型均拒绝；中文及换行保真，非目标正文保持原 bytes。
- preview 无写入，确认前/后内容变化、并发 CAS、重复请求、关闭开关、非 TTY、取消确认、恶意文本/路径/命令注入均不产生正式版本；不得弱化 V0.5 prompt injection 测试。
- 成功发布：新 commit/版本/事件一一对应，正文 hash 与 manifest 相同，旧版本保留，候选 published，只有实际 active provenance 才 effective。
- 故障注入：DB prepare 前失败、commit 生成失败、prepare 后崩溃、ref 更新后 DB 失败、DB finalize 后重复恢复、CAS 冲突、意外 ref、DB/manifest 不一致；验证安全阻止、幂等对账、无重复 commit 生效、无静默 fallback。
- 所有正式认知读取一致，未发布候选不进入正式上下文；发布前后证据变化及旧快照不变，模型不能伪造版本/状态；故障时 twin 明确不可用。
- rollback 新增 commit，恢复目标正文和 provenance，历史不删除、编号单调、候选 effective 正确；回滚同样受确认/CAS/恢复保护。
- MCP 预期工具集合与调用契约、无审批/发布/回滚入口，预览没有副作用，旧客户端兼容。
- 导出默认关闭，白名单与秘密扫描、完整预览确认、路径穿越/symlink/覆盖拒绝；不写公开仓库、不泄露原始反馈或内部证据。

P1：迁移前后旧记忆/决策/反馈/候选/审核事件完整；真实 PostgreSQL 隔离环境迁移和并发锁测试；CLI 错误码与帮助；历史分页、审计事件查询；文档和 .env.example 更新。未执行的集成测试标 NOT_TESTED，不得称全部验收通过。

## 12. 真实环境联调（由本人执行，不属于 Codex 自动开发操作）

1. `uv sync && uv run python -m pytest -q && git diff --check`；审阅改动和测试结果，备份原 PostgreSQL 与 legacy Skill 仓库；确认私有 repo 的访问权限和备份方案。
2. 按交付说明配置新路径，运行显式迁移、bootstrap 预览与人工确认；检查 current/doctor/hash；本人选择 managed 模式，验证 15 个预期 MCP tools（含旧 12），确认真实模型/SuperMew/记忆可用。
3. 查询历史候选 a3642248... 和审核事件，校验当前 baseline；若旧 commit 不符，重新分析原反馈并本人审核新的 proposal_id。保留旧 stale 记录，不修改其历史数据。确认候选规则额外 conditions 是否本人认可。
4. `preview <真实新候选ID>`，查看完整 diff；记录当前 version_id/hash，确认候选尚未生效；通过本人 CLI 发布。查看新 version_id、Git commit、hash、proposal 状态与 publication event；doctor 正常。
5. 同一 RAG 学习问题调用 simulate_decision (save_run=false 或本人明确要求时保存)，核对实际认知证据已引用新规则和版本；再以生产交付场景提问，核对例外不会被误扩展到所有场景。回答变化是质量观察，证据/版本与安全边界才是确定性验收标准。
6. 在专用测试仓库先验证 rollback；若本人确实希望在真实认知库测试，再明确确认回滚并重新发布/重新审批必要的候选。不得为了验收擅自回滚真实认知。
7. 本人审核 export-preview，导出到独立目录，核对不含私人信息；不自动公开发布。

## 13. 交付清单

- 实际修改文件、当前架构说明、与远端快照差异、数据库迁移与备份/恢复命令、配置示例、完整 CLI/MCP 签名与示例。
- 版本状态机、Git/DB 故障恢复说明、实际 P0/P1 测试结果、pytest 原始汇总、隔离 PostgreSQL 测试证据（无法执行明确标注）。
- 逐项 PASS/FAIL/NOT_TESTED，剩余风险（特别是共享 OS 账户的权限边界、脱敏局限、外部依赖可用性）。
- 提供真人联调步骤；不得自行执行真实认知发布或远程迁移。V0.6 完成后建议新增 V0.7 认知评估与数字分身校准阶段（待本人确认），再考虑 V1.0 正式部署。
