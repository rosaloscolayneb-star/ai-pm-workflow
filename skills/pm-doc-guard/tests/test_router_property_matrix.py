"""Cross-product invariants for SDD routing decisions."""

from __future__ import annotations

import importlib.util
import itertools
import sys
import unittest
from pathlib import Path
from typing import Any


SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "recommend_sdd.py"
SPEC = importlib.util.spec_from_file_location("recommend_sdd_under_test", SCRIPT)
assert SPEC and SPEC.loader
ROUTER = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = ROUTER
SPEC.loader.exec_module(ROUTER)


class RouterPropertyMatrixTests(unittest.TestCase):
    def test_11520_supported_combinations_preserve_route_invariants(self) -> None:
        dimensions = itertools.product(
            ("greenfield", "brownfield", "unknown"),
            ("no-behavior-change", "behavior-change"),
            ("local", "cross-module", "cross-repo", "system", "unknown"),
            ("none", "local-private", "shared-api", "persisted-data-schema"),
            ("no", "yes"),
            ("deterministic", "probabilistic", "mixed"),
            ("none", "reversible-write"),
            ("no", "yes"),
            ("none", "openspec", "spec-kit", "project-native"),
        )
        persistence = {
            "none": "none",
            "openspec": "change-delta",
            "spec-kit": "living-spec",
            "project-native": "living-spec",
        }
        count = 0
        for values in dimensions:
            (
                project_state,
                change_kind,
                scope,
                contract_surface,
                migration,
                output_determinism,
                action_effect,
                sensitive,
                existing_engine,
            ) = values
            result: dict[str, Any] = ROUTER.route_sdd(
                ROUTER.RouteInput(
                    goal="交付一个可独立验收的软件变更",
                    intent_count=1,
                    cohesive="yes",
                    project_state=project_state,
                    existing_engine=existing_engine,
                    existing_persistence=persistence[existing_engine],
                    existing_spec_baseline="yes",
                    change_kind=change_kind,
                    scope=scope,
                    contract_surface=contract_surface,
                    migration=migration,
                    output_determinism=output_determinism,
                    action_effect=action_effect,
                    sensitive_high_impact=sensitive,
                    has_pm_artifact="no",
                    source_readiness="unknown",
                    uses_ai="yes",
                    evidence_refs=("issue:PROPERTY-1",),
                    artifact_refs=(),
                    quality_gate_refs=(),
                )
            )
            count += 1
            for field in (
                "validation_tracks",
                "reason_codes",
                "evidence_refs",
                "unresolved_fields",
                "human_gates",
                "constraints",
            ):
                self.assertEqual(len(result[field]), len(set(result[field])), (values, field))
            if result["decision"] != "SELECTED":
                self.assertEqual(result["delivery"]["status"], "PROVISIONAL", values)
                self.assertFalse(result["implementation_allowed"], values)
            if result["implementation_allowed"]:
                self.assertEqual(result["decision"], "SELECTED", values)
                self.assertFalse(result["human_gates"], values)
                self.assertIn(result["artifact_readiness"], {"NOT_APPLICABLE", "VERIFIED"}, values)
                self.assertEqual(result["delivery"]["pattern"], "DIRECT_PATCH", values)
            if output_determinism in {"probabilistic", "mixed"}:
                self.assertIn("PROBABILISTIC_EVAL", result["validation_tracks"], values)
            if sensitive == "yes":
                self.assertIn("SAFETY_CONTROL", result["validation_tracks"], values)
                self.assertFalse(result["implementation_allowed"], values)
            if action_effect == "reversible-write":
                self.assertIn("SAFETY_CONTROL", result["validation_tracks"], values)
                self.assertFalse(result["implementation_allowed"], values)
            if migration == "yes" or contract_surface in {"shared-api", "persisted-data-schema"}:
                self.assertEqual(result["delivery"]["pattern"], "CONTRACT_FIRST", values)
            if result["delivery"]["pattern"] != "DIRECT_PATCH":
                self.assertTrue(result["delivery"]["required_artifacts"], values)
                self.assertFalse(result["implementation_allowed"], values)
            else:
                self.assertEqual(change_kind, "no-behavior-change", values)
                self.assertEqual(scope, "local", values)
                self.assertEqual(output_determinism, "deterministic", values)
                self.assertIn(action_effect, {"none"}, values)
                self.assertEqual(sensitive, "no", values)
                self.assertFalse(result["delivery"]["required_artifacts"], values)
        self.assertEqual(count, 11_520)
