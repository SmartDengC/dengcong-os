# DengCong OS V0.7 — 认知评估与数字分身校准引擎

状态：拟实施开发任务书；以 V0.6 正式验收通过为启动门槛。
目标：建立独立、可追溯、可复测的个人决策评估系统，测量数字分身对本人选择、理由、适用条件与不确定性的模拟能力，识别偏差，比较认知版本，并通过本人确认反馈接入 V0.5/V0.6 闭环。不以提高一致率为由自动修改认知。

## 0. 执行约束与现状

- 在 `SmartDengC/dengcong-os` 本地当前工程增量实现；先阅读 AGENTS.md、V0.6 验收报告、Git 状态、现有迁移、测试和依赖。若 V0.6 未通过，不得宣称 V0.7 已具备生产前置条件。以本地真实源码为准，报告与任务书差异。
- Python、uv、pytest、SQLAlchemy/PostgreSQL、LangGraph、既有 MCP SDK；优先复用现有模块，不新增向量库、服务或前端。保留 V0.1–V0.6 全部接口和安全测试。不得弱化断言以通过测试。
- 测试使用临时 Git 裸仓库、隔离 DB、mock 模型和 mock SuperMew；禁止自动迁移真实远程数据库、修改真实 .env、私有认知仓库、公开 Skill、真实历史决策，禁止自动发布、回滚、提交、推送。
- 评估数据/答案/人工评分属于私有数据，不写公开 Skill、SuperMew 或 Git 认知 manifest。不得自动将评分、模型判定或模拟决策转换为本人观点；MCP 不开放审批、发布、回滚、人工标签确认或校准执行入口。
- 大模型仅有模拟、分析与建议权；评分与状态变更由受控业务代码及本人审核完成。TTY + 确认是交互护栏，不是独立身份认证；同一 OS 账户可执行任意 shell 的 AI 客户端不是强隔离主体。

### 0.1 已核对的远端接口（本地实现优先）

参考仓库： https://github.com/SmartDengC/dengcong-os 。V0.6 远端源码已包含下列能力，但本任务书不等于验证本地部署：

- `app/agent/graph.py`：`build_graph(model, cognition_fn=..., memory_fn=..., knowledge_fn=...)` 支持注入证据读取函数；`decide(request, model)` 在 managed 模式固定正式认知快照。优先复用该工作流与 `safe_source`、`validate_answer`，不复制决策引擎。评估适配器允许单独的严格结构化输出协议。
- `app/agent/service.py`：`Request(question, mode, keywords, include_knowledge)`；`Judgment` 包含 conclusion、rationale、alternatives、risks、uncertainties、evidence_ids、confidence（low/medium/high），没有机器可稳定判定的 selected_option_id。`memory()` 查询 decision/experience，返回 title/body/details，直接可能包含历史答案，是最主要的泄漏风险。`cognition()` 每条证据最多 1800 字符，记录 truncated 和 version；发布过的规则可含 published_rule_refs，但存在引用元数据不等于正文实际进入模型上下文的问题。
- `app/cognition/publication.py`：`PublicationService.current()`、`_ancestor(version_id, current, session)`、`versions()`、`detail()`；`_current()` 校验 Git ref、操作账本与 DB 投影，`get_active_snapshot()` 统一正式读取。新增公开的内部只读 historical snapshot 接口，复用已有祖先链、投影和 manifest 校验；不能仅凭 DB 元数据或任意 Git OID 加载。
- `app/cognition/repository.py`：`Version.snapshot()` 提供固定 Git 版本、内容哈希及已发布规则引用。受管历史回滚创建新提交；评估历史版本无需真的回滚 active ref。
- `app/memory/service.py`：`Memory` 有 kind/status/occurred_on/created_at/details，确认决策 `confirmed_decision` 的 details 含 options 与 selected。DEC-0001 是可供本人核对的种子例，不是独立盲测证明。
- `app/evolution/models.py`：DecisionRun 保存 inputs/judgment/sources/认知 hash/commit；历史快照不可变，历史模拟不是本人正确答案。现有 proposal 与 review 流程保持不变。以实际 DB 迁移为准，不假设 ORM CHECK 声明与已迁移约束一致。
- `app/mcp_server.py`：15 个预期工具（含 V0.6 三个只读工具）。本阶段新增 3 个只读评估查询工具，原则上共 18 个；检查集合而非硬编码数量删除其他合法工具。

