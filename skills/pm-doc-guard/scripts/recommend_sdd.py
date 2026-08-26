#!/usr/bin/env python3
"""Evidence-based SDD routing for AI product and software delivery tasks."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any


ROUTE_SCHEMA_VERSION = "2.1.0"
TOOL_VERSION = "2.1.0"
VERIFIED_AT = "2026-08-06"
ARTIFACT_GATE_SCHEMA_VERSION = "1.0.0"
ARTIFACT_EXTENSIONS = {".md", ".markdown", ".json", ".yaml", ".yml", ".toml", ".txt"}
PATH_EVIDENCE_KINDS = {"path", "file", "prd", "spec"}
TOKEN_EVIDENCE_KINDS = {"issue", "ticket", "decision", "adr", "commit", "pr", "user", "router"}


@dataclass(frozen=True)
class RouteInput:
    goal: str
    intent_count: int
    cohesive: str
    project_state: str
    existing_engine: str
    existing_persistence: str
    existing_spec_baseline: str
    change_kind: str
    scope: str
    contract_surface: str
    migration: str
    output_determinism: str
    action_effect: str
    sensitive_high_impact: str
    has_pm_artifact: str
    source_readiness: str
    uses_ai: str
    evidence_refs: tuple[str, ...]
    artifact_refs: tuple[str, ...]
    quality_gate_refs: tuple[str, ...]


def unique(values: list[str]) -> list[str]:
    return list(dict.fromkeys(values))


def local_path(reference: str, *, allow_directory: bool = False) -> Path | None:
    candidate = reference.strip().strip("<>")
    if candidate.lower().startswith("path:"):
        candidate = candidate[5:].strip()
    path = Path(candidate.replace("\\", "/"))
    exists = path.is_file() or (allow_directory and path.is_dir())
    return path.resolve() if exists else None


def local_file(reference: str) -> Path | None:
    return local_path(reference)


def normalize_task_evidence(references: tuple[str, ...]) -> tuple[list[str], list[str]]:
    accepted: list[str] = []
    rejected: list[str] = []
    for raw in references:
        reference = raw.strip()
        if not reference or reference in accepted or reference in rejected:
            continue
        normalized = re.sub(r"[_ ]+", "-", reference.casefold())
        self_reference = bool(
            re.match(r"^(?:route-result|route-output|router-output)(?:\s*[:#=/.-]|$)", normalized)
            or re.match(r"^self(?:\s*[:#=/.-]|$)", normalized)
            or re.search(r"本次路由|路由输出|本结果自证", reference)
            or re.match(r"^router\s*:\s*(?:self|this|current)(?:\b|$)", reference, re.I)
        )
        if self_reference or len(reference) < 4:
            rejected.append(reference)
            continue
        if re.match(r"^[A-Za-z]:[\\/]", reference):
            (accepted if local_path(reference, allow_directory=True) else rejected).append(reference)
            continue
        if re.match(r"https?://[^\s]+$", reference, re.I):
            accepted.append(reference)
            continue
        typed = re.match(r"^([A-Za-z][A-Za-z0-9_-]*)\s*:\s*(.+)$", reference)
        if typed:
            kind, value = typed.group(1).casefold(), typed.group(2).strip()
            if len(value) < 3:
                rejected.append(reference)
            elif kind in PATH_EVIDENCE_KINDS:
                (accepted if local_file(value) else rejected).append(reference)
            elif kind == "repo":
                (accepted if local_path(value, allow_directory=True) else rejected).append(reference)
            elif kind in TOKEN_EVIDENCE_KINDS and re.fullmatch(
                r"[A-Za-z0-9][A-Za-z0-9_.#/-]{2,199}", value
            ):
                accepted.append(reference)
            else:
                rejected.append(reference)
            continue
        if re.fullmatch(r"[A-Z][A-Z0-9_]{1,15}-[A-Z0-9][A-Z0-9_.-]+", reference, re.I):
            accepted.append(reference)
            continue
        if re.search(r"[\\/]|\.(?:md|markdown|json|ya?ml|toml|txt)$", reference, re.I):
            (accepted if local_file(reference) else rejected).append(reference)
            continue
        rejected.append(reference)
    return accepted, rejected


def parse_artifact_refs(
    references: tuple[str, ...],
) -> tuple[dict[str, str], dict[str, dict[str, Any]], list[str]]:
    accepted: dict[str, str] = {}
    integrity: dict[str, dict[str, Any]] = {}
    rejected: list[str] = []
    claimed_paths: dict[str, str] = {}
    for raw in references:
        reference = raw.strip()
        match = re.match(r"^([a-z0-9]+(?:-[a-z0-9]+)*)\s*=\s*(.+)$", reference, re.I)
        if not match:
            if reference and reference not in rejected:
                rejected.append(reference)
            continue
        name, value = match.group(1).casefold(), match.group(2).strip()
        path = local_file(value)
        if path is None or path.suffix.casefold() not in ARTIFACT_EXTENSIONS:
            rejected.append(reference)
            continue
        resolved = str(path)
        if name in accepted or (resolved in claimed_paths and claimed_paths[resolved] != name):
            rejected.append(reference)
            continue
        try:
            raw_bytes = path.read_bytes()
            text = raw_bytes.decode("utf-8-sig")
        except (OSError, UnicodeError):
            rejected.append(reference)
            continue
        if len(raw_bytes) < 32 or not text.strip():
            rejected.append(reference)
            continue
        claimed_paths[resolved] = name
        accepted[name] = resolved
        integrity[name] = {
            "path": resolved,
            "sha256": hashlib.sha256(raw_bytes).hexdigest(),
            "bytes": len(raw_bytes),
            "format": path.suffix.casefold().lstrip("."),
        }
    return accepted, integrity, unique(rejected)


def inspect_quality_gates(
    references: tuple[str, ...],
    artifact_integrity: dict[str, dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[str]]:
    evidence: list[dict[str, Any]] = []
    rejected: list[str] = []
    seen: set[str] = set()
    for raw in references:
        reference = raw.strip()
        path = local_file(reference)
        if path is None or str(path) in seen:
            if reference and reference not in rejected:
                rejected.append(reference)
            continue
        seen.add(str(path))
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError):
            rejected.append(reference)
            continue
        reasons: list[str] = []
        covered: list[str] = []
        if not isinstance(payload, dict):
            payload = {}
            reasons.append("INVALID_GATE_OBJECT")
        if payload.get("gate_schema_version") != ARTIFACT_GATE_SCHEMA_VERSION:
            reasons.append("UNSUPPORTED_GATE_SCHEMA")
        if payload.get("tool") != "sdd-artifact-gate":
            reasons.append("UNTRUSTED_GATE_PRODUCER")
        if payload.get("result") != "PASS_MACHINE_CHECK":
            reasons.append("GATE_RESULT_NOT_PASSED")
        exit_code = payload.get("exit_code")
        if type(exit_code) is not int or exit_code != 0:
            reasons.append("INVALID_EXIT_CODE")
        if payload.get("transition_eligible") is not True:
            reasons.append("TRANSITION_NOT_ELIGIBLE")
        if payload.get("human_approval_required") is not False:
            reasons.append("HUMAN_APPROVAL_STILL_REQUIRED")
        bindings = payload.get("artifact_sha256")
        if not isinstance(bindings, dict) or not bindings:
            reasons.append("MISSING_ARTIFACT_BINDINGS")
        else:
            for name, declared_hash in bindings.items():
                actual = artifact_integrity.get(name)
                if actual is None:
                    reasons.append(f"UNKNOWN_ARTIFACT:{name}")
                elif not isinstance(declared_hash, str) or not re.fullmatch(
                    r"[0-9a-fA-F]{64}", declared_hash
                ):
                    reasons.append(f"INVALID_ARTIFACT_HASH:{name}")
                elif declared_hash.casefold() != actual["sha256"]:
                    reasons.append(f"ARTIFACT_HASH_MISMATCH:{name}")
                else:
                    covered.append(name)
        passed = not reasons
        evidence.append(
            {
                "path": str(path),
                "result": "PASSED" if passed else "FAILED",
                "gate_schema_version": payload.get("gate_schema_version"),
                "tool": payload.get("tool"),
                "declared_result": payload.get("result"),
                "exit_code_valid": type(exit_code) is int and exit_code == 0,
                "transition_eligible": payload.get("transition_eligible") is True,
                "human_approval_required": payload.get("human_approval_required") is not False,
                "covered_artifacts": sorted(covered),
                "reason_codes": unique(reasons),
            }
        )
    return evidence, unique(rejected)


def workflow_artifacts(delivery: str, engine: str, migration: str) -> list[str]:
    if delivery == "DIRECT_PATCH":
        return []
    profiles = {
        "NATIVE_MARKDOWN": {
            "COMPACT_SPEC": ["compact-spec", "acceptance", "test-map"],
            "CHANGE_DELTA": ["change-spec", "acceptance", "tasks"],
            "FEATURE_FULL": ["feature-spec", "plan", "tasks"],
            "CONTRACT_FIRST": ["contract", "compatibility-plan", "consumer-tests", "tasks"],
        },
        "OPENSPEC": {
            "COMPACT_SPEC": ["change-proposal", "delta-spec", "tasks"],
            "CHANGE_DELTA": ["change-proposal", "delta-spec", "tasks"],
            "FEATURE_FULL": ["change-proposal", "delta-spec", "design", "tasks"],
            "CONTRACT_FIRST": [
                "change-proposal", "delta-spec", "design", "tasks",
                "contract", "compatibility-plan", "consumer-tests",
            ],
        },
        "SPEC_KIT": {
            "COMPACT_SPEC": ["feature-spec", "plan", "tasks"],
            "CHANGE_DELTA": ["feature-spec", "change-impact", "plan", "tasks"],
            "FEATURE_FULL": ["feature-spec", "plan", "tasks"],
            "CONTRACT_FIRST": [
                "feature-spec", "plan", "tasks", "contract", "compatibility-plan", "consumer-tests",
            ],
        },
        "PROJECT_NATIVE": {
            "COMPACT_SPEC": ["project-spec", "project-plan", "project-tasks"],
            "CHANGE_DELTA": ["project-change-spec", "project-plan", "project-tasks"],
            "FEATURE_FULL": ["project-spec", "project-plan", "project-tasks"],
            "CONTRACT_FIRST": [
                "project-spec", "project-plan", "project-tasks",
                "contract", "compatibility-plan", "consumer-tests",
            ],
        },
    }
    artifacts = list(profiles[engine][delivery])
    if migration == "yes":
        artifacts.extend(["migration-plan", "rollback-plan"])
    return unique(artifacts)


def route_sdd(data: RouteInput) -> dict[str, Any]:
    unresolved: list[str] = []
    contradictions: list[str] = []
    evidence_refs, rejected_evidence_refs = normalize_task_evidence(data.evidence_refs)
    artifact_evidence, artifact_integrity, rejected_artifact_refs = parse_artifact_refs(
        data.artifact_refs
    )
    shared_contract = data.contract_surface in {
        "shared-api",
        "public-api",
        "event-contract",
        "persisted-data-schema",
    }
    high_risk = (
        data.action_effect == "irreversible-or-high-impact"
        or data.sensitive_high_impact == "yes"
    )
    external_write = data.action_effect in {"reversible-write", "irreversible-or-high-impact"}
    safety_required = external_write or data.sensitive_high_impact == "yes"
    probabilistic = data.output_determinism in {"probabilistic", "mixed"}
    if not data.goal.strip():
        unresolved.append("goal")
    critical = {
        "cohesive": data.cohesive,
        "project_state": data.project_state,
        "change_kind": data.change_kind,
        "scope": data.scope,
        "contract_surface": data.contract_surface,
        "migration": data.migration,
        "output_determinism": data.output_determinism,
        "action_effect": data.action_effect,
        "sensitive_high_impact": data.sensitive_high_impact,
    }
    unresolved.extend(name for name, value in critical.items() if value == "unknown")
    if data.existing_engine == "unknown":
        unresolved.append("existing_engine")
    if not evidence_refs or rejected_evidence_refs:
        unresolved.append("evidence_refs")
    if data.intent_count == 1 and data.cohesive == "no":
        unresolved.append("cohesive")
        contradictions.append("intent_count/cohesive")
    if data.has_pm_artifact == "no" and data.source_readiness != "unknown":
        unresolved.append("source_readiness")
        contradictions.append("has_pm_artifact/source_readiness")
    if (
        data.project_state == "brownfield"
        and (
            data.scope in {"cross-module", "cross-repo", "system"}
            or shared_contract
            or data.migration == "yes"
            or high_risk
        )
        and data.existing_spec_baseline != "yes"
    ):
        unresolved.append("existing_spec_baseline")
    if (
        data.change_kind == "behavior-change"
        and data.has_pm_artifact == "yes"
        and data.source_readiness == "unknown"
    ):
        unresolved.append("source_readiness")
    direct_candidate = (
        data.change_kind == "no-behavior-change"
        and data.scope == "local"
        and data.action_effect in {"none", "read-only"}
        and data.sensitive_high_impact == "no"
        and not probabilistic
    )
    if (
        data.existing_engine in {"spec-kit", "project-native"}
        and data.existing_persistence == "unknown"
        and not direct_candidate
    ):
        unresolved.append("existing_persistence")

    persistence_compatibility = {
        "none": {"none", "unknown"},
        "native-markdown": {"none", "living-spec", "unknown"},
        "openspec": {"none", "change-delta", "unknown"},
        "spec-kit": {"none", "flow-forward", "living-spec", "flow-back", "unknown"},
        "project-native": {"none", "change-delta", "flow-forward", "living-spec", "flow-back", "unknown"},
        "unknown": {"none", "change-delta", "flow-forward", "living-spec", "flow-back", "unknown"},
    }
    if data.existing_persistence not in persistence_compatibility[data.existing_engine]:
        unresolved.append("existing_persistence")
        contradictions.append("existing_engine/existing_persistence")
    if data.migration == "yes" and data.action_effect == "read-only":
        unresolved.append("action_effect")
        contradictions.append("migration/action_effect")

    split_required = data.intent_count > 1 and data.cohesive == "no"
    if unresolved:
        decision = "NEEDS_EVIDENCE"
    elif split_required:
        decision = "SPLIT_REQUIRED"
    else:
        decision = "SELECTED"

    reasons: list[str] = []
    if data.existing_engine not in {"none", "unknown"}:
        reasons.append("PROJECT_CONVENTION")
    if split_required:
        reasons.append("MULTIPLE_UNRELATED_INTENTS")
    if unresolved:
        reasons.append("MISSING_CRITICAL_EVIDENCE")
    if contradictions:
        reasons.append("CONTRADICTORY_INPUT")
    if rejected_evidence_refs:
        reasons.append("INVALID_EVIDENCE")

    if shared_contract or data.migration == "yes":
        delivery = "CONTRACT_FIRST"
        reasons.append("CONTRACT_SURFACE")
        if data.migration == "yes":
            reasons.append("MIGRATION_REQUIRED")
    elif direct_candidate:
        delivery = "DIRECT_PATCH"
        reasons.append("TRIVIAL_NON_BEHAVIOR_CHANGE")
    elif (
        data.scope == "local"
        and data.intent_count == 1
        and data.cohesive == "yes"
        and data.action_effect in {"none", "read-only", "reversible-write"}
        and not high_risk
    ):
        delivery = "COMPACT_SPEC"
        reasons.append("BOUNDED_SINGLE_INTENT")
    elif data.project_state == "brownfield":
        delivery = "CHANGE_DELTA"
        reasons.append("BROWNFIELD_BASELINE")
        if data.scope == "cross-module":
            reasons.append("CROSS_MODULE_CHANGE")
        if data.scope == "cross-repo":
            reasons.append("CROSS_REPO_CHANGE")
    else:
        delivery = "FEATURE_FULL"
        reasons.append("NEW_SYSTEM")

    if probabilistic:
        reasons.append("PROBABILISTIC_ACCEPTANCE")
    if data.action_effect == "irreversible-or-high-impact":
        reasons.append("IRREVERSIBLE_EFFECT")
    elif data.action_effect == "reversible-write":
        reasons.append("EXTERNAL_REVERSIBLE_WRITE")
    if data.sensitive_high_impact == "yes":
        reasons.append("SENSITIVE_OR_HIGH_IMPACT")

    if data.existing_engine not in {"none", "unknown"}:
        engine = {
            "native-markdown": "NATIVE_MARKDOWN",
            "openspec": "OPENSPEC",
            "spec-kit": "SPEC_KIT",
            "project-native": "PROJECT_NATIVE",
        }[data.existing_engine]
    elif delivery == "DIRECT_PATCH":
        engine = "NONE"
    elif delivery == "COMPACT_SPEC":
        engine = "NATIVE_MARKDOWN"
    elif delivery == "CHANGE_DELTA":
        engine = "OPENSPEC"
    elif delivery == "FEATURE_FULL":
        engine = "SPEC_KIT"
    elif data.project_state == "brownfield":
        engine = "OPENSPEC"
    elif data.project_state == "greenfield":
        engine = "SPEC_KIT"
    else:
        engine = "NATIVE_MARKDOWN"

    if data.existing_persistence not in {"none", "unknown"}:
        persistence = data.existing_persistence.upper().replace("-", "_")
    elif delivery == "DIRECT_PATCH":
        persistence = "NONE"
    elif engine == "OPENSPEC":
        persistence = "CHANGE_DELTA"
    elif engine == "SPEC_KIT":
        persistence = "FLOW_FORWARD" if data.project_state == "greenfield" else "LIVING_SPEC"
    elif engine == "PROJECT_NATIVE":
        persistence = "LIVING_SPEC"
    else:
        persistence = "NONE"

    validation = ["DETERMINISTIC_TEST"]
    if data.has_pm_artifact == "yes" or delivery != "DIRECT_PATCH":
        validation.insert(0, "DOC_INTEGRITY")
    if shared_contract or data.migration == "yes":
        validation.append("CONTRACT_COMPATIBILITY")
    if probabilistic:
        validation.append("PROBABILISTIC_EVAL")
    if safety_required:
        validation.append("SAFETY_CONTROL")

    artifacts = workflow_artifacts(delivery, engine, data.migration)
    if probabilistic:
        artifacts.append("eval-plan")
    if safety_required:
        artifacts.extend(["safety-controls", "approval-record", "rollback-or-compensation"])
    artifacts = unique(artifacts)
    quality_gate_evidence, rejected_quality_gate_refs = inspect_quality_gates(
        data.quality_gate_refs,
        artifact_integrity,
    )

    readiness_issues: list[str] = []
    if not artifacts:
        artifact_readiness = "NOT_APPLICABLE"
    else:
        missing_artifacts = [name for name in artifacts if name not in artifact_evidence]
        unexpected_artifacts = [name for name in artifact_evidence if name not in artifacts]
        covered_artifacts = {
            name
            for item in quality_gate_evidence
            if item["result"] == "PASSED"
            for name in item["covered_artifacts"]
        }
        all_gates_passed = bool(quality_gate_evidence) and all(
            item["result"] == "PASSED" for item in quality_gate_evidence
        )
        readiness_issues.extend(f"MISSING_ARTIFACT:{name}" for name in missing_artifacts)
        readiness_issues.extend(f"UNEXPECTED_ARTIFACT:{name}" for name in unexpected_artifacts)
        if rejected_artifact_refs:
            readiness_issues.append("INVALID_ARTIFACT_REFERENCE")
        if rejected_quality_gate_refs:
            readiness_issues.append("INVALID_QUALITY_GATE_REFERENCE")
        if not quality_gate_evidence:
            readiness_issues.append("QUALITY_GATE_NOT_PASSED")
        elif not all_gates_passed:
            readiness_issues.append("QUALITY_GATE_FAILED")
        readiness_issues.extend(
            f"QUALITY_GATE_COVERAGE_MISSING:{name}"
            for name in artifacts
            if name not in covered_artifacts
        )
        artifact_readiness = "VERIFIED" if not readiness_issues else (
            "NOT_READY" if not artifact_evidence and not quality_gate_evidence else "INCOMPLETE"
        )

    human_gates: list[str] = []
    if unresolved:
        human_gates.append("补齐关键任务证据")
    if external_write:
        human_gates.append("真实外部写入授权")
    if high_risk:
        human_gates.append("安全或合规批准")
    if delivery != "DIRECT_PATCH":
        human_gates.append("真实责任方批准规格进入 Implement")
    if (
        data.has_pm_artifact == "yes"
        and data.source_readiness != "design-plan-ready"
        and delivery != "DIRECT_PATCH"
    ):
        human_gates.append("来源 PRD/Spec 达到 Design/Plan 就绪")
    if artifacts and artifact_readiness != "VERIFIED":
        human_gates.append("必需规格产物已创建并通过对应质量门")

    if decision == "SPLIT_REQUIRED":
        next_action = "先拆分为可独立发布、独立验收的单一意图，再分别路由。"
    elif decision == "NEEDS_EVIDENCE":
        next_action = "只做只读发现并补齐关键字段；不得初始化框架或进入 Implement。"
    elif human_gates:
        next_action = "按推荐产物准备评审输入，完成列出的人工门禁后再进入实施。"
    else:
        next_action = "沿项目既有约定创建最小必要产物，并执行全部验证轨道。"

    return {
        "route_schema_version": ROUTE_SCHEMA_VERSION,
        "tool_version": TOOL_VERSION,
        "verified_at": VERIFIED_AT,
        "decision": decision,
        "goal": data.goal,
        "source_readiness": (
            "NOT_APPLICABLE"
            if data.has_pm_artifact == "no"
            else data.source_readiness.upper().replace("-", "_")
        ),
        "input_summary": {
            "intent_count": data.intent_count,
            "cohesive": data.cohesive,
            "project_state": data.project_state,
            "existing_engine": data.existing_engine,
            "existing_persistence": data.existing_persistence,
            "existing_spec_baseline": data.existing_spec_baseline,
            "change_kind": data.change_kind,
            "scope": data.scope,
            "contract_surface": data.contract_surface,
            "migration": data.migration,
            "output_determinism": data.output_determinism,
            "action_effect": data.action_effect,
            "sensitive_high_impact": data.sensitive_high_impact,
            "has_pm_artifact": data.has_pm_artifact,
            "source_readiness": data.source_readiness,
            "uses_ai": data.uses_ai,
        },
        "delivery": {
            "status": "SELECTED" if decision == "SELECTED" else "PROVISIONAL",
            "pattern": delivery,
            "engine": engine,
            "persistence": persistence,
            "required_artifacts": artifacts,
        },
        "validation_tracks": validation,
        "reason_codes": list(dict.fromkeys(reasons)),
        "evidence_refs": evidence_refs,
        "rejected_evidence_refs": rejected_evidence_refs,
        "artifact_readiness": artifact_readiness,
        "artifact_evidence": artifact_evidence,
        "artifact_integrity": artifact_integrity,
        "quality_gate_evidence": quality_gate_evidence,
        "rejected_artifact_refs": rejected_artifact_refs,
        "rejected_quality_gate_refs": rejected_quality_gate_refs,
        "readiness_issues": unique(readiness_issues),
        "unresolved_fields": sorted(set(unresolved)),
        "human_gates": human_gates,
        "implementation_allowed": bool(
            decision == "SELECTED"
            and delivery == "DIRECT_PATCH"
            and not artifacts
            and not data.artifact_refs
            and not data.quality_gate_refs
            and not safety_required
        ),
        "next_action": next_action,
        "constraints": [
            "项目既有 SDD 约定优先；默认推荐不得自动切换或安装工具。",
            "AI 标签不决定交付模式；仅概率性验收增加 PROBABILISTIC_EVAL。",
            "非直接补丁必须提供逐项独立、非空的本地 artifact_ref 与绑定内容哈希的质量门 JSON。",
            "真实外部写入、不可逆动作或敏感场景只能形成安全交接，不由路由器授予实施权限。",
            "VERIFIED 只证明文件完整性和哈希绑定；机器路由不证明内容真实、技术可行、评审或实施授权。",
        ],
    }


class RouteArgumentParser(argparse.ArgumentParser):
    def error(self, message: str) -> None:
        raise ValueError(message)


def build_parser() -> argparse.ArgumentParser:
    parser = RouteArgumentParser(description="Recommend an evidence-based SDD route.")
    parser.add_argument("--goal", default="")
    parser.add_argument("--intent-count", type=int, default=1)
    parser.add_argument("--cohesive", choices=("yes", "no", "unknown"), default="unknown")
    parser.add_argument("--project-state", choices=("greenfield", "brownfield", "unknown"), default="unknown")
    parser.add_argument(
        "--existing-engine",
        choices=("none", "native-markdown", "openspec", "spec-kit", "project-native", "unknown"),
        default="unknown",
    )
    parser.add_argument(
        "--existing-persistence",
        choices=("none", "change-delta", "flow-forward", "living-spec", "flow-back", "unknown"),
        default="unknown",
    )
    parser.add_argument("--existing-spec-baseline", choices=("yes", "no", "unknown"), default="unknown")
    parser.add_argument("--change-kind", choices=("no-behavior-change", "behavior-change", "unknown"), default="unknown")
    parser.add_argument("--scope", choices=("local", "cross-module", "cross-repo", "system", "unknown"), default="unknown")
    parser.add_argument(
        "--contract-surface",
        choices=("none", "local-private", "shared-api", "public-api", "event-contract", "persisted-data-schema", "unknown"),
        default="unknown",
    )
    parser.add_argument("--migration", choices=("yes", "no", "unknown"), default="unknown")
    parser.add_argument("--output-determinism", choices=("deterministic", "probabilistic", "mixed", "unknown"), default="unknown")
    parser.add_argument("--action-effect", choices=("none", "read-only", "reversible-write", "irreversible-or-high-impact", "unknown"), default="unknown")
    parser.add_argument("--sensitive-high-impact", choices=("yes", "no", "unknown"), default="unknown")
    parser.add_argument("--has-pm-artifact", choices=("yes", "no"), default="yes")
    parser.add_argument("--source-readiness", choices=("review-only", "design-plan-ready", "unknown"), default="unknown")
    parser.add_argument("--uses-ai", choices=("yes", "no", "unknown"), default="unknown")
    parser.add_argument("--evidence-ref", action="append", default=[])
    parser.add_argument("--artifact-ref", action="append", default=[])
    parser.add_argument("--quality-gate-ref", action="append", default=[])
    parser.add_argument("--format", choices=("json", "text"), default="text")
    parser.add_argument("--self-test", action="store_true")
    return parser


def input_from_args(args: argparse.Namespace) -> RouteInput:
    if args.intent_count < 1:
        raise ValueError("intent-count must be at least 1")
    return RouteInput(
        goal=args.goal,
        intent_count=args.intent_count,
        cohesive=args.cohesive,
        project_state=args.project_state,
        existing_engine=args.existing_engine,
        existing_persistence=args.existing_persistence,
        existing_spec_baseline=args.existing_spec_baseline,
        change_kind=args.change_kind,
        scope=args.scope,
        contract_surface=args.contract_surface,
        migration=args.migration,
        output_determinism=args.output_determinism,
        action_effect=args.action_effect,
        sensitive_high_impact=args.sensitive_high_impact,
        has_pm_artifact=args.has_pm_artifact,
        source_readiness=args.source_readiness,
        uses_ai=args.uses_ai,
        evidence_refs=tuple(args.evidence_ref),
        artifact_refs=tuple(args.artifact_ref),
        quality_gate_refs=tuple(args.quality_gate_ref),
    )


def run_self_test(json_output: bool = False) -> int:
    base = dict(
        goal="修复现有页面中的静态错字",
        intent_count=1,
        cohesive="yes",
        project_state="brownfield",
        existing_engine="none",
        existing_persistence="none",
        existing_spec_baseline="yes",
        change_kind="no-behavior-change",
        scope="local",
        contract_surface="none",
        migration="no",
        output_determinism="deterministic",
        action_effect="none",
        sensitive_high_impact="no",
        has_pm_artifact="no",
        source_readiness="unknown",
        uses_ai="no",
        evidence_refs=("user:confirmed-task",),
        artifact_refs=(),
        quality_gate_refs=(),
    )
    checks: list[bool] = []
    direct = route_sdd(RouteInput(**base))
    checks.append(direct["delivery"]["pattern"] == "DIRECT_PATCH")
    ai_only = route_sdd(RouteInput(**{**base, "uses_ai": "yes"}))
    checks.append(ai_only["delivery"] == direct["delivery"])
    probabilistic = route_sdd(RouteInput(**{**base, "output_determinism": "probabilistic"}))
    checks.append(
        probabilistic["delivery"]["pattern"] == "COMPACT_SPEC"
        and "PROBABILISTIC_EVAL" in probabilistic["validation_tracks"]
        and not probabilistic["implementation_allowed"]
    )
    risky = route_sdd(RouteInput(**{**base, "action_effect": "irreversible-or-high-impact"}))
    checks.append(risky["delivery"]["pattern"] != "DIRECT_PATCH" and "SAFETY_CONTROL" in risky["validation_tracks"])
    contract = route_sdd(RouteInput(**{**base, "contract_surface": "public-api", "change_kind": "behavior-change"}))
    checks.append(contract["delivery"]["pattern"] == "CONTRACT_FIRST" and "CONTRACT_COMPATIBILITY" in contract["validation_tracks"])
    existing = route_sdd(RouteInput(**{**base, "existing_engine": "spec-kit", "change_kind": "behavior-change", "scope": "cross-module"}))
    checks.append(existing["delivery"]["engine"] == "SPEC_KIT")
    split = route_sdd(RouteInput(**{**base, "intent_count": 2, "cohesive": "no"}))
    checks.append(split["decision"] == "SPLIT_REQUIRED")
    unknown = route_sdd(RouteInput(**{**base, "contract_surface": "unknown"}))
    checks.append(unknown["decision"] == "NEEDS_EVIDENCE")
    mixed = route_sdd(RouteInput(**{**base, "output_determinism": "mixed", "sensitive_high_impact": "yes"}))
    checks.append({"PROBABILISTIC_EVAL", "SAFETY_CONTROL"}.issubset(mixed["validation_tracks"]))
    review_only = route_sdd(
        RouteInput(
            **{
                **base,
                "change_kind": "behavior-change",
                "scope": "cross-module",
                "has_pm_artifact": "yes",
                "source_readiness": "review-only",
            }
        )
    )
    checks.append("来源 PRD/Spec 达到 Design/Plan 就绪" in review_only["human_gates"])
    fake_evidence = route_sdd(RouteInput(**{**base, "evidence_refs": ("fake:anything",)}))
    checks.append(fake_evidence["decision"] == "NEEDS_EVIDENCE")
    reversible = route_sdd(RouteInput(**{**base, "action_effect": "reversible-write"}))
    checks.append(
        reversible["delivery"]["pattern"] != "DIRECT_PATCH"
        and not reversible["implementation_allowed"]
    )
    if all(checks):
        if json_output:
            print(
                json.dumps(
                    {
                        "route_schema_version": ROUTE_SCHEMA_VERSION,
                        "tool_version": TOOL_VERSION,
                        "result": "SELF_TEST_PASSED",
                        "exit_code": 0,
                        "checks": len(checks),
                        "failures": [],
                    },
                    ensure_ascii=False,
                    indent=2,
                )
            )
        else:
            print(f"SELF-TEST PASSED ({len(checks)} checks)")
        return 0
    failed = [str(index + 1) for index, passed in enumerate(checks) if not passed]
    if json_output:
        print(
            json.dumps(
                {
                    "route_schema_version": ROUTE_SCHEMA_VERSION,
                    "tool_version": TOOL_VERSION,
                    "result": "SELF_TEST_FAILED",
                    "exit_code": 2,
                    "checks": len(checks),
                    "failures": failed,
                },
                ensure_ascii=False,
                indent=2,
            )
        )
    else:
        print(f"SELF-TEST FAILED: checks {', '.join(failed)}")
    return 2


def format_text(result: dict[str, Any]) -> str:
    delivery = result["delivery"]
    return "\n".join(
        [
            f"Decision: {result['decision']}",
            f"Delivery: {delivery['pattern']}",
            f"Engine: {delivery['engine']}",
            f"Persistence: {delivery['persistence']}",
            f"Artifact readiness: {result['artifact_readiness']}",
            f"Validation: {', '.join(result['validation_tracks'])}",
            f"Reasons: {', '.join(result['reason_codes']) or 'none'}",
            f"Unresolved: {', '.join(result['unresolved_fields']) or 'none'}",
            f"Next: {result['next_action']}",
        ]
    )


def main() -> int:
    cli_args = sys.argv[1:]
    wants_json = "--format=json" in cli_args or any(
        cli_args[index] == "--format"
        and index + 1 < len(cli_args)
        and cli_args[index + 1] == "json"
        for index in range(len(cli_args))
    )
    try:
        args = build_parser().parse_args()
    except ValueError as error:
        if wants_json:
            print(
                json.dumps(
                    {
                        "route_schema_version": ROUTE_SCHEMA_VERSION,
                        "tool_version": TOOL_VERSION,
                        "result": "TOOL_ERROR",
                        "exit_code": 2,
                        "error": str(error),
                    },
                    ensure_ascii=False,
                    indent=2,
                )
            )
        else:
            print(f"TOOL_ERROR: {error}", file=sys.stderr)
        return 2
    if args.self_test:
        return run_self_test(args.format == "json")
    try:
        result = route_sdd(input_from_args(args))
    except ValueError as error:
        if args.format == "json":
            print(
                json.dumps(
                    {
                        "route_schema_version": ROUTE_SCHEMA_VERSION,
                        "tool_version": TOOL_VERSION,
                        "result": "TOOL_ERROR",
                        "exit_code": 2,
                        "error": str(error),
                    },
                    ensure_ascii=False,
                    indent=2,
                )
            )
        else:
            print(f"TOOL_ERROR: {error}", file=sys.stderr)
        return 2
    if args.format == "json":
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print(format_text(result))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
