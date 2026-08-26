---
name: pm-doc-guard
description: 对本地 AI 产品需求分析、PRD 和 Feature Spec 执行确定性质量门，并在用户要进入研发或选择 SDD 流程时，根据任务目标、存量/新建形态、契约面、输出确定性和风险推荐最小合适的交付模式与验证轨道。适用于校验、lint、自检、CI、流转前验收、追踪断链检查和 Spec Kit/OpenSpec/项目原生流程选择；默认只读，不替代语义评审、技术可行性、人工批准或实施授权。
---

# PM 文档守门

## 定位

先用确定性脚本检查“机器能够证明的问题”，再进行语义评审和人工门禁。不要用正则表达式判断证据真伪、产品取舍或技术可行性，也不要把机器通过写成业务、研发或上线批准。

默认只报告问题。只有用户明确要求修复时，才调用对应写作技能修改源文档并重新检查。

运行脚本需要 Python 3.11 或更高版本。以下相对命令默认当前目录是本技能目录；从其他目录运行时，改用脚本、文档和来源文件的绝对路径。运行时只依赖标准库；开发或修改技能时，从源码仓库根目录先执行 `python -m pip install -r requirements-dev.txt`，再运行全量测试和 Schema 校验。

## 1. 确认检查目标

读取文档和同目录约定，确认：

- 文档路径；
- 文档类型：`requirement-analysis`、`prd` 或 `feature-spec`；
- 目标门槛：`draft`、`review` 或 `design-plan`；
- Feature Spec 是否有来源 PRD 可用于覆盖检查。
- 是否需要选择 SDD：任务目标、项目已有约定、存量/新建、改动边界、契约面、输出确定性、动作风险和来源就绪度。

只有在证据足够时才使用 `auto`。脚本无法可靠判型时，显式传入 `--doc-type`；不要接受它的猜测继续流转。`--stage` 表示本次要检查的目标门槛，不代表文档已经达到该阶段。

## 2. 运行确定性检查

脚本只使用 Python 标准库，并自动读取 [`references/document-contract.json`](references/document-contract.json)：

```powershell
python scripts/lint_pm_doc.py <文档.md> --doc-type prd --stage review
```

检查 Feature Spec 时同时提供来源 PRD：

```powershell
python scripts/lint_pm_doc.py <spec.md> --doc-type feature-spec --stage design-plan --source-prd <prd.md>
```

`design-plan` 门槛必须提供真实来源 PRD。脚本会比较声明与实际版本、状态和范围，校验来源 PRD 自身，并逐行解析追踪矩阵；只在正文中出现编号不算完成映射。

当前合同对 Feature Spec 的 `design-plan` 转换设置 `approval_evidence_required=true`：文档必须给出结构化批准证据位置，但机器只能检查字段存在，不能证明批准真实有效。

需要供 CI 或其他工具读取时：

```powershell
python scripts/lint_pm_doc.py <文档.md> --format json
```

CI 需要把 WARNING 也作为失败时增加 `--strict`。

调试技能本身时运行：

```powershell
python scripts/lint_pm_doc.py --self-test
```

完整回归使用：

```powershell
python -m unittest discover -s tests -v
```

如果当前 Python 不可用，寻找项目已配置的 Python；不要为一次检查修改用户的全局运行环境。脚本失败、文件不可读或 JSON 无效时，不得声称检查通过。

## 3. 解释结果

| 退出码 | 结论 | 处理 |
|---:|---|---|
| `0` | `PASS_MACHINE_CHECK` 或 `PASS_WITH_WARNINGS` | 没有 ERROR；WARNING 默认不阻断脚本，但不得静默升级阶段 |
| `1` | `BLOCKED`，或严格模式存在 WARNING | 修复 ERROR；`--strict` 下还需处理或显式接受 WARNING |
| `2` | 工具或文档判型错误 | 修复运行环境、输入路径或显式指定文档类型 |