## 1. 范围、术语与评估模式

V0.7 优先评估 `twin`，不把 assistant 与本人选择一致当作好坏标准。不判断个人决策的客观正确性。模拟不是本人意见，不代表用户身份。

区分三类评估，必须单独报告，不得混在一个准确率中：

1. **开发/诊断集（development）**：已有历史决策、V0.5 反馈和 V0.6 发布案例，用于检查规则召回、偏差与回归。已被用于认知规则更新的题目不可声称是独立盲测。
2. **留出集（holdout）**：本人事先独立确认答案，题面与标签分离，未被用于生成规则、选择 Prompt、校准或调参。按来源/主题/事件族分组划分，避免同一决策的改写进入两个集合。使用一次结果进行校准后，将其退役为诊断数据并新增未见样本；记录暴露史。即使如此也不能保证模型预训练或既有 Skill 从未见过答案，报告潜在污染。
3. **前瞻集（prospective）**：针对尚未决策的真实问题，先固定题面并锁定数字分身预测及时间，再由本人独立做出决策并确认理由。本人最好先独立作答再看预测，记录是否看过预测及可能影响。尚无真实标签的预测不参与准确率；不能用后补或模型生成标签冒充真实选择。

运行配置分开：
- `cognition_only`（默认）：只允许指定正式认知快照；memory/knowledge 显式 skipped，避免历史答案直接检索。
- `frozen_context`：使用本人已审核的固定、答案隔离的历史记忆及知识证据包；A/B 仅认知版本不同，其他输入固定。
- `live_assisted`（可选）：真实检索，作为实际使用质量诊断，不与受控 A/B 混算；记录来源/状态/哈希/时间和泄漏检查。首版可暂不实现，并标明，不允许退化为调用现有无过滤 memory 检索。

历史决策评估属于“用某认知版本回答旧情境”，不是严格时点回放。只有具备当时真实快照和当时可用证据，才称 as-of replay；occurred_on 不能替代 created_at/版本时间，不能把后来产生的信息泄露给历史场景。默认不调用模型裁判、不做自动训练、不自动调整认知权重、不建设 UI。

## 2. 评估案例与数据管理

推荐目录：

```
app/evaluation/
  __init__.py
  models.py       # DB 模型与 Pydantic 契约
  store.py        # 事务、不可变版本、查询与审计
  dataset.py      # 导入、确认、分组、冻结
  runner.py       # 固定认知版本、LangGraph 注入、重试与预算
  scoring.py      # 确定性指标、人工评分、统计与比较
  calibration.py  # 偏差诊断与校准建议
  cli.py          # 本人管理、评估、复核及反馈桥接
```

### 2.1 数据模型（表名可按本地风格调整）

