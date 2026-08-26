#!/usr/bin/env python3
"""Create the non-destructive project skeleton used by ai-pm-workflow."""

from __future__ import annotations

import argparse
from pathlib import Path


STATUS = """# 项目状态

- project_id: 待用户确认
- primary_stage: P0（来源：尚未建立可信基线）
- active_workstreams: 无
- active_prd: 未知
- active_spec: 未知
- confirmed_decisions: 无
- blocking_unknowns: 待整理
- active_tasks: 无
- next_main_action: 建立可信基线
- last_updated_from: 初始化模板；不是项目事实
"""

TASKS = """# 任务

尚无任务。新增任务时至少填写 task_id、window_role、status、
execution_readiness、objective、inputs、allowed_scope、forbidden_scope、
expected_output、completion_evidence、blocking_questions 和 handoff_path。
"""

DECISIONS = """# 产品决定

尚无已确认决定。只记录可追溯的人工决定，并附来源与影响范围。
"""


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Initialize ai-pm-workflow files without overwriting existing content."
    )
    parser.add_argument("project_root", type=Path, help="Existing project directory")
    args = parser.parse_args()

    root = args.project_root.expanduser().resolve()
    if not root.is_dir():
        parser.error(f"project_root is not an existing directory: {root}")

    directories = [
        "workflow/HANDOFFS",
        "requirements",
        "research",
        "reviews",
        "design",
        "specs",
        "acceptance",
    ]
    for relative in directories:
        (root / relative).mkdir(parents=True, exist_ok=True)

    templates = {
        "workflow/STATUS.md": STATUS,
        "workflow/TASKS.md": TASKS,
        "workflow/DECISIONS.md": DECISIONS,
    }
    created: list[str] = []
    preserved: list[str] = []
    for relative, content in templates.items():
        target = root / relative
        if target.exists():
            preserved.append(relative)
            continue
        target.write_text(content, encoding="utf-8", newline="\n")
        created.append(relative)

    print(f"Project root: {root}")
    print("Created: " + (", ".join(created) if created else "none"))
    print("Preserved: " + (", ".join(preserved) if preserved else "none"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
