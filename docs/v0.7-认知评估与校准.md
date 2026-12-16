# V0.7 认知评估与数字分身校准

这套评估测量数字分身与本人已确认选择的匹配情况，并帮助比较认知版本、查找检索缺口与审阅解释质量。模拟结果和人工标签分开保存。V0.7 通过既有待审核反馈入口分享本人明确提交的校准意见。审批和发布仍走 V0.5 与 V0.6 的独立流程。

## 隔离边界

1. 本人确认案例与标签，再冻结数据集。题面与标签使用独立数据库表。案例及数据集修订创建新的 ID。每个冻结集对同一事件、来源或归一化题面只收录一次，不允许同一事件无记录地跨拆分。
2. 评估读取 V0.6 祖先链上的指定受管版本。它验证提交、manifest、正文哈希及数据库投影，并为整次运行固定快照。模拟历史版本无需移动 active ref。
3. 本地泄漏守卫筛查题面、Skill 与固定证据，检测显式答案、私有来源 ID、本人理由的文本重复、登记的答案变体和部分同义表达。守卫只向预测路径交付放行结果，或记录排除原因。
4. 预测节点复用 LangGraph 的三源收集与合成接口。它只接收题面、稳定选项 ID、实际获准证据和本地证据 ID。模型无法查询评估数据库、长期记忆、SuperMew 或工具。结构化输出校验选项、弃答、置信级别及引用。标签、本人理由、关联源 ID、人工分数与校准建议均留在本地评分路径。
5. 每次调用先在事务中保留预算与尝试记录。服务端锁定成功预测，恢复时只处理未锁定项。默认一轮、每案最多三轮、每槽最多两次尝试、每次调用 35 秒，单次运行最多 300 次调用。实际重试限于超时或明确的连接类失败。输出解析错误和非法引用不会重试。
6. 代码按冻结标签评分，人工复核追加记录。评估通过内容摘要审计模型实际收到的输入。前瞻尚未标注时，MCP 和本地私有报告都隐藏预测及其证据。未记录使用真实服务的 token usage 时返回 null。

默认 cognition_only 将记忆和知识源标记为 skipped。frozen_context 使用由本人在冻结时核准的固定证据包。包内条目必须带来源、事件组、衍生关系、发生时间和当时可用时间。未来、重复或同事件族证据会被拒绝。首版未接入 live_assisted。

development 用来诊断已知历史与回归。holdout 用于未被用作认知修改、Prompt 选择或调参的独立案例。用于校准的留出题应退役，保留原运行并改用新未见题复测。prospective 先锁定预测，再确认本人实际决定时间和是否看过预测。看过预测或预测晚于决定的样本不进入独立准确率。历史认知评估使用指定版本答旧情境，报告时不将它描述为严格时点回放。历史记忆仅有决定日期时，导入以该日期的 UTC 日初作为保守的证据截止时间，记忆入库时间另用于核查证据当时是否可用。

## 迁移与配置

先备份数据库并核对预期 V0.6 版本。隔离库应先完成 V0.1–V0.6 的显式初始化。已有应用表和历史记录保持原样。V0.7 追加版本记录、案例、标签、数据集、运行、结果、尝试、评分、暴露与反馈桥接表。迁移可重复执行，MCP 启动不执行迁移。SQLite 使用本地文件协调锁，PostgreSQL 使用会话级 advisory lock，两者通过唯一约束保护尝试和桥接记录。

~~~bash
pg_dump --dbname=service=dengcong --format=custom --file=dengcong-pre-v07.dump
pg_restore --list dengcong-pre-v07.dump
DENGCONG_ENABLE_EVALUATION=1 uv run --env-file .env python -m app.evaluation.cli init
~~~

回退应用版本时可禁用评估并保留新增表。若需要还原旧数据库，先在隔离库验证备份并由本人安排切换。评估没有自动删表命令。

| 配置 | 默认值 | 用途 |
| --- | --- | --- |
| DENGCONG_ENABLE_EVALUATION | 0 | 控制迁移及本地评估写入。 |
| DENGCONG_ENABLE_EVALUATION_MODEL_CALLS | 0 | 单独授权执行评估模型请求。 |
| DENGCONG_ENABLE_MODEL_CONTEXT | 0 | 既有可信模型上下文授权，也用于评估。 |
| DENGCONG_COGNITION_MODE | legacy | 评估运行需要完成 V0.6 迁移及 bootstrap 后切到 managed。 |
| DENGCONG_ENABLE_EVOLUTION / DENGCONG_ENABLE_FEEDBACK | 0 | 本人提交 V0.5 校准反馈时额外需要这两个开关。 |

写操作需要本地 TTY 和与目标及计划摘要绑定的确认。非交互 shell、管道或 --yes 无法代替确认。TTY 不提供独立的系统身份认证。

## CLI 命令

以下命令使用前缀 uv run --env-file .env python -m app.evaluation.cli。