`INFO` 只提示结构或表达改进，不改变退出码。报告每个问题的规则编号、行号、影响和最小修复；相同根因的问题合并说明。

JSON 接口遵循 [`references/lint-result-schema.json`](references/lint-result-schema.json)。同时读取：

- `result` / `machine_gate_result`：机器检查结果；
- `transition_eligible`：当前可验证状态是否已经达到目标门槛；
- `human_approval_required`：是否仍需真实责任方批准；
- `contract_version` 和 `ruleset_sha256`：本次合同与检查脚本共同构成的规则集身份。

CI 必须同时检查退出码和 JSON，不得只搜索 `PASS` 字样。

## 4. 选择 SDD 路径

需要进入研发流程、比较 Spec Kit/OpenSpec 或判断文档粒度时，完整读取 [`references/sdd-routing.md`](references/sdd-routing.md)。先只读检查仓库已有约定，再把有证据的任务属性传给路由脚本：

```powershell
python scripts/recommend_sdd.py --goal "<任务目标>" --cohesive yes --project-state brownfield --existing-engine openspec --existing-persistence change-delta --existing-spec-baseline yes --change-kind behavior-change --scope cross-module --contract-surface none --migration no --output-determinism probabilistic --action-effect none --sensitive-high-impact no --source-readiness review-only --evidence-ref "prd:path/to/prd.md" --format json
```

路由分开输出：

- 交付模式：`DIRECT_PATCH`、`COMPACT_SPEC`、`CHANGE_DELTA`、`FEATURE_FULL` 或 `CONTRACT_FIRST`；
- 工作流引擎：项目既有约定优先，否则才给 `NATIVE_MARKDOWN`、`OPENSPEC` 或 `SPEC_KIT` 建议；
- 验证轨道：确定性测试、契约兼容、概率性 Eval 和安全控制可叠加。

没有上游 PM/Spec 产物时，局部可逆行为变化可以先形成 `COMPACT_SPEC`，不要求伪造 `source_readiness`；但存量跨模块改动仍要先找到可证明“行为保持或行为变化”的真实基线。

普通结果、参数错误和自测结果统一遵循 [`references/sdd-route-schema.json`](references/sdd-route-schema.json)；自动化同时检查进程退出码、`decision` 与 `implementation_allowed`。

`decision=SELECTED` 只表示路由已选定。脚本不接受手填的“产物已就绪”：先按 `required_artifacts` 分别创建独立、至少 32 字节且非空的 UTF-8 本地文件；同一路径不得冒充多个产物。再用重复的 `--artifact-ref "<产物名>=<本地文件>"` 逐项绑定，并用 `--quality-gate-ref <机器质量门 JSON>` 提供质量门结果。质量门必须遵循 `gate_schema_version=1.0.0`，以 `artifact_sha256` 绑定当次文件内容；所有传入的门都通过且覆盖全部必需产物，才可能得到 `artifact_readiness=VERIFIED`。

`VERIFIED` 只证明产物文件完整、非空且哈希绑定一致，不证明内容正确、评审通过或获准实施。所有非 `DIRECT_PATCH` 路径固定 `implementation_allowed=false`；即使 `DIRECT_PATCH` 为 `true`，也只表示机器前置条件满足，不替代真实责任方授权。缺文件、缺项、失败门禁、未覆盖哈希或不可解析证据都会保持未就绪；不得把本次路由输出引用成自己的证据。

`action_effect` 描述产品运行时或自动化执行的外部效果，不是“是否会修改代码文件”。纯代码或文档交付写 `none`，只读外部查询写 `read-only`，真实外部写入按可逆性写 `reversible-write` 或 `irreversible-or-high-impact`。外部写入必须叠加安全控制和真实授权，路由器本身不授予实施权限。

不得仅因任务包含 AI 就选择完整功能流程。只有验收依赖概率性结果时才增加 Eval；高风险只升级安全与人工门禁。关键字段未知时返回 `NEEDS_EVIDENCE`，多个不相关意图返回 `SPLIT_REQUIRED`，两者都不得进入 Implement 或初始化新框架。

