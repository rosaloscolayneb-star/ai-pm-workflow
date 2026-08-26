"""Black-box contract tests for the evidence-based SDD router CLI."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any


SKILL_ROOT = Path(__file__).resolve().parents[1]
SCRIPT = SKILL_ROOT / "scripts" / "recommend_sdd.py"
ROUTE_SCHEMA_VERSION = "2.1.0"
TOOL_VERSION = "2.1.0"

TOP_LEVEL_SCHEMA = {
    "route_schema_version",
    "tool_version",
    "verified_at",
    "decision",
    "implementation_allowed",
    "goal",
    "source_readiness",
    "input_summary",
    "delivery",
    "validation_tracks",
    "reason_codes",
    "evidence_refs",
    "rejected_evidence_refs",
    "artifact_readiness",
    "artifact_evidence",
    "artifact_integrity",
    "quality_gate_evidence",
    "rejected_artifact_refs",
    "rejected_quality_gate_refs",
    "readiness_issues",
    "unresolved_fields",
    "human_gates",
    "next_action",
    "constraints",
}
DELIVERY_SCHEMA = {
    "status",
    "pattern",
    "engine",
    "persistence",
    "required_artifacts",
}

BASE_INPUT: dict[str, Any] = {
    "goal": "修复存量页面中的静态错字",
    "intent_count": 1,
    "cohesive": "yes",
    "project_state": "brownfield",
    "existing_engine": "none",
    "existing_persistence": "none",
    "existing_spec_baseline": "yes",
    "change_kind": "no-behavior-change",
    "scope": "local",
    "contract_surface": "none",
    "migration": "no",
    "output_determinism": "deterministic",
    "action_effect": "none",
    "sensitive_high_impact": "no",
    "has_pm_artifact": "no",
    "source_readiness": "unknown",
    "uses_ai": "no",
    "evidence_refs": ("ISSUE-123",),
    "artifact_refs": (),
    "quality_gate_refs": (),
}


class RecommendSddCliTests(unittest.TestCase):
    """Verify routing decisions through the same JSON boundary used by CI."""

    def run_json_command(
        self, command: list[str]
    ) -> tuple[subprocess.CompletedProcess[str], dict[str, Any]]:
        environment = os.environ.copy()
        environment["PYTHONIOENCODING"] = "utf-8"
        completed = subprocess.run(
            command,
            check=False,
            capture_output=True,
            text=True,
            encoding="utf-8",
            env=environment,
            timeout=30,
        )
        self.assertTrue(
            completed.stdout.strip(),
            msg=f"router did not emit JSON; stderr={completed.stderr!r}",
        )
        try:
            payload = json.loads(completed.stdout)
        except json.JSONDecodeError as error:
            self.fail(f"router stdout is not JSON: {error}; stdout={completed.stdout!r}")
        return completed, payload

    def run_router(self, **overrides: Any) -> dict[str, Any]:
        data = {**BASE_INPUT, **overrides}
        if overrides.get("has_pm_artifact") == "yes" and "source_readiness" not in overrides:
            data["source_readiness"] = "design-plan-ready"
        command = [sys.executable, str(SCRIPT), "--format", "json"]
        for name, value in data.items():
            flag = f"--{name.replace('_', '-')}"
            if name in {"evidence_refs", "artifact_refs", "quality_gate_refs"}:
                singular = name.removesuffix("s").replace("_", "-")
                for reference in value:
                    command.extend([f"--{singular}", str(reference)])
            else:
                command.extend([flag, str(value)])

        completed, payload = self.run_json_command(command)
        self.assertEqual(
            0,
            completed.returncode,
            msg=f"router failed: stdout={completed.stdout!r}; stderr={completed.stderr!r}",
        )

        self.assertEqual(TOP_LEVEL_SCHEMA, set(payload))
        self.assertEqual(DELIVERY_SCHEMA, set(payload["delivery"]))
        self.assertEqual(ROUTE_SCHEMA_VERSION, payload["route_schema_version"])
        self.assertEqual(TOOL_VERSION, payload["tool_version"])
        self.assertIsInstance(payload["implementation_allowed"], bool)
        self.assertIsInstance(payload["reason_codes"], list)
        self.assertIsInstance(payload["delivery"]["required_artifacts"], list)
        return payload

    def assert_route(
        self,
        payload: dict[str, Any],
        *,
        decision: str,
        delivery_status: str,
        implementation_allowed: bool,
        pattern: str,
        engine: str,
        persistence: str,
        reason_codes: list[str],
        required_artifacts: list[str],
    ) -> None:
        delivery = payload["delivery"]
        self.assertEqual(decision, payload["decision"])
        self.assertEqual(delivery_status, delivery["status"])
        self.assertIs(implementation_allowed, payload["implementation_allowed"])
        self.assertEqual(pattern, delivery["pattern"])
        self.assertEqual(engine, delivery["engine"])
        self.assertEqual(persistence, delivery["persistence"])
        self.assertEqual(reason_codes, payload["reason_codes"])
        self.assertEqual(required_artifacts, delivery["required_artifacts"])

    def test_self_test_json_mode_returns_structured_success(self) -> None:
        completed, payload = self.run_json_command(
            [sys.executable, str(SCRIPT), "--self-test", "--format", "json"]
        )
        self.assertEqual(0, completed.returncode)
        self.assertEqual(
            {
                "route_schema_version",
                "tool_version",
                "result",
                "exit_code",
                "checks",
                "failures",
            },
            set(payload),
        )
        self.assertEqual(ROUTE_SCHEMA_VERSION, payload["route_schema_version"])
        self.assertEqual(TOOL_VERSION, payload["tool_version"])
        self.assertEqual("SELF_TEST_PASSED", payload["result"])
        self.assertEqual(0, payload["exit_code"])
        self.assertGreater(payload["checks"], 0)
        self.assertEqual([], payload["failures"])

    def test_invalid_enum_in_json_mode_returns_structured_tool_error(self) -> None:
        completed, payload = self.run_json_command(
            [
                sys.executable,
                str(SCRIPT),
                "--scope",
                "not-a-scope",
                "--format",
                "json",
            ]
        )
        self.assertEqual(2, completed.returncode)
        self.assertEqual(
            {
                "route_schema_version",
                "tool_version",
                "result",
                "exit_code",
                "error",
            },
            set(payload),
        )
        self.assertEqual(ROUTE_SCHEMA_VERSION, payload["route_schema_version"])
        self.assertEqual(TOOL_VERSION, payload["tool_version"])
        self.assertEqual("TOOL_ERROR", payload["result"])
        self.assertEqual(2, payload["exit_code"])
        self.assertIn("invalid choice", payload["error"])

    def test_invalid_intent_count_returns_versioned_tool_error(self) -> None:
        completed, payload = self.run_json_command(
            [
                sys.executable,
                str(SCRIPT),
                "--intent-count",
                "0",
                "--format",
                "json",
            ]
        )
        self.assertEqual(2, completed.returncode)
        self.assertEqual(
            {
                "route_schema_version",
                "tool_version",
                "result",
                "exit_code",
                "error",
            },
            set(payload),
        )
        self.assertEqual(ROUTE_SCHEMA_VERSION, payload["route_schema_version"])
        self.assertEqual(TOOL_VERSION, payload["tool_version"])
        self.assertEqual("TOOL_ERROR", payload["result"])

    def test_ai_flag_alone_does_not_change_delivery_mode(self) -> None:
        without_ai = self.run_router(uses_ai="no")
        with_ai = self.run_router(uses_ai="yes")

        self.assertEqual(without_ai["decision"], with_ai["decision"])
        self.assertEqual(without_ai["implementation_allowed"], with_ai["implementation_allowed"])
        self.assertEqual(without_ai["delivery"], with_ai["delivery"])
        self.assertEqual(without_ai["validation_tracks"], with_ai["validation_tracks"])
        self.assertEqual(without_ai["reason_codes"], with_ai["reason_codes"])

    def test_probabilistic_output_adds_eval_without_changing_delivery_pattern(self) -> None:
        common = {
            "goal": "新增本地摘要行为",
            "change_kind": "behavior-change",
            "has_pm_artifact": "yes",
        }
        deterministic = self.run_router(**common, output_determinism="deterministic")
        probabilistic = self.run_router(**common, output_determinism="probabilistic")

        self.assertEqual(deterministic["delivery"]["pattern"], probabilistic["delivery"]["pattern"])
        self.assertEqual(
            deterministic["validation_tracks"] + ["PROBABILISTIC_EVAL"],
            probabilistic["validation_tracks"],
        )
        self.assertEqual(
            ["BOUNDED_SINGLE_INTENT", "PROBABILISTIC_ACCEPTANCE"],
            probabilistic["reason_codes"],
        )
        self.assertEqual(
            ["compact-spec", "acceptance", "test-map", "eval-plan"],
            probabilistic["delivery"]["required_artifacts"],
        )

    def test_irreversible_or_sensitive_change_cannot_use_direct_patch(self) -> None:
        cases = [
            (
                {"action_effect": "irreversible-or-high-impact"},
                "IRREVERSIBLE_EFFECT",
            ),
            ({"sensitive_high_impact": "yes"}, "SENSITIVE_OR_HIGH_IMPACT"),
        ]
        for overrides, risk_reason in cases:
            with self.subTest(risk_reason=risk_reason):
                payload = self.run_router(**overrides)
                self.assert_route(
                    payload,
                    decision="SELECTED",
                    delivery_status="SELECTED",
                    implementation_allowed=False,
                    pattern="CHANGE_DELTA",
                    engine="OPENSPEC",
                    persistence="CHANGE_DELTA",
                    reason_codes=["BROWNFIELD_BASELINE", risk_reason],
                    required_artifacts=[
                        "change-proposal",
                        "delta-spec",
                        "tasks",
                        "safety-controls",
                        "approval-record",
                        "rollback-or-compensation",
                    ],
                )
                self.assertNotEqual("DIRECT_PATCH", payload["delivery"]["pattern"])
                self.assertIn("SAFETY_CONTROL", payload["validation_tracks"])

    def test_shared_api_selects_contract_first(self) -> None:
        payload = self.run_router(
            goal="调整共享查询 API",
            change_kind="behavior-change",
            contract_surface="shared-api",
            has_pm_artifact="yes",
        )
        self.assert_route(
            payload,
            decision="SELECTED",
            delivery_status="SELECTED",
            implementation_allowed=False,
            pattern="CONTRACT_FIRST",
            engine="OPENSPEC",
            persistence="CHANGE_DELTA",
            reason_codes=["CONTRACT_SURFACE"],
            required_artifacts=[
                "change-proposal", "delta-spec", "design", "tasks",
                "contract", "compatibility-plan", "consumer-tests",
            ],
        )
        self.assertEqual(
            ["DOC_INTEGRITY", "DETERMINISTIC_TEST", "CONTRACT_COMPATIBILITY"],
            payload["validation_tracks"],
        )

    def test_migration_selects_contract_first_and_requires_rollback(self) -> None:
        payload = self.run_router(
            goal="迁移存量数据结构",
            change_kind="behavior-change",
            migration="yes",
            contract_surface="persisted-data-schema",
            scope="cross-module",
            has_pm_artifact="yes",
        )
        self.assert_route(
            payload,
            decision="SELECTED",
            delivery_status="SELECTED",
            implementation_allowed=False,
            pattern="CONTRACT_FIRST",
            engine="OPENSPEC",
            persistence="CHANGE_DELTA",
            reason_codes=["CONTRACT_SURFACE", "MIGRATION_REQUIRED"],
            required_artifacts=[
                "change-proposal", "delta-spec", "design", "tasks",
                "contract", "compatibility-plan", "consumer-tests",
                "migration-plan", "rollback-plan",
            ],
        )

    def test_existing_engine_is_preserved(self) -> None:
        engine_cases = {
            "openspec": (
                "change-delta", "OPENSPEC", "CHANGE_DELTA",
                ["change-proposal", "delta-spec", "tasks"],
            ),
            "spec-kit": (
                "living-spec", "SPEC_KIT", "LIVING_SPEC",
                ["feature-spec", "change-impact", "plan", "tasks"],
            ),
            "project-native": (
                "living-spec", "PROJECT_NATIVE", "LIVING_SPEC",
                ["project-change-spec", "project-plan", "project-tasks"],
            ),
        }
        for existing_engine, (
            existing_persistence,
            expected_engine,
            expected_persistence,
            expected_artifacts,
        ) in engine_cases.items():
            with self.subTest(existing_engine=existing_engine):
                payload = self.run_router(
                    goal="修改存量跨模块行为",
                    change_kind="behavior-change",
                    scope="cross-module",
                    existing_engine=existing_engine,
                    existing_persistence=existing_persistence,
                    has_pm_artifact="yes",
                )
                self.assert_route(
                    payload,
                    decision="SELECTED",
                    delivery_status="SELECTED",
                    implementation_allowed=False,
                    pattern="CHANGE_DELTA",
                    engine=expected_engine,
                    persistence=expected_persistence,
                    reason_codes=[
                        "PROJECT_CONVENTION",
                        "BROWNFIELD_BASELINE",
                        "CROSS_MODULE_CHANGE",
                    ],
                    required_artifacts=expected_artifacts,
                )

    def test_existing_spec_kit_requires_persistence_evidence(self) -> None:
        payload = self.run_router(
            goal="修改 Spec Kit 存量功能",
            change_kind="behavior-change",
            scope="cross-module",
            existing_engine="spec-kit",
            existing_persistence="unknown",
            has_pm_artifact="yes",
        )
        self.assertEqual("NEEDS_EVIDENCE", payload["decision"])
        self.assertFalse(payload["implementation_allowed"])
        self.assertEqual(["existing_persistence"], payload["unresolved_fields"])

    def test_multiple_unrelated_intents_require_split(self) -> None:
        payload = self.run_router(intent_count=2, cohesive="no")
        self.assert_route(
            payload,
            decision="SPLIT_REQUIRED",
            delivery_status="PROVISIONAL",
            implementation_allowed=False,
            pattern="DIRECT_PATCH",
            engine="NONE",
            persistence="NONE",
            reason_codes=["MULTIPLE_UNRELATED_INTENTS", "TRIVIAL_NON_BEHAVIOR_CHANGE"],
            required_artifacts=[],
        )
        self.assertEqual([], payload["unresolved_fields"])

    def test_unknown_critical_field_needs_evidence(self) -> None:
        payload = self.run_router(contract_surface="unknown")
        self.assert_route(
            payload,
            decision="NEEDS_EVIDENCE",
            delivery_status="PROVISIONAL",
            implementation_allowed=False,
            pattern="DIRECT_PATCH",
            engine="NONE",
            persistence="NONE",
            reason_codes=["MISSING_CRITICAL_EVIDENCE", "TRIVIAL_NON_BEHAVIOR_CHANGE"],
            required_artifacts=[],
        )
        self.assertEqual(["contract_surface"], payload["unresolved_fields"])
        self.assertEqual(["补齐关键任务证据"], payload["human_gates"])

    def test_empty_evidence_refs_needs_evidence_and_forbids_implementation(self) -> None:
        payload = self.run_router(evidence_refs=())
        self.assert_route(
            payload,
            decision="NEEDS_EVIDENCE",
            delivery_status="PROVISIONAL",
            implementation_allowed=False,
            pattern="DIRECT_PATCH",
            engine="NONE",
            persistence="NONE",
            reason_codes=["MISSING_CRITICAL_EVIDENCE", "TRIVIAL_NON_BEHAVIOR_CHANGE"],
            required_artifacts=[],
        )
        self.assertEqual(["evidence_refs"], payload["unresolved_fields"])
        self.assertEqual([], payload["evidence_refs"])
        self.assertEqual(["补齐关键任务证据"], payload["human_gates"])

    def test_brownfield_cross_module_without_baseline_is_not_selected(self) -> None:
        payload = self.run_router(
            goal="修改缺少规格基线的跨模块行为",
            change_kind="behavior-change",
            scope="cross-module",
            existing_spec_baseline="no",
            has_pm_artifact="yes",
        )
        self.assert_route(
            payload,
            decision="NEEDS_EVIDENCE",
            delivery_status="PROVISIONAL",
            implementation_allowed=False,
            pattern="CHANGE_DELTA",
            engine="OPENSPEC",
            persistence="CHANGE_DELTA",
            reason_codes=[
                "MISSING_CRITICAL_EVIDENCE",
                "BROWNFIELD_BASELINE",
                "CROSS_MODULE_CHANGE",
            ],
            required_artifacts=["change-proposal", "delta-spec", "tasks"],
        )
        self.assertEqual(["existing_spec_baseline"], payload["unresolved_fields"])
        self.assertNotEqual("SELECTED", payload["decision"])

    def test_review_only_source_preserves_human_gate(self) -> None:
        payload = self.run_router(
            goal="基于评审中 PRD 修改跨模块行为",
            change_kind="behavior-change",
            scope="cross-module",
            source_readiness="review-only",
            has_pm_artifact="yes",
        )
        self.assert_route(
            payload,
            decision="SELECTED",
            delivery_status="SELECTED",
            implementation_allowed=False,
            pattern="CHANGE_DELTA",
            engine="OPENSPEC",
            persistence="CHANGE_DELTA",
            reason_codes=["BROWNFIELD_BASELINE", "CROSS_MODULE_CHANGE"],
            required_artifacts=["change-proposal", "delta-spec", "tasks"],
        )
        self.assertEqual(
            [
                "真实责任方批准规格进入 Implement",
                "来源 PRD/Spec 达到 Design/Plan 就绪",
                "必需规格产物已创建并通过对应质量门",
            ],
            payload["human_gates"],
        )

    def test_probabilistic_eval_and_safety_control_can_stack(self) -> None:
        payload = self.run_router(
            goal="新增会影响用户权益的模型判断",
            change_kind="behavior-change",
            output_determinism="probabilistic",
            sensitive_high_impact="yes",
            has_pm_artifact="yes",
        )
        self.assert_route(
            payload,
            decision="SELECTED",
            delivery_status="SELECTED",
            implementation_allowed=False,
            pattern="CHANGE_DELTA",
            engine="OPENSPEC",
            persistence="CHANGE_DELTA",
            reason_codes=[
                "BROWNFIELD_BASELINE",
                "PROBABILISTIC_ACCEPTANCE",
                "SENSITIVE_OR_HIGH_IMPACT",
            ],
            required_artifacts=[
                "change-proposal",
                "delta-spec",
                "tasks",
                "eval-plan",
                "safety-controls",
                "approval-record",
                "rollback-or-compensation",
            ],
        )
        self.assertEqual(
            [
                "DOC_INTEGRITY",
                "DETERMINISTIC_TEST",
                "PROBABILISTIC_EVAL",
                "SAFETY_CONTROL",
            ],
            payload["validation_tracks"],
        )

    def test_pure_non_behavior_local_change_uses_direct_patch(self) -> None:
        payload = self.run_router()
        self.assert_route(
            payload,
            decision="SELECTED",
            delivery_status="SELECTED",
            implementation_allowed=True,
            pattern="DIRECT_PATCH",
            engine="NONE",
            persistence="NONE",
            reason_codes=["TRIVIAL_NON_BEHAVIOR_CHANGE"],
            required_artifacts=[],
        )
        self.assertEqual(["DETERMINISTIC_TEST"], payload["validation_tracks"])

    def test_direct_patch_without_pm_source_status_remains_implementable(self) -> None:
        payload = self.run_router(
            source_readiness="unknown",
            has_pm_artifact="no",
        )
        self.assert_route(
            payload,
            decision="SELECTED",
            delivery_status="SELECTED",
            implementation_allowed=True,
            pattern="DIRECT_PATCH",
            engine="NONE",
            persistence="NONE",
            reason_codes=["TRIVIAL_NON_BEHAVIOR_CHANGE"],
            required_artifacts=[],
        )
        self.assertEqual([], payload["unresolved_fields"])
        self.assertEqual([], payload["human_gates"])

    def test_local_reversible_single_intent_uses_compact_spec(self) -> None:
        payload = self.run_router(
            goal="新增本地可逆行为",
            change_kind="behavior-change",
            has_pm_artifact="yes",
        )
        self.assert_route(
            payload,
            decision="SELECTED",
            delivery_status="SELECTED",
            implementation_allowed=False,
            pattern="COMPACT_SPEC",
            engine="NATIVE_MARKDOWN",
            persistence="NONE",
            reason_codes=["BOUNDED_SINGLE_INTENT"],
            required_artifacts=["compact-spec", "acceptance", "test-map"],
        )

    def test_compact_spec_without_upstream_pm_artifact_waits_for_artifacts(self) -> None:
        payload = self.run_router(
            goal="修复本地可逆行为",
            change_kind="behavior-change",
            has_pm_artifact="no",
            source_readiness="unknown",
        )
        self.assert_route(
            payload,
            decision="SELECTED",
            delivery_status="SELECTED",
            implementation_allowed=False,
            pattern="COMPACT_SPEC",
            engine="NATIVE_MARKDOWN",
            persistence="NONE",
            reason_codes=["BOUNDED_SINGLE_INTENT"],
            required_artifacts=["compact-spec", "acceptance", "test-map"],
        )
        self.assertEqual([], payload["unresolved_fields"])
        self.assertEqual(
            ["真实责任方批准规格进入 Implement", "必需规格产物已创建并通过对应质量门"],
            payload["human_gates"],
        )

    def test_engine_and_persistence_conflicts_block_implementation(self) -> None:
        for engine, persistence in (
            ("none", "living-spec"),
            ("openspec", "flow-forward"),
        ):
            with self.subTest(engine=engine, persistence=persistence):
                payload = self.run_router(
                    existing_engine=engine,
                    existing_persistence=persistence,
                )
                self.assertEqual("NEEDS_EVIDENCE", payload["decision"])
                self.assertFalse(payload["implementation_allowed"])
                self.assertIn("existing_persistence", payload["unresolved_fields"])
                self.assertIn("CONTRADICTORY_INPUT", payload["reason_codes"])

    def test_shared_contract_requires_brownfield_baseline_even_when_local(self) -> None:
        payload = self.run_router(
            goal="修改公共 API",
            change_kind="behavior-change",
            contract_surface="public-api",
            scope="local",
            existing_spec_baseline="unknown",
            has_pm_artifact="yes",
        )
        self.assertEqual("NEEDS_EVIDENCE", payload["decision"])
        self.assertFalse(payload["implementation_allowed"])
        self.assertEqual(["existing_spec_baseline"], payload["unresolved_fields"])

    def test_read_only_migration_is_contradictory(self) -> None:
        payload = self.run_router(
            goal="迁移持久化结构",
            change_kind="behavior-change",
            contract_surface="persisted-data-schema",
            migration="yes",
            action_effect="read-only",
            has_pm_artifact="yes",
        )
        self.assertEqual("NEEDS_EVIDENCE", payload["decision"])
        self.assertFalse(payload["implementation_allowed"])
        self.assertIn("action_effect", payload["unresolved_fields"])
        self.assertIn("CONTRADICTORY_INPUT", payload["reason_codes"])

    def test_self_referential_and_duplicate_evidence_is_normalized(self) -> None:
        for reference in ("route-output:self", "route-result:self", "route_output:self", "router:self"):
            with self.subTest(reference=reference):
                blocked = self.run_router(evidence_refs=(reference,))
                self.assertEqual("NEEDS_EVIDENCE", blocked["decision"])
                self.assertEqual([], blocked["evidence_refs"])
                self.assertEqual([reference], blocked["rejected_evidence_refs"])
                self.assertFalse(blocked["implementation_allowed"])

        selected = self.run_router(evidence_refs=(" ISSUE-123 ", "ISSUE-123"))
        self.assertEqual("SELECTED", selected["decision"])
        self.assertEqual(["ISSUE-123"], selected["evidence_refs"])

        legitimate = self.run_router(evidence_refs=("ROUTER:123",))
        self.assertEqual("SELECTED", legitimate["decision"])

    def test_untraceable_task_evidence_is_rejected(self) -> None:
        for reference in ("x", "missing/evidence.md"):
            with self.subTest(reference=reference):
                payload = self.run_router(evidence_refs=(reference,))
                self.assertEqual("NEEDS_EVIDENCE", payload["decision"])
                self.assertEqual([reference], payload["rejected_evidence_refs"])

    def test_no_pm_artifact_cannot_claim_source_readiness(self) -> None:
        payload = self.run_router(has_pm_artifact="no", source_readiness="design-plan-ready")
        self.assertEqual("NEEDS_EVIDENCE", payload["decision"])
        self.assertEqual("NOT_APPLICABLE", payload["source_readiness"])
        self.assertIn("source_readiness", payload["unresolved_fields"])
        self.assertIn("CONTRADICTORY_INPUT", payload["reason_codes"])

    def test_single_intent_cannot_be_non_cohesive(self) -> None:
        payload = self.run_router(intent_count=1, cohesive="no")
        self.assertEqual("NEEDS_EVIDENCE", payload["decision"])
        self.assertIn("cohesive", payload["unresolved_fields"])
        self.assertIn("CONTRADICTORY_INPUT", payload["reason_codes"])

    def test_external_reversible_write_adds_safety_and_authorization_gate(self) -> None:
        payload = self.run_router(
            goal="让智能体向 CRM 写入可撤销备注",
            change_kind="behavior-change",
            action_effect="reversible-write",
            has_pm_artifact="yes",
            uses_ai="yes",
        )
        self.assertEqual("COMPACT_SPEC", payload["delivery"]["pattern"])
        self.assertIn("SAFETY_CONTROL", payload["validation_tracks"])
        self.assertIn("EXTERNAL_REVERSIBLE_WRITE", payload["reason_codes"])
        self.assertIn("真实外部写入授权", payload["human_gates"])
        self.assertIn("approval-record", payload["delivery"]["required_artifacts"])
        self.assertFalse(payload["implementation_allowed"])

    def test_required_artifacts_are_derived_from_the_preserved_engine(self) -> None:
        spec_kit = self.run_router(
            goal="修改存量跨模块行为",
            change_kind="behavior-change",
            scope="cross-module",
            existing_engine="spec-kit",
            existing_persistence="living-spec",
            has_pm_artifact="yes",
        )
        self.assertEqual(
            ["feature-spec", "change-impact", "plan", "tasks"],
            spec_kit["delivery"]["required_artifacts"],
        )
        openspec_feature = self.run_router(
            goal="用现有 OpenSpec 交付全新系统能力",
            project_state="greenfield",
            change_kind="behavior-change",
            scope="system",
            existing_engine="openspec",
            existing_persistence="change-delta",
            has_pm_artifact="yes",
        )
        self.assertEqual("FEATURE_FULL", openspec_feature["delivery"]["pattern"])
        self.assertEqual(
            ["change-proposal", "delta-spec", "design", "tasks"],
            openspec_feature["delivery"]["required_artifacts"],
        )
        native_delta = self.run_router(
            goal="用项目 Markdown 约定记录跨模块变更",
            change_kind="behavior-change",
            scope="cross-module",
            existing_engine="native-markdown",
            existing_persistence="none",
            has_pm_artifact="yes",
        )
        self.assertEqual(
            ["change-spec", "acceptance", "tasks"],
            native_delta["delivery"]["required_artifacts"],
        )

    def test_artifact_readiness_is_derived_from_bound_files_and_machine_gate(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            artifacts = {
                "compact-spec": root / "compact-spec.md",
                "acceptance": root / "acceptance.md",
                "test-map": root / "test-map.md",
            }
            for name, path in artifacts.items():
                path.write_text(
                    f"# {name}\n\nVerified task-specific content for ISSUE-123.\n",
                    encoding="utf-8",
                )
            gate = root / "gate.json"
            gate.write_text(
                json.dumps(
                    {
                        "gate_schema_version": "1.0.0",
                        "tool": "sdd-artifact-gate",
                        "result": "PASS_MACHINE_CHECK",
                        "exit_code": 0,
                        "transition_eligible": True,
                        "human_approval_required": False,
                        "artifact_sha256": {
                            name: hashlib.sha256(path.read_bytes()).hexdigest()
                            for name, path in artifacts.items()
                        },
                    }
                ),
                encoding="utf-8",
            )
            payload = self.run_router(
                goal="新增本地确定性行为",
                change_kind="behavior-change",
                has_pm_artifact="yes",
                artifact_refs=tuple(f"{name}={path}" for name, path in artifacts.items()),
                quality_gate_refs=(str(gate),),
            )
        self.assertEqual("VERIFIED", payload["artifact_readiness"])
        self.assertEqual([], payload["readiness_issues"])
        self.assertFalse(payload["implementation_allowed"])
        self.assertIn("真实责任方批准规格进入 Implement", payload["human_gates"])
        self.assertEqual("PASSED", payload["quality_gate_evidence"][0]["result"])
        self.assertEqual(
            ["acceptance", "compact-spec", "test-map"],
            payload["quality_gate_evidence"][0]["covered_artifacts"],
        )

    def test_empty_reused_artifact_and_self_test_gate_cannot_fake_readiness(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            empty = root / "empty.md"
            empty.write_text("", encoding="utf-8")
            gate = root / "self-test.json"
            gate.write_text(
                json.dumps({"result": "SELF_TEST_PASSED", "exit_code": 0}),
                encoding="utf-8",
            )
            payload = self.run_router(
                goal="新增本地确定性行为",
                change_kind="behavior-change",
                has_pm_artifact="yes",
                artifact_refs=(
                    f"compact-spec={empty}",
                    f"acceptance={empty}",
                    f"test-map={empty}",
                ),
                quality_gate_refs=(str(gate),),
            )
        self.assertNotEqual("VERIFIED", payload["artifact_readiness"])
        self.assertEqual(3, len(payload["rejected_artifact_refs"]))
        self.assertEqual("FAILED", payload["quality_gate_evidence"][0]["result"])
        self.assertIn("UNSUPPORTED_GATE_SCHEMA", payload["quality_gate_evidence"][0]["reason_codes"])
        self.assertFalse(payload["implementation_allowed"])

    def test_every_quality_gate_must_pass_with_strict_json_types(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            artifacts = {
                name: root / f"{name}.md"
                for name in ("compact-spec", "acceptance", "test-map")
            }
            for name, path in artifacts.items():
                path.write_text(f"# {name}\n\nComplete evidence for ISSUE-123.\n", encoding="utf-8")
            bindings = {
                name: hashlib.sha256(path.read_bytes()).hexdigest()
                for name, path in artifacts.items()
            }
            base_gate = {
                "gate_schema_version": "1.0.0",
                "tool": "sdd-artifact-gate",
                "result": "PASS_MACHINE_CHECK",
                "exit_code": 0,
                "transition_eligible": True,
                "human_approval_required": False,
                "artifact_sha256": bindings,
            }
            passed = root / "passed.json"
            passed.write_text(json.dumps(base_gate), encoding="utf-8")
            failed = root / "failed.json"
            failed.write_text(json.dumps({**base_gate, "result": "BLOCKED"}), encoding="utf-8")
            mixed = self.run_router(
                goal="新增本地确定性行为",
                change_kind="behavior-change",
                has_pm_artifact="yes",
                artifact_refs=tuple(f"{name}={path}" for name, path in artifacts.items()),
                quality_gate_refs=(str(passed), str(failed)),
            )
            loosely_typed = root / "loosely-typed.json"
            loosely_typed.write_text(
                json.dumps(
                    {
                        **base_gate,
                        "exit_code": False,
                        "transition_eligible": "false",
                        "human_approval_required": True,
                    }
                ),
                encoding="utf-8",
            )
            loose = self.run_router(
                goal="新增本地确定性行为",
                change_kind="behavior-change",
                has_pm_artifact="yes",
                artifact_refs=tuple(f"{name}={path}" for name, path in artifacts.items()),
                quality_gate_refs=(str(loosely_typed),),
            )
        self.assertEqual("INCOMPLETE", mixed["artifact_readiness"])
        self.assertIn("QUALITY_GATE_FAILED", mixed["readiness_issues"])
        self.assertEqual(["PASSED", "FAILED"], [item["result"] for item in mixed["quality_gate_evidence"]])
        self.assertFalse(mixed["implementation_allowed"])
        self.assertEqual("FAILED", loose["quality_gate_evidence"][0]["result"])
        self.assertIn("INVALID_EXIT_CODE", loose["quality_gate_evidence"][0]["reason_codes"])
        self.assertIn("TRANSITION_NOT_ELIGIBLE", loose["quality_gate_evidence"][0]["reason_codes"])
        self.assertIn("HUMAN_APPROVAL_STILL_REQUIRED", loose["quality_gate_evidence"][0]["reason_codes"])
        self.assertFalse(loose["implementation_allowed"])

    def test_unknown_typed_and_missing_windows_evidence_cannot_authorize_direct_patch(self) -> None:
        for reference in ("fake:anything", r"C:\definitely-missing\spec.md"):
            with self.subTest(reference=reference):
                payload = self.run_router(evidence_refs=(reference,))
                self.assertEqual("NEEDS_EVIDENCE", payload["decision"])
                self.assertEqual([reference], payload["rejected_evidence_refs"])
                self.assertFalse(payload["implementation_allowed"])

    def test_external_write_and_probabilistic_acceptance_never_use_direct_patch(self) -> None:
        cases = (
            {"action_effect": "reversible-write"},
            {"output_determinism": "probabilistic"},
        )
        for overrides in cases:
            with self.subTest(overrides=overrides):
                payload = self.run_router(**overrides)
                self.assertNotEqual("DIRECT_PATCH", payload["delivery"]["pattern"])
                self.assertFalse(payload["implementation_allowed"])

    def test_nonexistent_artifacts_cannot_enable_implementation(self) -> None:
        payload = self.run_router(
            goal="新增本地确定性行为",
            change_kind="behavior-change",
            has_pm_artifact="yes",
            artifact_refs=("compact-spec=missing/spec.md",),
            quality_gate_refs=("missing/gate.json",),
        )
        self.assertNotEqual("VERIFIED", payload["artifact_readiness"])
        self.assertTrue(payload["rejected_artifact_refs"])
        self.assertTrue(payload["rejected_quality_gate_refs"])
        self.assertFalse(payload["implementation_allowed"])

    def test_cross_module_behavior_preservation_requires_a_baseline(self) -> None:
        payload = self.run_router(
            goal="跨模块重构并保持现有行为",
            change_kind="no-behavior-change",
            scope="cross-module",
            existing_spec_baseline="no",
            has_pm_artifact="no",
            source_readiness="unknown",
        )
        self.assert_route(
            payload,
            decision="NEEDS_EVIDENCE",
            delivery_status="PROVISIONAL",
            implementation_allowed=False,
            pattern="CHANGE_DELTA",
            engine="OPENSPEC",
            persistence="CHANGE_DELTA",
            reason_codes=[
                "MISSING_CRITICAL_EVIDENCE",
                "BROWNFIELD_BASELINE",
                "CROSS_MODULE_CHANGE",
            ],
            required_artifacts=["change-proposal", "delta-spec", "tasks"],
        )
        self.assertEqual(["existing_spec_baseline"], payload["unresolved_fields"])

    def test_brownfield_cross_module_change_uses_change_delta(self) -> None:
        payload = self.run_router(
            goal="修改存量跨模块行为",
            change_kind="behavior-change",
            scope="cross-module",
            has_pm_artifact="yes",
        )
        self.assert_route(
            payload,
            decision="SELECTED",
            delivery_status="SELECTED",
            implementation_allowed=False,
            pattern="CHANGE_DELTA",
            engine="OPENSPEC",
            persistence="CHANGE_DELTA",
            reason_codes=["BROWNFIELD_BASELINE", "CROSS_MODULE_CHANGE"],
            required_artifacts=["change-proposal", "delta-spec", "tasks"],
        )

    def test_greenfield_system_change_uses_feature_full(self) -> None:
        payload = self.run_router(
            goal="创建全新的任务处理系统",
            project_state="greenfield",
            existing_spec_baseline="no",
            change_kind="behavior-change",
            scope="system",
            has_pm_artifact="yes",
        )
        self.assert_route(
            payload,
            decision="SELECTED",
            delivery_status="SELECTED",
            implementation_allowed=False,
            pattern="FEATURE_FULL",
            engine="SPEC_KIT",
            persistence="FLOW_FORWARD",
            reason_codes=["NEW_SYSTEM"],
            required_artifacts=["feature-spec", "plan", "tasks"],
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)
