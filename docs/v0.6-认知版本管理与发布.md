# V0.6 认知版本管理与发布

私有 Git 仓库中的 refs/heads/cognition-active 指向当前受管版本。每个版本提交含 SKILL.md 和 manifest.json。Manifest 保存版本号、父节点、操作 ID、正文 SHA-256 和生效规则的来源。正文通过 Git 对象读取。PostgreSQL 保存准备操作、版本索引、审核绑定及发布事件。

Bootstrap、发布和回滚在本地确认后进入同一发布流程。程序先提交数据库准备记录，再生成并校验 Git 对象，最后用期望旧 OID 比较交换固定 ref。版本投影、发布事件和候选发布状态在一次数据库事务中完成。PostgreSQL 会话级 advisory lock 覆盖准备、移动 ref 与数据库收尾。进程锁不会跨越交互式确认。SQLite 使用同目录文件锁，仅适用于单机隔离测试。

受管读取验证 Git 对象、活动 ref、版本投影与发布事件。读取异常或发现未完成操作时，受管工具返回可诊断错误，决策工作流中止。一次决策固定一个提交。新运行把该版本记录到认知来源 JSON，旧运行保持原样。

## 备份与显式迁移

1. 确认目标实例、账号、schema、应用版本与恢复权限。备份现有数据库并在隔离库测试恢复。可使用已有 PostgreSQL 服务配置，避免把密码放在命令行。
2. 备份 legacy Skill 仓库及其工作区。若已有受管仓库，备份整个 bare repo（包括对象、保留包与受管标记），并在无进行中操作时核对数据库备份的同一版本。
3. 先保持 legacy 模式。确认已有 V0.5 表后，由本人运行显式迁移。新实例先按 V0.5 文档初始化长期记忆与进化表。

    ~~~bash
    pg_dump --dbname=service=dengcong --format=custom --file=dengcong-pre-v06.dump
    pg_restore --list dengcong-pre-v06.dump
    uv run --env-file .env python -m app.cognition.cli init
    ~~~

迁移有版本记录，可重跑。PostgreSQL 在事务中原地扩展候选状态 CHECK。已存在的 SQLite 不重建旧表，从发布索引投影 published。两者的 CLI 和 MCP 采用同一发布与生效语义。旧审批记录保持原样，V0.6 用独立审核绑定记录新审批的候选摘要和基线。MCP 启动不运行迁移。

应用版本回退可先停用发布和受管模式并保留新表、提交及审计。旧应用可能无法识别已发布状态，回退后只进行经过演练的旧版本操作。需要恢复生产时，在隔离环境用对应数据库备份和 Git 备份验证，再由本人决定切换。没有自动删表或强制回写 ref 的回退命令。

## 配置与权限

| 配置 | 默认值 | 用途 |
| --- | --- | --- |
| DENGCONG_COGNITION_MODE | legacy | 已完成 bootstrap 和一致性检查后，由本人设为 managed。 |
| DENGCONG_COGNITION_REPO | 无 | 专用私有 bare Git 仓库绝对路径。目标不得嵌套在其他 Git 仓库或使用符号链接。 |
| DENGCONG_ENABLE_PUBLICATION | 0 | 数据库迁移、bootstrap、发布、恢复与回滚的写操作开关。 |
| DENGCONG_ENABLE_SKILL_EXPORT | 0 | 本地脱敏文件导出的独立开关。 |

继续保留 V0.5 的记忆、反馈、模型、SuperMew 与发布前审核配置。运维写命令要求可信本地 TTY、完整确认文本与理由。TTY 是交互护栏，同一系统账号下可运行任意 shell 的客户端不受强身份隔离。不要授权自动化代为批准、发布、恢复、回滚或导出。

## CLI

以下子命令均使用前缀 uv run --env-file .env python -m app.cognition.cli。

