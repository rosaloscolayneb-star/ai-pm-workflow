# SDD 路由契约

核实日期：2026-08-06。

## 目录

1. 路由原则
2. 交付模式
3. 验证轨道
4. 决策顺序
5. 证据要求
6. 输出与门禁
7. 一手来源

## 1. 路由原则

- 先识别任务目标、现有项目约定、改动拓扑、契约面、输出确定性和动作风险，再选择流程。
- 用户明确选择和仓库现有 SDD 约定优先。已有 Spec Kit 或项目原生流程时还要确认其持久化方式；默认推荐不得擅自初始化、安装或切换工具。
- 把交付模式、工作流引擎、规格持久化方式和验证轨道分开；不要用一个“轻/重”标签替代判断。
- `uses_ai` 不得单独触发完整功能流程。只有验收依赖概率性结果时才增加 `PROBABILISTIC_EVAL`。
- 高风险不决定使用 Spec Kit 还是 OpenSpec，只增加 `SAFETY_CONTROL` 并禁止无规格快速通道。
- 关键输入未知时返回 `NEEDS_EVIDENCE`；多个不相关意图返回 `SPLIT_REQUIRED`。

## 2. 交付模式

| 模式 | 适用目标 | 默认引擎（没有项目约定时） | 最小产物 |
|---|---|---|---|
| `DIRECT_PATCH` | 纯错字、样式、注释或内部机械修改，不改变行为、共享契约、权限和数据 | `NONE` | 修改和确定性验证证据 |
| `COMPACT_SPEC` | 单一意图、单一边界、可回退的局部行为变化 | `NATIVE_MARKDOWN` | compact spec、AC、Test/Eval 映射 |
| `CHANGE_DELTA` | 存量能力的跨模块、跨团队或跨仓库变化，需要表达新增、修改、删除 | `OPENSPEC` | proposal、delta spec、tasks；Design 按需 |
| `FEATURE_FULL` | 新产品、新系统或需要完整计划与分阶段故事的大功能 | `SPEC_KIT` | Feature Spec、Plan、Tasks |
| `CONTRACT_FIRST` | 共享/公开 API、事件契约、持久化结构或兼容迁移是交付中心 | 存量默认 `OPENSPEC`，全新系统默认 `SPEC_KIT` | 契约、消费者、兼容/迁移、契约测试和回退 |

项目已经使用 OpenSpec、Spec Kit 或其他内部规范时继续沿用；项目约定可以改变引擎，但不能降低验证要求。

## 3. 验证轨道

验证轨道可以叠加：

| 轨道 | 触发条件 | 必须证明的内容 |
|---|---|---|
| `DOC_INTEGRITY` | 存在 PM/Spec 产物 | 来源、状态、追踪、未知项和阶段一致 |
| `DETERMINISTIC_TEST` | 所有代码改动 | 固定输入输出、状态、权限、失败路径和回归 |
| `CONTRACT_COMPATIBILITY` | 共享契约或迁移 | 版本、消费者、兼容策略、迁移、回退和契约测试 |
| `PROBABILISTIC_EVAL` | 可接受结果依赖模型概率性输出 | 样本来源、切片、判定规则、目标状态、失败替代和监控 |
| `SAFETY_CONTROL` | 真实外部写入、不可逆/高影响动作或敏感数据 | 授权、执行前确认、审计、失败处理、暂停、回退或补偿 |

确定性字段、权限和状态优先使用固定测试，不要全部交给 Eval。AI 与高风险轨道可以同时存在。

## 4. 决策顺序

```text
用户或项目已有约定 → 保留引擎
关键字段未知 → NEEDS_EVIDENCE
多个不相关意图 → SPLIT_REQUIRED
共享契约或迁移为中心 → CONTRACT_FIRST
无行为变化、局部、低风险 → DIRECT_PATCH
单一意图、局部、可回退 → COMPACT_SPEC
存量跨边界变化 → CHANGE_DELTA
其余新系统或完整功能 → FEATURE_FULL
```

然后叠加验证轨道：

```text
固定行为 → DETERMINISTIC_TEST
有 PM/Spec → DOC_INTEGRITY
共享契约/迁移 → CONTRACT_COMPATIBILITY
概率性验收 → PROBABILISTIC_EVAL
不可逆/高影响/敏感 → SAFETY_CONTROL
```

## 5. 证据要求

路由前从任务、PRD、Feature Spec 和仓库只读信息中确认：

- 唯一任务目标、意图数量、范围和非目标；
- greenfield 或 brownfield，以及已有 SDD 引擎、持久化方式和 Spec/行为基线；
- 改动是否改变产品行为，涉及本地、跨模块、跨仓库还是系统级边界；
- 是否影响本地私有、共享/公开 API、事件或持久化数据结构；
- 是否需要兼容迁移；
- 验收输出是确定性、概率性还是混合；
- 产品运行时或自动化执行的外部效果：无外部动作、只读、可逆写入还是不可逆/高影响；代码和文档文件本身的修改不算外部写入；
- 是否涉及敏感数据、真实授权、安全或合规批准；
- 存在上游 PM/Spec 产物时，它是只可评审，还是已有可信 Design/Plan 就绪证据。没有上游产物的局部任务不伪造来源状态，而是由所选最小规格建立验收基线。