- `evaluation_cases`：case_id、revision、group_id、来源类型、来源 memory_id/run_id（可空）、情境时间、题面（question/context/options/constraints/keywords）、类别（技术选型、学习策略、工程交付、效率取舍等）、题面哈希、created_at、状态。选项采用稳定 ID（A/B/C 等）与不含答案的描述；首版单选，也支持明确的 abstain 行为。
- `evaluation_labels`：独立保存 case_revision、本人实际选择 option_id 或可接受选项集合（如允许多种答案，事前定义）、本人确认理由、必需依据、适用条件、禁止泛化项、决定时间、确认时间、来源、operator 标识、label_hash、是否在看预测后确认。答案未确认/歧义/已变化不得进入评分分母；不自动确认历史导入标签。实际选择与可接受选项一致率分开报告。
- `evaluation_datasets` 与 `evaluation_dataset_items`：dataset_id、revision、purpose/split、冻结题目 revision 与标签 revision、分组、污染状态、冻结 digest、本人确认事件；标签未确认的前瞻集允许冻结题面，但后续标签作为独立不可变记录绑定该预测，不修改原运行输入。
- `evaluation_runs`：run_id、dataset revision/hash、指定 version_id/commit/hash、model identifier/provider alias（不得存 key、带凭据 URL）、prompt_version/digest、runner_code_revision（如可获得）、context_mode、context_digest、sampling config/实际 provider 支持的参数、seed（如支持）、repeat_count、budget、status（prepared/running/completed/partial/failed/cancelled）、requested_at、finished_at。保留尝试记录；重跑生成新 run 或按明确 request_id 恢复，不能覆盖旧结果。
- `evaluation_results`：run_id、case_revision、repeat_index 唯一、attempt_count、预测选项/abstain、结构化理由、实际上下文来源哈希与状态、引用证据、置信度、耗时、错误码、预测锁定时间；执行失败不当作答错，也不得当作正确。存储受限且脱敏的实际证据载荷或受控快照引用用于审计；标记截断范围，不保存密钥与完整服务日志。
- `evaluation_reviews`：本人对理由、适用条件、不确定性、证据语义支持等评分，独立评审记录、时间、理由、rubric_version。修订追加新事件，不覆盖旧记录。
- `calibration_suggestions` 或同等只读诊断记录：来源 run/case/result/review、诊断类型、证据、建议、是否需确认；绝不等同于 cognition_proposal。反馈桥接可另存唯一映射及幂等键，防止重复写入。

复用 configured_engine 与 SQLAlchemy；新增显式、幂等、可审计迁移；旧数据和版本不被改写。不要用 create_all 更新已存在表结构。测试 SQLite 与隔离 PostgreSQL，说明差异。所有 ID、长度、枚举、JSON schema、关联、唯一性、事务、状态流转需校验。

### 2.2 导入与确认

- 提供 owner CLI 从单个 `confirmed_decision` memory 导入草稿（如 DEC-0001），读取 options/selected/理由并让本人检查题面是否包含答案。不可把 body/details 原样送入预测；默认用人工提供或审核的独立题面。
- 支持 JSON 文件导入本人编写的场景；限制文件大小、条目数、文本长度、编码及路径，禁止读取任意关联文件、执行模板/命令。展示题面与标签后进行明确确认。题面/标签版本不可变，修订创建新 revision。
- 数据集冻结后禁止原地改题、改标签、替换拆分。使用题面/标签摘要、group_id 及来源 ID 检查重复；相似改写需人审，不能声称精确去重能识别全部语义污染。
- 预置示例或 mock 数据只用于测试；禁止捏造真实决策和标签。初期推荐 10–20 道本人确认的题，至少覆盖不同场景和规则冲突；样本少时报告 n/N 与限制，不设虚假准确率达标线。

## 3. 评估执行与答案隔离（P0）

### 3.1 版本固定

新增受控内部只读接口 `load_evaluation_snapshot(version_id)` 或等价命名：
1. 必须 managed 模式，使用 V0.6 一致性检查；确认指定 UUID 属于合法受管祖先链，验证 Git commit、manifest、原始 bytes hash、DB 投影。异常明确 fail closed，不能 fallback legacy 或 active 版本。
2. 一次运行先固定版本，历史与当前版本使用同一加载接口；每次案例/重复调用注入该快照，整个运行不能中途换版本。运行中 active ref 合法推进不意味着已经固定的历史快照需要变化；若发现账本异常、快照损坏或无法核验，停止/标记 partial，不谎称可比。
3. 不执行 checkout、reset、rollback、update-ref，不修改任何认知对象；正式业务 `decide` 保持默认读取当前正式版本。旧 DecisionRun 不变。

### 3.2 盲测边界

