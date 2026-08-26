# Codex / Cursor 多窗口协作协议

## 1. 使用条件

当用户创建两个及以上窗口，或当前任务将被交给其他窗口继续时读取。单窗口、单阶段任务不需要建立完整协作目录。

项目尚无协作目录时，主控可运行 `python <ai-pm-workflow-skill-dir>/scripts/init_project_workflow.py <project-root>`。脚本只创建缺失目录和模板，不覆盖已有文件；创建后必须用真实材料替换占位状态。

## 2. 最小项目结构

```text
project/
├─ AGENTS.md
├─ workflow/
│  ├─ STATUS.md
│  ├─ TASKS.md
│  ├─ DECISIONS.md
│  └─ HANDOFFS/
├─ requirements/
├─ research/
├─ reviews/
├─ design/
├─ specs/
└─ acceptance/
```

聊天记录不是唯一状态源。目录可按项目已有约定调整，但必须保留等价的状态、任务、决定和交接落点。

## 3. 窗口职责

| `window_role` | 职责 | 默认写入范围 |
|---|---|---|
| `controller` | 识别阶段、请求用户决定、合并结果、推进状态 | `workflow/`、PRD 决定与版本 |
| `research` | 用户、竞品、业务和证据研究 | `research/` |
| `review` | 回答一个专业评审问题 | `reviews/<review-id>.md` |
| `design` | 用户流程、设计系统和原型 | `design/`、`prototype/` |
| `technical` | 可行性、架构、依赖和研发澄清 | 独立技术评审或 Spec 评论 |
| `implementation` | 单一研发任务 | 独立分支/worktree 与声明范围 |
| `qa` | 验收、回归、缺陷和证据 | `acceptance/` |

只有 `controller` 可以修改当前阶段和汇总产品决定。专业窗口只能提交证据、建议、设计或实现产物。

## 4. STATUS.md

```markdown
# 项目状态

- project_id: <真实项目标识或待用户确认>
- primary_stage: <主控当前推进的 P0-P7 + 来源>
- active_workstreams:
  - task_id: <任务标识>
    stage: <P0-P7 + 来源>
    window_role: <角色>
    status: <proposed / active / blocked / handed-off / integrated>
- active_prd: <路径、文档版本、阶段、批准证据或未知>
- active_spec: <路径、文档版本、阶段、来源 PRD 或未知>
- confirmed_decisions: <DECISIONS.md 条目引用>
- blocking_unknowns: <OQ/HYP/CONFLICT 引用>
- active_tasks: <TASKS.md 条目引用>
- next_main_action: <一个动作>
- last_updated_from: <来源产物或人工决定>
```

不得用空泛的“最新”“已完成”“已确认”替代路径、版本或证据。没有信息时写“未知”及影响。

`primary_stage` 只有主控可以修改。并行工作不改变主阶段时，仅更新 `active_workstreams`；工作结果被主控整合后再移除或标记 `integrated`。

## 5. TASKS.md

每个任务至少包含：

```markdown
## <task_id>

- window_role:
- status: proposed / active / blocked / handed-off / integrated
- execution_readiness: advisory / draft / authorized
- objective:
- inputs:
- allowed_scope:
- forbidden_scope:
- expected_output:
- completion_evidence:
- blocking_questions:
- handoff_path:
```

一个窗口只认领一个 `active` 任务。两个任务需要修改同一汇总文件时，拆成独立产物，由主控串行合并。

`advisory` 只能产出建议或差距分析；`draft` 可以形成候选任务但不可领取实施；只有来源 Spec、验证轨道和用户授权均明确时才标记 `authorized`。

## 6. 窗口启动协议

把以下任务头交给每个新窗口：

```markdown
读取项目根目录 AGENTS.md、workflow/STATUS.md、TASKS.md 中的本任务，以及任务引用的来源文件。

开始前输出：
- window_role
- task_id
- 当前阶段及来源
- 使用的主记录及版本
- 来源固定标识（优先使用文档版本 + Git commit；无法获得时记录绝对路径和最后修改时间，并声明漂移风险）
- 允许修改范围
- 预期输出与结束条件
- 需要主控或用户确认的问题

不要推进项目阶段，不要修改未授权文件，不要把评审意见、原型或技术推断写成已确认产品事实。
```

Codex/Cursor 当前会话若在规则更新前已经打开，要求其重新读取以上文件或开启新会话。

本技能不假设宿主能够自动创建窗口。不能自动开窗时，主控输出一段可复制的启动协议，由用户在 Codex/Cursor 新窗口粘贴；新窗口必须先回报已读取的规则、来源版本和任务边界，主控再将任务视为已启动。

## 7. 窗口结束协议

专业窗口写入 `workflow/HANDOFFS/<task_id>.md`：

```markdown
# HANDOFF <task_id>

## 完成内容
## 使用的来源与版本
## 已验证事实
## 推断和建议
## 未知、冲突与风险
## 产物路径
## 验证证据
## 建议主控窗口采取的一个下一动作
```

只有产物真实存在且验证已执行时才填写完成。未运行测试、未查看页面或未获得工具成功结果时必须明确写出。

## 8. 并行边界

- P0/P1 的目标和范围尚不清时，默认由主控串行推进；研究可并行，但不并行生成多个 PRD。
- P3 可按不同评审问题并行，每个角色写独立文件。
- P4 的用户流程、视觉探索和技术可行性可以并行，前提是共享同一 PRD 版本且不修改同一原型文件。
- P4 与 P3 可以跨阶段并行，只要评审问题不依赖尚未决定的设计行为。
- P6 若被 P2-P5 的产品决定阻塞，只能并行做 `advisory` 就绪差距分析或 `draft` 候选任务，不能开始实现。
- P6 只有任务边界、依赖、文件范围、来源 Spec 和实施授权清楚后才并行；实现窗口使用独立分支或 worktree。
- P7 的测试可以并行，产品验收和阶段推进仍由主控汇总。

## 9. 冲突处理

1. 停止修改受影响的汇总文件；
2. 列出冲突来源、版本、各自主张和影响；
3. 可由证据确定的事实先核实；
4. 产品取舍、范围和权限交给用户决定；
5. 主控更新 PRD/STATUS/DECISIONS 后，相关窗口重新基于新版本工作。

不要用“最后写入者获胜”或多数 Agent 投票解决产品冲突。