每个结论保留来源引用。推断可以形成临时推荐，但不得伪装成事实；契约、风险、可逆性或概率性为未知时不得进入 Implement。

## 6. 输出与门禁

运行：

```powershell
python scripts/recommend_sdd.py --goal "<任务目标>" --project-state <greenfield|brownfield> --existing-engine <none|openspec|spec-kit|project-native> --existing-persistence <none|change-delta|flow-forward|living-spec|flow-back> --cohesive yes --change-kind <no-behavior-change|behavior-change> --scope <local|cross-module|cross-repo|system> --contract-surface <none|local-private|shared-api|public-api|event-contract|persisted-data-schema> --migration <yes|no> --output-determinism <deterministic|probabilistic|mixed> --action-effect <none|read-only|reversible-write|irreversible-or-high-impact> --sensitive-high-impact <yes|no> --source-readiness <review-only|design-plan-ready|unknown> --evidence-ref "<PRD、仓库约定、Issue 或用户确认>" --format json
```

输出必须包含：`decision`、输入摘要、`delivery.pattern`、`delivery.engine`、`delivery.persistence`、`validation_tracks`、`reason_codes`、接受与拒绝的证据、`artifact_readiness`、`artifact_integrity`、展开后的 `quality_gate_evidence`、`unresolved_fields`、`human_gates` 和 `next_action`。`required_artifacts` 由交付模式和最终保留的引擎共同决定：沿用 Spec Kit 时输出 Spec Kit 产物，沿用 OpenSpec 时输出 proposal/delta/design/tasks，不得只按抽象模式套一份固定清单。

- `NEEDS_EVIDENCE`：只做发现，不初始化框架或进入实施。
- `SPLIT_REQUIRED`：按可独立发布与验收的单一意图拆分后重跑。
- `SELECTED`：仍需满足来源状态、文档门、真实评审和授权；推荐本身不是批准。

`SELECTED` 与 `implementation_allowed` 是两个不同结论。首次路由通常只选择路径并返回 `required_artifacts`。每个必需产物必须绑定为独立、至少 32 字节且非空的 UTF-8 本地文件；不得把一个路径重复声明成多个产物。按每个返回名称重复传入 `--artifact-ref "<名称>=<存在的本地文件>"`，脚本会输出路径、SHA-256、字节数和格式作为 `artifact_integrity`。

再传入至少一个 `--quality-gate-ref <JSON 文件>`。质量门文件遵循 [`sdd-route-schema.json`](sdd-route-schema.json) 的 `$defs.artifactGateFile`，固定且不允许额外字段：

```json
{
  "gate_schema_version": "1.0.0",
  "tool": "sdd-artifact-gate",
  "result": "PASS_MACHINE_CHECK",
  "exit_code": 0,
  "transition_eligible": true,
  "human_approval_required": false,
  "artifact_sha256": {"compact-spec": "<64 位小写 SHA-256>"}
}
```

一个或多个门可以共同覆盖全部必需产物，但每个传入的门都必须通过，且声明哈希必须匹配本次 `artifact_integrity`。脚本据此推导 `artifact_readiness`，不接受布尔自报。`VERIFIED` 只表示独立文件、非空内容、完整覆盖和哈希绑定已通过机器检查，不表示内容真实、技术可行、人工评审完成或已授权实施。

所有非 `DIRECT_PATCH` 模式固定 `implementation_allowed=false`，即使 `artifact_readiness=VERIFIED` 也不例外。外部可逆写入还必须增加 `SAFETY_CONTROL`、授权记录和回退或补偿要求；不可逆、高影响或敏感场景同样保持禁止。`DIRECT_PATCH` 的 `true` 也只说明机器前置条件满足，不代表真实责任方已经批准实施。

没有 `--evidence-ref` 时只能得到 `NEEDS_EVIDENCE`。引用可以是存在的本地文档路径、仓库规则、Issue/决策编号、URL 或明确标注的用户确认；路径不存在、单字符、路由结果本身和其他不可追踪字符串会进入 `rejected_evidence_refs`。没有上游 PM 文档时必须把 `source_readiness` 保持为 `unknown`，输出会归一为 `NOT_APPLICABLE`。

## 7. 一手来源

- [GitHub Spec Kit 官方文档](https://github.github.com/spec-kit/index.html)：核心链路为 Spec → Plan → Tasks → Implement，并支持质量检查和跨产物分析。
- [GitHub Spec Kit 官方仓库](https://github.com/github/spec-kit)：完整 SDD 工具、项目原则与多智能体集成。
- [OpenSpec 官方仓库](https://github.com/Fission-AI/OpenSpec)：强调轻量、迭代和 brownfield-first 的变更流程。
- [OpenSpec Concepts](https://github.com/Fission-AI/OpenSpec/blob/main/docs/concepts.md)：以 delta spec 管理存量能力变化。
- [OpenSpec Conventions](https://github.com/Fission-AI/OpenSpec/blob/main/openspec/specs/openspec-conventions/spec.md)：规格记录可验证行为契约，不混入实现细节。

官方命令、目录和版本可能变化。实际执行前读取仓库现有配置和当前官方文档；本契约只固定抽象路由，不硬编码易变命令。