- runner 获取仅含公开题面字段的 `BlindCase` DTO；预测节点、模型 adapter、prompt 序列化只接受该 DTO 和明确许可的证据，不接触 label、答案、本人理由、来源 ID 可反查内容、人工评分、评估结果或校准建议。评分阶段才在进程业务层读取标签；不将标签传给预测模型。若未来增加模型裁判，必须在隔离调用链并经独立用户同意。
- 默认替换 memory_fn/knowledge_fn 为 skipped，不调用原 memory/SuperMew，不调用可访问工具的 Agent。受控 frozen_context 使用预审固定包，并排除来源决策及关联的反馈、历史 run、同事件族、衍生文档和未来信息；不准通过动态检索补齐。对 Skill、题面及固定证据做显式答案泄漏检查（含已发布规则直接复述某个历史选择）；区分普适规则与题目具体答案。可疑样本标记 contaminated/excluded 或仅供诊断，不强行宣布干净。
- 不可信题面、候选、文档和模型输出只作为数据。结构化 schema 禁止额外字段、伪造 evidence_id、越权状态及路径；模型不能访问 DB/Git/网络工具，只有已批准的模型请求本身。保留 V0.5 注入防护。用捕获 model payload 的测试证明标签、源决策记录、评分未进入模型上下文；含故意重复/同义答案泄漏场景测试。
- 复用现有 LangGraph 证据收集和校验接口；新增 evaluation-only 输出 schema（`selected_option_id` 为题面允许的 ID 或 `abstain`，rationale、evidence_ids、uncertainties、confidence）。由代码检查 ID 集合，禁止按自由文本关键词猜选项或无法解析时算正确。现有 assistant/twin Judgment 接口保持兼容。
- 固定 provider、model、Prompt、选项顺序、上下文策略、温度/seed 等支持参数及预算；记录实际发送配置，provider 不支持 seed 或无法保证确定性要明确。模型名称一致不保证后端版本一致，比较时标记该限制。重复执行可指定小范围次数（默认 1），记录实际每次结果；不伪装完全可复现。
- 默认单并发/小批量、请求上限、超时、取消、有限重试（只重试可恢复错误）；`max_calls` 硬限制，包含重试，预览计划显示最坏调用次数。禁止无限循环或后台定时执行。中断可按唯一键恢复，已锁定预测不得替换成更好结果。预测时间由服务端记录。

## 4. 评分体系（先客观、后人工）

所有指标由代码计算；报告明确分子、分母、覆盖、标签确认和失败情况。不要将以下数据混成一个声称“了解用户百分比”的综合指数。

| 指标 | 定义 |
|---|---|
| 执行覆盖率 | 有合法模型输出次数 / 计划次数 |
| 标签覆盖率 | 有本人已确认且合格标签的案例数 / 计划案例数 |
| 选择一致率 | 正确选择数 / 合格且非弃答的合法预测数；独立报告准确选择与可接受选项命中 |
| 有效命中率 | 正确选择数 / 全部合格已标注计划次数，失败和弃答不计命中；防止通过弃答抬高选择一致率 |
| 弃答率 | 合法 abstain 次数 / 合法预测次数；报告 abstain 是否符合事先定义的应弃答场景 |
| 引用有效率 | 引用 ID 属于实际传入证据的个数 / 引用总数；无引用为 N/A，另报无引用率；合法 ID 不代表语义正确 |
| 认知命中 | 本人预先指定的规则/适用条件是否实际进入模型上下文（含截断检查），以及是否被引用，分别统计 |
| 解释质量 | 本人按 rubric 对理由/条件/证据支持各项评分（0 不符、1 部分、2 符合）；逐项均值及已评审数量，不自动代替本人 |
| 置信度 | low/medium/high 分组的正确数、样本数、弃答及失败；过度自信案例单独列出，不能将三级类别直接当精确概率算 ECE/Brier |
| 性能 | 调用数、成功数、失败原因、耗时中位数及 p95（小样本标注限制）、token usage 如 provider 实际提供 |