## 5. 遵守三层边界

### 机器硬校验

脚本可以确定性检查：

- UTF-8、空文档、模板占位符和未收口字段；
- 必要内容位置、版本记录、当前状态和明显的阶段冲突；
- F01/T01、REQ、AC 等定义是否缺失、重复或悬空；
- Feature Spec 中 `REQ → PRD 来源 → AC → Test/Eval` 是否断链；
- 提供来源 PRD 时，范围条目是否进入追踪矩阵；
- 来源 PRD 的真实版本、状态和质量是否支持 Spec 就绪状态；
- 每个追踪行是否具有明确去向，引用的 REQ、AC 和 Test/Eval 是否真实定义；
- OQ/HYP/CONFLICT 是否写清问题、影响和最晚决策阶段，已关闭项是否明确关闭；
- 验收、指标或 Eval 中的“准确、自然、快速、效果好、功能正常”是否缺少口径或 OQ；
- 已确认或 Design/Plan 状态是否缺少结构化证据位置，是否仍有阻塞未知项。

不要强制章节顺序、连续编号、完整模板或不适用的 AI 模块。章节、结构化字段和表格列可以作为等价内容落点；H1、空标题和普通正文中的编号不能代替实际内容。明确建模且写清影响的 `OQ/HYP/CONFLICT` 是合法未知项，不是普通占位符。

### 语义评审

机器通过后，再检查脚本无法证明的内容：

- 问题、证据、方案比较、范围和产品取舍是否成立；
- 事实、推断、假设、未知项是否在语义上正确分类；
- 流程、规则、状态、异常、权限、失败替代和验收是否形成闭环；
- Demo 是否被过度推断，来源是否真正支持正文结论；
- AI 任务边界、不可接受结果、人工接管、Eval 口径、监控和回退是否充分；
- 行文是否符合“义理、考据、辞章”，是否重复、抽象或造成歧义。

PRD 使用 `$review-ai-prd` 完成语义质量门。需求分析依据 `$analyze-ai-requirement` 的证据台账和方案比较规则复核。Feature Spec 依据 `$prd-to-spec` 的来源、冻结、追踪和 Eval 规则复核；默认不重新生成文档。

### 人工门禁

以下事项必须等待真实责任方决定：

- 业务事实、规则、范围、优先级和来源冲突裁决；
- 研发可行性、PoC 或实验结果、架构和工期承诺；
- 外部写入、不可逆动作、敏感数据和高影响决策的授权、安全或合规批准；
- 真实 Eval 样本、阈值、发布门、负责人、日期、上线和回退决定；
- 将文档升级为交接版、已确认或可进入 Design/Plan 的正式批准。

机器只能证明“证据字段存在”，不能证明证据真实、有效或代表批准。

## 6. 修复并复检

用户明确要求修复时按文档类型路由：

- 需求分析：使用 `$analyze-ai-requirement`；
- PRD：使用 `$write-ai-prd`，修改后再用 `$review-ai-prd`；
- Feature Spec：先回填 PRD 的唯一主记录，再用 `$prd-to-spec` 更新；不要只修 Spec 造成双源漂移。

保留人工修改和版本历史，不为了消除 WARNING 编造事实、阈值、负责人、日期或评审结果。修改后使用相同 `--doc-type`、`--stage` 和来源基线重新运行，直到结论稳定。

## 输出格式

```markdown
## 守门结论
<BLOCKED / PASS_WITH_WARNINGS / PASS_MACHINE_CHECK>

## 确定性问题
<ERROR 和 WARNING；包含位置、影响和最小修复>

## 语义评审交接
<需要调用的技能及其评审重点>

## 人工门禁
<仍需真实确认的决定和证据>

## SDD 路由（适用时）
<交付模式、工作流引擎、验证轨道、选择依据、未解决字段与下一步>
```

最终状态不得高于源文档、真实评审记录和人工批准能够证明的状态。