| 子命令 | 行为 |
| --- | --- |
| init | 经确认初始化 V0.6 DB 结构。 |
| bootstrap --source /absolute/legacy/SKILL.md --preview | 检查已提交的 legacy 内容，显示原 hash、Git commit、目标路径和完整预览。 |
| bootstrap --source /absolute/legacy/SKILL.md | 人工确认后导入完全相同的字节，生成第一个正式版本。 |
| current | 读取经校验的当前受管版本。 |
| versions --limit 20 | 查看版本历史，最多 50 项。 |
| show VERSION_ID | 读取指定历史版本与本地审核元数据。 |
| preview PROPOSAL_ID | 查看完整差异、前后哈希、候选摘要、审核事件和计划摘要。 |
| publish PROPOSAL_ID | 重新预览并确认，对当前基线发布一条候选。 |
| doctor | 检查 Git、manifest、数据库索引及未完成操作。 |
| recover OPERATION_ID | 经确认核对已移动的 ref，或安全取消尚未移动 ref 的准备操作。 |
| rollback-preview VERSION_ID | 查看当前正文到历史正文的完整差异及规则来源变化。 |
| rollback VERSION_ID | 经确认创建新的正向版本，恢复目标正文和规则来源。 |
| export-preview --heading '允许公开的章节' | 本地预览明确允许公开的章节、输出内容及摘要。可重复指定 --heading。 |
| export --heading '允许公开的章节' --staging /absolute/staging | 本人确认后在独立已存在目录生成 SKILL.md，拒绝覆盖、符号链接、Git 仓库和受管目录。 |

发布仅对唯一章节内的原文做精确替换。当前执行 refine 和 exception。没有明确定位规则的 add/deprecate 返回 unsupported。conditions、rationale 和 uncertainties 供人工审阅，只有 proposed_rule 进入正式 Skill。

旧 V0.5 批准没有候选摘要，不能直接发布。切换 managed 后，先运行以下命令，再由本人审阅新的候选 ID。旧候选、审核事件和反馈继续保留。

~~~bash
uv run --env-file .env python -m app.evolution.cli reanalyze FEEDBACK_ID
uv run --env-file .env python -m app.evolution.cli show NEW_PROPOSAL_ID
uv run --env-file .env python -m app.evolution.cli approve NEW_PROPOSAL_ID
~~~

## 故障恢复

| 情况 | 结果与处理 |
| --- | --- |
| 数据库准备失败 | 固定 ref 保持原样。检查目标库后从新预览开始。 |
| DB 有 prepared，ref 仍在期望父节点 | 受管读取暂停。用 doctor 查操作 ID，经本人确认执行 recover 安全取消，再从预览重试。 |
| ref 已更新，DB 仍是 prepared 或 ref_updated | 受管读取暂停。recover 验证对象、manifest 和账本后补齐版本与事件。重复执行确认同一结果。 |
| CAS 失败或 ref 指向未知内容 | 停止写入。doctor 报告异常。核对私有库与数据库备份，禁止强制推进 ref。 |
| 校验失败或数据库不可用 | 受管工具明确报错。历史对象与审核记录保留。 |

发生中断时，保留专用 Git 目录、保留包和数据库账本，避免手动清理对象或修改受管 ref。仅经核验的生效 provenance 决定 effective。某条规则被替换或回滚后，历史 published 状态仍保留，effective 会改变。

脱敏预览使用明确章节白名单，并扫描明显的凭据、地址和私有标记。自动扫描无法识别所有私人细节。本人须审核完整导出草稿。导出只写独立 staging，记录源版本、源 hash 和导出 hash，公开发布由本人另行操作。如果进程在文件落地和数据库事务提交之间被强制终止，先检查 staging 文件与私有审计后再发起新导出。

## MCP 与真人验收

现有 12 个工具的调用参数保留。get_cognition_version 继续返回原提交和哈希字段，新增 source_mode，受管模式附 version_id 和 version_number。新增三个只读工具：

| 工具 | 参数与输出 |
| --- | --- |
| list_cognition_versions | limit: int = 20，最大 50。返回有界版本历史。 |
| get_cognition_version_detail | version_id: UUID。返回安全版本元数据和规则来源。 |
| preview_cognition_publication | proposal_id: str。返回受长度限制的未生效差异与计划摘要。 |

1. 审阅变更。运行 uv sync、uv run python -m pytest -q、git diff --check。用隔离数据库和专用测试 Git 仓库先走一遍完整流程。
2. 由本人确认真实备份、显式迁移与 bootstrap。执行 current、doctor，核对初版 hash，再由本人切换 managed 配置。
3. 通过真实 MCP STDIO 核对 15 个预期工具，调用三个只读工具。检查旧候选缺少新审批绑定时被拒绝。
4. 对一个明确选择的反馈重新分析并审核。用 CLI 看完整 diff，核对范围、正文和附加条件。由本人执行 publish，并核对新版本、审核事件、候选状态与 doctor。
5. 用 save_run=false 分别模拟 RAG 学习和生产交付场景。核对认知证据中的正式版本和规则来源。实际模型推断和知识可用性单独记录。
6. 在测试仓库确认回滚增加版本号、恢复目标正文及生效来源。由本人审阅 export-preview，确认后导出至单独 staging 并检查生成内容。