| 子命令 | 操作 |
| --- | --- |
| init | 显式迁移评估表。 |
| import-decision DEC-0001 --question '已审阅的独立题面' --group historical-python | 从确认记忆导入诊断草稿。只提取选项和待核对选择，须本人提供理由并确认。 |
| import-case --file /path/case.json [--revises CASE_REVISION_ID] [--source-run RUN_ID] | 导入单个 UTF-8 案例草稿。 |
| cases / case-show CASE_REVISION_ID [--show-label] | 查询案例，默认隐藏标签。 |
| confirm-case CASE_REVISION_ID [--label /path/actual-label.json] | 确认题面及真实标签。前瞻案例此时不提供标签。 |
| create-dataset --name NAME --purpose holdout --case CASE_REVISION_ID | 创建草稿。可重复 --case。支持 --bundle 文件及 --revises 另建冻结修订。 |
| freeze-dataset DATASET_REVISION_ID | 核对并冻结分组、标签和固定证据。 |
| run-preview --dataset DATASET_REVISION_ID --version VERSION_ID | 读取只读计划，显示版本、预算、模型标识和摘要。 |
| run --dataset DATASET_REVISION_ID --version VERSION_ID | 交互执行。可传 --context-mode、--repeats、--max-calls 和 --request-id。 |
| resume EVALUATION_RUN_ID | 本人确认后仅恢复未锁定项，沿用原预算和运行配置。 |
| runs / report EVALUATION_RUN_ID [--show-private] | 汇总报告。私有终端可看获准显示的证据与人工标签。 |
| label-prospective CASE_REVISION_ID --file /path/actual.json | 预测锁定后，记录本人选择、真实决定时间及是否看过预测。 |
| review RESULT_ID --file /path/rubric.json | 追加人工评分和理由。 |
| compare RUN_A RUN_B [--show-pairs] | 只读同一案例的配对比较，无模型调用。 |
| calibration-preview EVALUATION_RUN_ID | 本地查看偏差候选、观测事实与建议。 |
| submit-feedback RESULT_ID | 本人亲自输入并明确确认校准反馈，幂等写入待审核记录。 |
| retire-case CASE_REVISION_ID | 登记已经暴露或用于校准的留出题。 |

案例 JSON 包含 purpose、group_id、category、scenario_at 和 problem。problem 包含 question、options，可有 context、constraints 和 keywords。options 形如 [{"id":"A","text":"方案一"},{"id":"B","text":"方案二"}]。已知标签可放在独立 label 字段中作草稿，其 actual_option_id、reason、acceptable_option_ids、required_evidence、conditions、forbidden_generalizations、answer_variants、decided_at 与 saw_prediction 均由本人核对。前瞻草稿省略 label。固定证据包是由案例修订 ID 映射到条目列表的 JSON，每条含 kind、origin_id、group_id、occurred_at、available_at、text，可附 derived_from。文件上限 512 KiB。

## 评分与比较

主报告 case-first-v1 使用每案预先固定的第一次预测槽。重复预测在单独的附表显示，以免加权成多道独立题。每项比率返回分子、分母和值，零分母返回 null。诊断、留出和前瞻运行分别报告。

| 指标 | 公式或口径 |
| --- | --- |
| 执行覆盖率 | 合法预测数 ÷ 计划预测槽，弃答为合法预测。 |
| 标签覆盖率 | 合格且已确认标签数 ÷ 计划案例。污染、已退役、已暴露及被修订取代的案例排除。 |
| 精确 / 可接受选项一致率 | 对应命中数 ÷ 合格且非弃答的有效预测数。 |
| 有效命中率 | 对应命中数 ÷ 合格已标注计划槽。失败、未执行和弃答不算命中。 |
| 弃答 | 合法弃答 ÷ 可显示的合法预测。事先标注为应弃答的样本另报匹配。 |
| 引用与认知命中 | 实际入模 ID 的有效引用率，另报无引用率。对预先确认的必需依据，分别检查实际入模文本及其 ID 是否被引用。 |
| 人工解释评分 | 六项 rubric 按 0 不符、1 部分符合、2 符合分别计算均值。使用各结果最新评分，保留旧事件。 |
| 置信和性能 | low/medium/high 分组计数与一致率，高置信错例另计。报告耗时中位数、最近秩 p95 和调用错误。 |

A/B 保持冻结集、题面、标签、选项顺序、模型、Prompt、预算和证据策略一致。对相同案例与重复编号配对，列出双方正确、单侧正确、均不正确、失败或弃答、排除和未标注。分别报告共同可评估覆盖率与双方全计划有效命中率。设置不同仅提供描述性比较，报告百分点变化。同正文哈希不视为认知提升。结果不做显著性断言。

## MCP 与真人验收

新增三个只读工具，保留原有 15 个工具。list_evaluation_runs(limit=20) 上限 50。get_evaluation_report(run_id) 返回汇总。compare_evaluation_runs(run_a_id, run_b_id) 返回配对汇总。三个工具不返回题面、原始标签、私人理由或证据正文，不触发评估写入。

1. 审阅测试结果。由本人确认 V0.6 doctor 正常、managed 历史可查，再备份并执行 V0.7 显式迁移，核对 18 个预期 MCP 工具。
2. 导入 DEC-0001 作为诊断草稿。用本人独立提供的标签确认，再创建诊断集。独立创建未见留出题或尚未决策的前瞻题。
3. 用两个实际版本 UUID 对同一冻结诊断集做 run-preview，确认模型授权、上下文模式和调用预算，分别执行并保存运行 ID。用 compare 阅读共同覆盖率、失败、弃答和配对结果。
4. 用私有报告检查实际入模证据。本人评审理由与适用条件。前瞻场景先锁定模型预测，独立做出真实选择，再运行 label-prospective。
5. 使用 calibration-preview 查阅需要澄清的偏差。如果确需更新认知，亲自撰写反馈并确认提交，随后按既有批准和发布流程处理。用新留出或前瞻样本复测。

文本泄漏筛查不能证明模型预训练或形式不同的改写从未见过答案。冻结证据的来源与历史时间仍需要人审。模型名称与固定请求配置不能验证供应商后端版本、采样确定性或数据保留方式。小样本结果只描述所用案例。真实模型与真实环境需要本人另行验收。