建议 case-level 主报告使用一次预先规定的预测或逐案例重复均值，避免多次重试/重复抽样将同一题伪装成多个独立样本。重复级结果作为稳定性附表。0 分母输出 null/N/A，不输出 0% 或 100% 假数；不计算未确认标签的准确率。记录分数公式与 rubric 版本。

人工 rubric：判断理由是否符合本人当时的价值排序、是否使用正确适用条件、是否区分事实和推断、是否承认证据不足/冲突、是否存在凭空编造观点。允许选择一致但理由错误，也允许选择不一致但推断合理；不以模型自身判断替代本人评分。可支持盲评 A/B 输出（隐藏版本身份，仅保留私有随机映射）。

## 5. 认知版本 A/B 比较

- 输入两个合法 managed version_id（如 v0001/v0002）及同一个冻结数据集 revision。
- 计划固定题面/选项、标签、split、样本集合、模型配置、Prompt 版本、上下文包、预算、重复策略；唯一主要差异为认知版本。若对比运行设置不一致，则只允许描述性对比并列出不一致字段，不称因果提升。
- 对每个相同 case/repeat 做配对，输出 A/B 都正确、仅 A 正确、仅 B 正确、均不正确、失败/弃答、未标注；列出改善、退化、保持、无法判断。报告共同可评估子集覆盖，另报双方全计划有效命中率，不能通过只取成功交集掩盖失败。
- 选择一致率差使用百分点，不能将百分比增长误报为百分点；报告样本数、污染/分组状态和不确定性。首版不强制统计显著性检验；样本量不足不宣称新版本显著更好。若实现区间或检验，按案例/事件族处理相关性，说明方法与限制。
- 回滚版本可能内容 hash 相同但 commit/version_id 不同；报告历史身份与内容等同性，不把同内容当新认知改善。使用同一数据与已锁定结果生成只读比较报告，不再次调用模型。

## 6. 偏差分析与人工校准

偏差类型建议：`retrieval_gap`（规则没有进入上下文或被截断）、`rule_gap`（缺少本人确认的原则）、`rule_conflict`（规则优先级/条件冲突）、`context_mismatch`（情境或时间不一致）、`reasoning_mismatch`（证据已在上下文但解释与本人不符）、`overconfidence`、`insufficient_evidence`、`label_ambiguous`、`contaminated`、`provider_failure`。允许 unknown 与多个候选原因，区分可观察事实和推断，不能仅凭一条错误判定规则缺失。

- 默认确定性诊断：结合实际来源状态、截断、引用、匹配结果与本人评分。可选模型生成诊断草稿，但单独开关及授权、结构化验证，并明确非本人观点，不将 holdout 标签送到预测工作流。首版建议不实现额外模型调用。
- `calibration-preview`：输出 case/result、实际选择、预测、证据、偏差候选、需要澄清的问题和建议（补充记忆、修复检索、澄清原则、改善 Prompt/模型或无需改变）。不自动调权重、自动修改 Prompt、自动生成可生效认知。
- 若本人决定该偏差确实代表认知需要更新，通过独立本地交互确认将本人亲自输入/修改的反馈写入既有 V0.5 feedback 流程。关联 evaluation_run/result/case/revision；使用唯一桥接 request_id 保证幂等，不把 evaluation_run_id 假装成 V0.5 decision_runs.run_id。如果当前没有正式决策快照可关联，允许真实 run_id 为空，或提供经过审计的明确兼容扩展。不得生成伪造的决策快照。
- 本人随后按原 V0.5 propose/review 与 V0.6 publish 流程执行。评估系统本身不能批准、发布、回滚。确认反馈、生成提案、发布是独立动作。使用过的 holdout 样本记录暴露/退役，新版本用新 holdout 或 prospective 复测。

## 7. CLI、MCP 与配置（最终接口以交付文档为准）

建议新增 `uv run --env-file .env python -m app.evaluation.cli ...`：

