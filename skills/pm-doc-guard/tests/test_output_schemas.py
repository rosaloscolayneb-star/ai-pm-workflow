"""Validate every public JSON output shape against the published schemas."""

from __future__ import annotations

import json
import hashlib
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

try:
    from jsonschema import Draft202012Validator, FormatChecker
except ImportError:  # Runtime remains standard-library-only; CI installs dev dependencies.
    Draft202012Validator = None  # type: ignore[assignment]
    FormatChecker = None  # type: ignore[assignment]


SKILL_ROOT = Path(__file__).resolve().parents[1]
LINTER = SKILL_ROOT / "scripts" / "lint_pm_doc.py"
ROUTER = SKILL_ROOT / "scripts" / "recommend_sdd.py"
DEFAULT_CONTRACT = SKILL_ROOT / "references" / "document-contract.json"


@unittest.skipIf(Draft202012Validator is None, "jsonschema is a development dependency")
class OutputSchemaTests(unittest.TestCase):
    def validator(self, name: str) -> Any:
        schema = json.loads((SKILL_ROOT / "references" / name).read_text(encoding="utf-8"))
        Draft202012Validator.check_schema(schema)
        return Draft202012Validator(schema, format_checker=FormatChecker())

    def run_json(self, *args: str) -> dict[str, Any]:
        completed = subprocess.run(
            [sys.executable, *args],
            check=False,
            capture_output=True,
            text=True,
            encoding="utf-8",
            env={**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1"},
        )
        self.assertTrue(completed.stdout.strip(), completed.stderr)
        payload = json.loads(completed.stdout)
        if "exit_code" in payload:
            self.assertEqual(completed.returncode, payload["exit_code"])
        else:
            self.assertEqual(0, completed.returncode)
        return payload

    def test_linter_normal_error_and_self_test_outputs(self) -> None:
        validator = self.validator("lint-result-schema.json")
        with tempfile.TemporaryDirectory() as temp_dir:
            document = Path(temp_dir) / "draft.md"
            document.write_text("", encoding="utf-8")
            custom_document = Path(temp_dir) / "alien.md"
            custom_document.write_text(
                "# Alien brief\n\nA complete custom-contract document.\n",
                encoding="utf-8",
            )
            custom_contract = json.loads(DEFAULT_CONTRACT.read_text(encoding="utf-8"))
            custom_contract["document_types"]["alien"] = {
                "display_name": "Alien brief",
                "detect_terms": ["Alien brief"],
                "sections": [],
            }
            custom_contract_path = Path(temp_dir) / "custom-contract.json"
            custom_contract_path.write_text(json.dumps(custom_contract), encoding="utf-8")
            strict_warning = self.run_json(
                str(LINTER), str(custom_document), "--doc-type", "alien", "--stage", "auto",
                "--contract", str(custom_contract_path), "--strict", "--format", "json",
            )
            ambiguous = self.run_json(
                str(LINTER), str(document), "--stage", "draft", "--format", "json",
            )
            review_gate = self.run_json(
                str(LINTER), str(document), "--doc-type", "prd", "--stage", "review", "--format", "json",
            )
            payloads = [
                self.run_json(str(LINTER), str(document), "--doc-type", "prd", "--stage", "draft", "--format", "json"),
                self.run_json(
                    str(LINTER), str(custom_document), "--doc-type", "alien", "--stage", "auto",
                    "--contract", str(custom_contract_path), "--format", "json",
                ),
                self.run_json(
                    str(LINTER), str(custom_document), "--doc-type", "alien", "--stage", "draft",
                    "--contract", str(custom_contract_path), "--format", "json",
                ),
                self.run_json(str(LINTER), str(Path(temp_dir) / "missing.md"), "--format", "json"),
                self.run_json(str(LINTER), "--self-test", "--format", "json"),
                strict_warning,
                ambiguous,
                review_gate,
            ]
        for payload in payloads:
            validator.validate(payload)
        self.assertTrue(
            {"BLOCKED", "PASS_WITH_WARNINGS", "PASS_MACHINE_CHECK"}.issubset(
                {payload["result"] for payload in payloads}
            ),
            msg=f"observed results: {[payload['result'] for payload in payloads]}",
        )
        self.assertEqual(("PASS_WITH_WARNINGS", 1, True), (strict_warning["result"], strict_warning["exit_code"], strict_warning["strict"]))
        self.assertEqual(("BLOCKED", 2), (ambiguous["result"], ambiguous["exit_code"]))
        self.assertTrue(review_gate["human_approval_required"])
        self.assertFalse(
            validator.is_valid(
                {
                    "schema_version": "1.0", "tool_version": "2.0.0", "contract_version": "2.0.0",
                    "result": "SELF_TEST_PASSED", "exit_code": 2, "checks": 1, "failures": ["boom"],
                }
            )
        )

    def test_router_normal_error_and_self_test_outputs(self) -> None:
        validator = self.validator("sdd-route-schema.json")
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            artifacts: dict[str, Path] = {}
            bindings: dict[str, str] = {}
            for name in ("compact-spec", "acceptance", "test-map"):
                artifact = root / f"{name}.md"
                raw = f"# {name}\n\nIndependent, non-empty SDD artifact for schema validation.\n".encode()
                artifact.write_bytes(raw)
                artifacts[name] = artifact
                bindings[name] = hashlib.sha256(raw).hexdigest()
            gate = root / "artifact-gate.json"
            gate_payload = {
                "gate_schema_version": "1.0.0",
                "tool": "sdd-artifact-gate",
                "result": "PASS_MACHINE_CHECK",
                "exit_code": 0,
                "transition_eligible": True,
                "human_approval_required": False,
                "artifact_sha256": bindings,
            }
            gate.write_text(json.dumps(gate_payload), encoding="utf-8")
            verified = self.run_json(
                str(ROUTER),
                "--goal", "实现局部可回退行为",
                "--cohesive", "yes",
                "--project-state", "brownfield",
                "--existing-engine", "none",
                "--existing-persistence", "none",
                "--existing-spec-baseline", "yes",
                "--change-kind", "behavior-change",
                "--scope", "local",
                "--contract-surface", "none",
                "--migration", "no",
                "--output-determinism", "deterministic",
                "--action-effect", "none",
                "--sensitive-high-impact", "no",
                "--has-pm-artifact", "no",
                "--source-readiness", "unknown",
                "--uses-ai", "no",
                "--evidence-ref", "issue:FEAT-1",
                "--artifact-ref", f"compact-spec={artifacts['compact-spec']}",
                "--artifact-ref", f"acceptance={artifacts['acceptance']}",
                "--artifact-ref", f"test-map={artifacts['test-map']}",
                "--quality-gate-ref", str(gate),
                "--format", "json",
            )
        payloads = [
            self.run_json(
                str(ROUTER),
                "--goal", "修复局部确定性缺陷",
                "--project-state", "brownfield",
                "--change-kind", "no-behavior-change",
                "--scope", "local",
                "--contract-surface", "none",
                "--migration", "no",
                "--output-determinism", "deterministic",
                "--action-effect", "none",
                "--sensitive-high-impact", "no",
                "--has-pm-artifact", "no",
                "--evidence-ref", "issue:BUG-1",
                "--format", "json",
            ),
            self.run_json(str(ROUTER), "--intent-count", "0", "--format", "json"),
            self.run_json(str(ROUTER), "--self-test", "--format", "json"),
            verified,
        ]
        for payload in payloads:
            validator.validate(payload)
        self.assertEqual("VERIFIED", verified["artifact_readiness"])
        self.assertFalse(verified["implementation_allowed"])

        schema = json.loads(
            (SKILL_ROOT / "references" / "sdd-route-schema.json").read_text(encoding="utf-8")
        )
        gate_validator = Draft202012Validator(schema["$defs"]["artifactGateFile"])
        gate_validator.validate(gate_payload)
        self.assertFalse(gate_validator.is_valid({**gate_payload, "untrusted_extra": True}))