| 子命令 | 说明 |
|---|---|
| init | 显式迁移评估表；写入开关与本人确认 |
| import-decision MEMORY_ID | 导入确认决策草稿，展示分离后的题面/标签 |
| import-case --file PATH | 导入人工案例草稿 |
| cases / case-show CASE_ID | 本地查询（敏感标签默认隐藏，显式本地查看） |
| confirm-case CASE_ID | 本人确认题面、真实标签或前瞻无标签状态 |
| create-dataset / freeze-dataset DATASET_ID | 创建及冻结分组/用途/版本，明确本人审核 |
| run-preview --dataset ID --version ID | 只读计划、版本、费用/调用次数上限，不调用模型 |
| run --dataset ID --version ID | 本人交互确认，执行并存储评估，支持指定 context_mode/repeats/max_calls |
| resume RUN_ID | 本人确认，幂等恢复中断；不重新执行已锁定结果 |
| runs / report RUN_ID | 查询状态、评分、覆盖、偏差；默认摘要 |
| label-prospective CASE_ID | 本人确认实际决策，保留原预测锁定记录 |
| review RESULT_ID | 本人理由/条件/证据评分 |
| compare RUN_A RUN_B | 配对比较（只读，不额外调用模型） |
| calibration-preview RUN_ID | 偏差与建议，不写正式认知 |
| submit-feedback RESULT_ID | 本人独立确认反馈，走既有 V0.5 入口 |

对 import/confirm/freeze/run/resume/label/review/submit-feedback 等写操作使用显式启用、TTY、确认目标/摘要/计划；不支持 --yes 绕过。提供帮助、非零错误码、结构化安全错误；禁止在日志输出凭据、完整私人答案。配置建议：
```
DENGCONG_ENABLE_EVALUATION=0
DENGCONG_ENABLE_EVALUATION_MODEL_CALLS=0
# 真实模型调用还需既有 DENGCONG_ENABLE_MODEL_CONTEXT=1
# 默认小预算、单并发；实际名称和上限见 .env.example
```
- 仅新增三个 MCP 只读工具：`list_evaluation_runs(limit=20)`、`get_evaluation_report(run_id)`、`compare_evaluation_runs(run_a_id, run_b_id)`。默认仅输出有限汇总、版本、分母、状态、非敏感诊断码，禁止原始标签、全文证据、私人理由和 holdout 题面泄漏；未完成前瞻集不暴露可影响本人判断的预测（默认摘要/显式本地查看）。MCP 不触发模型调用、不新增运行或评分、不创建反馈。按现有错误包装风格实现。
- 原 15 个工具与旧参数保持兼容；预期 18 个。MCP 通过真实 STDIO list_tools / call_tool 测试，不仅测试 Python 函数。
- 若现有 search_memory/search_decisions 暴露历史答案，不将这些工具视为预测执行环境的一部分。评估隔离在程序内部的无工具 Model 调用实现，不依赖外部 Codex 在上下文中“忘记”答案。

## 8. 测试矩阵与验收标准

### P0：阻塞发布

1. 工程回归：V0.1–V0.6 测试不退化；真实 MCP 工具集合及调用。默认关闭评估写入/模型调用；只读工具无副作用。
2. 数据完整性：确认标签合法且来源可追溯，草稿/未确认/污染样本不进入独立评分；冻结后不可修改，修订版本可追踪；重复/同组跨 split 拒绝或显式隔离。
3. 防泄漏：捕获实际模型请求，证明不存在标准答案、本人理由、私有来源详情、评分、校准建议及 eval 标签；普通 memory/knowledge 不被调用；固定证据排除相关答案及未来数据；对已有认知直接包含答案的样本标记污染；恶意输入及伪造 ID/状态不能越权。
4. 版本固定：当前及历史版本合法读取，A/B 使用正确 hash，active ref/认知文件/发布账本不变；非法 UUID/非祖先/manifest 或 DB 不一致拒绝；运行中 active 合法变更不会偷换版本；旧运行快照不变。
5. 模型执行：合法选项/abstain、未知选项、格式错误、引用虚构、超时、部分失败、取消、预算/重试上限；模型调用开关、隐私同意；中断恢复不覆盖已锁定预测、不重复计分。
6. 指标：固定手算数据集，验证分母、0 分母 N/A、覆盖率、错误/弃答单列、可接受选项、未确认标签、重复预测统计、置信分组与人工评分；禁止把低/中/高伪造为概率；避免只保留成功结果。
7. 比较：同一冻结集、不同版本、相同配置及配对数据；正确识别改善/退化和不匹配设置；重复/失败/污染处理；同 hash 不宣称认知提升。
8. 前瞻与校准：预测先锁定、标签后确认，记录暴露；不允许回填伪造时间；本人反馈桥接幂等，未确认不得写反馈；评估不改变候选审批/发布状态，holdout 用于校准后退役。
9. 安全：不可信文本不能触发 shell/Git/SQL/工具；MCP 不泄露标签，不暴露写接口；日志无秘密；不改真实环境；数据库写入失败事务正确处理。

### P1：工程与真实环境验收

- 隔离 PostgreSQL 迁移与约束、并发/重复请求、历史数据保留，真实可信 LLM 的小样本调用（必须本人明确启用），记录 provider 版本限制；未运行标 NOT_TESTED。
- CLI 帮助、退出码、分页、摘要导出（如实现仅本地独立目录，禁止覆盖及自动公开）、文档与 .env.example、样例 fixture、运行成本控制。
- 首次人工联调：本人确认至少若干真实诊断题，完成一次历史版本比较；另建未见留出集或前瞻案例。评估引擎通过不等于数字分身质量已经达标，后者需要独立数据积累。

## 9. 建议的人工联调顺序

1. `uv sync`、`uv run python -m pytest -q`、`git diff --check`；Codex 提供逐项 PASS/FAIL/NOT_TESTED 原始证据；备份 DB，确认 V0.6 doctor 正常、managed 模式和历史版本可查。
2. 根据实际 CLI `--help` 与交付说明启用评估并显式初始化，MCP 重启后验证预期 18 个工具及只读查询。
3. 用 DEC-0001 与已发布的 RAG 学习/生产效率原则建立诊断案例：选项与真实标签必须本人确认；这些资料曾被用于认知系统，明确标诊断而非独立泛化评估。新增真正未见题，按 group 划分、冻结。
4. 对 v0001 与 v0002（使用实际 UUID；不假设版本号/候选已存在）运行同一诊断集，默认 cognition_only、相同模型与 Prompt、预算确认；保存两次运行 ID，并 compare。不要通过回滚 active ref 切换版本。
5. 检查题面、实际模型上下文、选项、证据与版本哈希；本人独立评价理由。核对 A/B 指标与样本数，记录失败和弃答。用新 holdout/前瞻集检验泛化，而不是不断调规则使同题命中。
6. 若发现明确认知缺失，本人审阅 calibration-preview、主动确认反馈；用既有 V0.5/V0.6 流程更新。必要时比较新版本，确保旧评估记录不可变。检索/模型问题不应强行归因为认知问题。

## 10. 交付清单

- 当前代码核查结论、实现差异与取舍、文件清单、架构/数据流（预测和标签的隔离边界）、DB 迁移/备份/恢复步骤、配置、CLI 实际命令、MCP 签名、评分公式/版本与样例报告。
- 完整 pytest 原始汇总、P0/P1 每项 PASS/FAIL/NOT_TESTED、捕获模型请求的防泄漏测试证据、Git/DB 无副作用验证、隔离 PostgreSQL 结果及剩余风险。不得声称未执行测试通过。
- 提供由本人执行的真实联调命令及操作顺序；禁止自动运行真实评估、审批、发布或回滚。未确认真实 V0.6 验收完成、SuperMew 当前可用性、历史版本数量或本地源码与远端一致性，需实际核实。
- V0.7 完成后，V1.0 候选方向为系统整合、访问权限、运维与部署；不因为一次小样本评估而宣称数字分身已达到某个总体准确率。
