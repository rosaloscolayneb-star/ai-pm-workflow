"""Black-box regression tests for the pm-doc-guard command-line interface.

These tests intentionally exercise the public JSON CLI instead of importing
implementation helpers.  That keeps parser, contract loading, exit-code, and
serialization regressions observable from the same boundary a CI job uses.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path
from typing import Any, Iterable


SKILL_ROOT = Path(__file__).resolve().parents[1]
SCRIPT = SKILL_ROOT / "scripts" / "lint_pm_doc.py"
DEFAULT_CONTRACT = SKILL_ROOT / "references" / "document-contract.json"
PRD_TEMPLATE_ROOT = SKILL_ROOT.parent / "write-ai-prd" / "references"
SCHEMA_VERSION = "1.0"
TOOL_VERSION = "2.0.0"
CONTRACT_VERSION = "2.0.0"
_NO_SOURCE = object()


def markdown_table(
    headers: Iterable[str], rows: Iterable[Iterable[str]], *, outer_pipes: bool = True
) -> str:
    """Return a small GFM table, optionally without cosmetic outer pipes."""

    header_values = list(headers)
    body_rows = [list(row) for row in rows]

    def render(values: Iterable[str]) -> str:
        joined = " | ".join(values)
        return f"| {joined} |" if outer_pipes else joined

    return "\n".join(
        [
            render(header_values),
            render(["---"] * len(header_values)),
            *(render(row) for row in body_rows),
        ]
    )


def build_prd(
    *,
    version_rows: list[tuple[str, str, str, str, str]] | None = None,
    feature_ids: tuple[str, ...] = ("F01",),
    review_status: str = "已通过",
    review_evidence: str = "DEC-001",
    outer_version_pipes: bool = True,
    background_heading: str = "## 需求背景",
) -> str:
    """Build a structurally complete synthetic PRD fixture."""

    rows = version_rows or [("V1.0", "产品", "2026-08-06", "首次确认", "已确认")]
    version_table = markdown_table(
        ["版本", "作者", "更新时间", "变更说明", "文档状态"],
        rows,
        outer_pipes=outer_version_pipes,
    )
    feature_table = markdown_table(
        ["功能编号", "功能名称", "范围"],
        [(identifier, f"功能 {identifier}", "本期") for identifier in feature_ids],
    )
    feature_blocks = "\n\n".join(
        f"### {identifier} 功能 {identifier}\n"
        "- 触发条件：用户提交有效请求。\n"
        "- 产品规则：系统保存一次并返回明确结果。\n"
        "- 权限：仅授权用户可执行。"
        for identifier in feature_ids
    )
    review_table = markdown_table(
        ["评审项", "结论", "状态证据"],
        [("产品规则与范围", review_status, review_evidence)],
    )
    return "\n\n".join(
        [
            "# 智能处理产品需求文档",
            version_table,
            f"{background_heading}\n当前人工流程存在重复录入，本次文档定义可验证的处理边界。",
            "## 需求范围\n本期只处理已授权用户提交的单条有效请求；批量任务不在本期范围。",
            f"## 功能清单\n{feature_table}",
            f"## 功能需求\n{feature_blocks}",
            (
                "## 异常处理与验收\n"
                "未授权请求必须拒绝；重复提交不得产生重复记录；成功后返回记录编号。"
            ),
            f"## 评审记录\n{review_table}",
        ]
    ) + "\n"


def field_line(name: str, value: str, *, bold: bool) -> str:
    label = f"**{name}**" if bold else name
    return f"- {label}：{value}"


def build_spec(
    *,
    source_version: str = "V1.0",
    source_status: str = "已确认",
    spec_status: str = "可进入 Design/Plan",
    status_evidence: str = "DEC-001；产品评审结论为通过",
    requirement_source: str | None = None,
    test_mapping: str = "TEST-F01-01",
    test_body: str = "对相同幂等键连续请求两次，断言只产生一条记录。",
    ac_body: str = "- Given：授权用户提交有效请求\n- When：系统处理请求\n- Then：只创建一条记录并返回编号",
    extra_ac: bool = False,
    trace_body: str | None = None,
    oq_line: str | None = None,
    bold_fields: bool = False,
) -> str:
    """Build a structurally complete synthetic Feature Spec fixture."""

    req_source = requirement_source
    if req_source is None:
        req_source = f"{source_version}；F01"
    trace = trace_body or markdown_table(
        ["PRD 条目", "去向", "Spec 需求", "验收", "Test/Eval", "状态或阻塞项"],
        [("F01", "REQ", "REQ-F01-01", "AC-F01-01", "TEST-F01-01", "已确认")],
    )
    extra_ac_block = ""
    if extra_ac:
        extra_ac_block = (
            "##### AC-F01-02 未被引用的验收\n"
            "- Given：授权用户提交重复请求\n"
            "- When：系统处理请求\n"
            "- Then：返回原记录编号"
        )
    metadata = "\n".join(
        [
            field_line("来源 PRD", "source-prd.md", bold=bold_fields),
            field_line(
                "来源版本与状态",
                f"{source_version}；{source_status}" if source_version != "-" else "-",
                bold=bold_fields,
            ),
            field_line("Spec 状态", spec_status, bold=bold_fields),
            field_line("状态证据", status_evidence, bold=bold_fields),
        ]
    )
    requirement_fields = "\n".join(
        [
            field_line("PRD 来源", req_source, bold=bold_fields),
            field_line("确认状态", "已确认", bold=bold_fields),
            field_line("产品行为", "系统必须只创建一条记录并返回编号。", bold=bold_fields),
            field_line("验收映射", "AC-F01-01", bold=bold_fields),
            field_line("Test / Eval 映射", test_mapping, bold=bold_fields),
        ]
    )
    requirements = "\n\n".join(
        part
        for part in [
            "### F01 单条处理",
            f"#### REQ-F01-01 幂等创建\n{requirement_fields}",
            f"##### AC-F01-01 唯一记录\n{ac_body}".rstrip(),
            f"##### TEST-F01-01 幂等性测试\n{test_body}".rstrip(),
            extra_ac_block,
        ]
        if part
    )
    parts = [
        "# 智能处理 Feature Spec",
        f"## 元数据与就绪结论\n{metadata}",
        "## 产品意图\n在不扩大权限的前提下，避免重复创建记录。",
        "### 范围\n只覆盖 F01 的单条请求处理；批量任务明确排除。",
        "## 用户场景\n授权用户提交一次请求后，收到唯一记录编号。",
        f"## 规范性需求\n{requirements}",
    ]
    if oq_line:
        parts.append(f"## 待确认事项\n{oq_line}")
    parts.append(f"## 双向追踪矩阵\n{trace}")
    return "\n\n".join(parts) + "\n"


def build_complete_analysis(*, conclusion_line: str) -> str:
    return textwrap.dedent(
        f"""\
        # 需求分析

        ## 决策摘要
        先验证固定规则方案，再决定是否增加模型能力。
        {conclusion_line}

        ## 证据台账
        | 结论 | 类型 | 来源 |
        |---|---|---|
        | 当前存在重复录入 | 内部事实 | 已提供的流程记录 |

        ## 方案比较
        比较固定规则、规则加检索和模型工作流三种方案。

        ## 最小范围
        只验证一个字段抽取场景。

        ## 假设实验
        若固定规则无法覆盖样本，再验证模型方案。
        """
    ).strip() + "\n"


def build_prd_with_optional_inline_acceptance(*, include_rule_table: bool) -> str:
    """Build a review PRD without an explicit acceptance section."""

    requirement = (
        "## 功能需求\n"
        "### F01 单条申请\n"
        "授权用户填写必填字段后提交，系统保存申请并返回记录编号。"
    )
    if include_rule_table:
        requirement += (
            "\n\n| 状态 / 操作 | 产品规则 |\n"
            "|---|---|\n"
            "| 默认展示 | 系统显示可用的单条申请入口。 |\n"
            "| 点击提交 | 系统校验必填字段并返回明确处理结果。 |"
        )
    return "\n\n".join(
        [
            "# 单条申请产品需求文档",
            (
                "| 版本 | 作者 | 更新时间 | 变更说明 | 文档状态 |\n"
                "|---|---|---|---|---|\n"
                "| V0.1 | 产品 | 2026-08-06 | 发起研发评审 | 待研发评审 |"
            ),
            "## 需求背景\n当前用户需要在线提交一条申请并获得处理结果。",
            "## 需求范围\n本期只包含授权用户的单条申请；批量申请不在本期范围。",
            (
                "## 功能清单\n"
                "| 功能编号 | 功能名称 | 本期范围 |\n"
                "|---|---|---|\n"
                "| F01 | 单条申请 | 包含 |"
            ),
            requirement,
            (
                "## 评审与交接\n"
                "| 功能 | 评审结论 | 评审依据 |\n"
                "|---|---|---|\n"
                "| F01 | 待评审 | 已提交本版文档 |"
            ),
        ]
    ) + "\n"


class GuardCliRegressionTests(unittest.TestCase):
    """Regression coverage for deterministic document-gate behavior."""

    def setUp(self) -> None:
        self._temporary_directory = tempfile.TemporaryDirectory(prefix="pm-doc-guard-test-")
        self.temp_root = Path(self._temporary_directory.name)

    def tearDown(self) -> None:
        self._temporary_directory.cleanup()

    def write(self, filename: str, content: str) -> Path:
        path = self.temp_root / filename
        path.write_text(content, encoding="utf-8")
        return path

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
            msg=f"CLI did not emit JSON. stderr={completed.stderr!r}",
        )
        try:
            payload = json.loads(completed.stdout)
        except json.JSONDecodeError as error:
            self.fail(f"CLI stdout is not JSON: {error}; stdout={completed.stdout!r}")
        self.assertEqual(completed.returncode, payload.get("exit_code"))
        return completed, payload

    def run_guard(
        self,
        document_content: str,
        *,
        doc_type: str,
        stage: str,
        source_content: str | object = _NO_SOURCE,
        contract_path: Path | None = None,
    ) -> tuple[subprocess.CompletedProcess[str], dict[str, Any]]:
        document = self.write("document.md", document_content)
        command = [
            sys.executable,
            str(SCRIPT),
            str(document),
            "--doc-type",
            doc_type,
            "--stage",
            stage,
            "--format",
            "json",
        ]
        if source_content is not _NO_SOURCE:
            source = self.write("source-prd.md", str(source_content))
            command.extend(["--source-prd", str(source)])
        if contract_path is not None:
            command.extend(["--contract", str(contract_path)])

        return self.run_json_command(command)

    def finding_codes(self, payload: dict[str, Any]) -> list[str]:
        return [finding["code"] for finding in payload.get("findings", [])]

    def assert_finding(
        self, payload: dict[str, Any], code: str, *, severity: str = "ERROR"
    ) -> None:
        matches = [finding for finding in payload.get("findings", []) if finding.get("code") == code]
        self.assertTrue(matches, msg=f"Missing {code}; got {self.finding_codes(payload)}")
        self.assertTrue(
            any(finding.get("severity") == severity for finding in matches),
            msg=f"{code} did not have severity {severity}: {matches}",
        )

    def assert_no_finding(self, payload: dict[str, Any], code: str) -> None:
        self.assertNotIn(code, self.finding_codes(payload))

    def assert_blocked_by(self, payload: dict[str, Any], *codes: str) -> None:
        self.assertEqual(1, payload["exit_code"])
        self.assertEqual("BLOCKED", payload["result"])
        for code in codes:
            self.assert_finding(payload, code)

    def assert_machine_clean(self, payload: dict[str, Any]) -> None:
        self.assertEqual(0, payload["exit_code"])
        self.assertEqual("PASS_MACHINE_CHECK", payload["result"])
        self.assertEqual(0, payload["summary"]["ERROR"])
        self.assertEqual(0, payload["summary"]["WARNING"])

    def test_json_output_exposes_stable_schema_tool_and_contract_versions(self) -> None:
        _, payload = self.run_guard(
            build_prd(), doc_type="prd", stage="design-plan"
        )
        self.assertEqual(SCHEMA_VERSION, payload.get("schema_version"))
        self.assertEqual(TOOL_VERSION, payload.get("tool_version"))
        self.assertEqual(CONTRACT_VERSION, payload.get("contract_version"))
        self.assert_machine_clean(payload)

    def test_custom_contract_version_is_schema_compatible_and_changes_ruleset_hash(self) -> None:
        _, baseline = self.run_guard(
            build_prd(), doc_type="prd", stage="design-plan"
        )
        contract = json.loads(DEFAULT_CONTRACT.read_text(encoding="utf-8"))
        contract["contract_version"] = "9.9.9"
        contract_path = self.write("custom-contract.json", json.dumps(contract))
        _, custom = self.run_guard(
            build_prd(),
            doc_type="prd",
            stage="design-plan",
            contract_path=contract_path,
        )
        self.assertEqual("9.9.9", custom["contract_version"])
        self.assertRegex(custom["contract_version"], r"^\d+\.\d+\.\d+$")
        self.assertNotEqual(baseline["ruleset_sha256"], custom["ruleset_sha256"])

    def test_custom_contract_may_omit_optional_output_schema(self) -> None:
        contract = {
            "contract_version": "9.9.9",
            "stage_order": ["draft", "review", "design-plan"],
            "unresolved_values": ["-"],
            "trace_destinations": ["REQ", "OQ", "HYP", "EXCLUDED"],
            "transition_rules": {
                "feature-spec": {
                    "design-plan": {
                        "source_prd_required": True,
                        "allowed_source_stages": ["design-plan"],
                    }
                }
            },
            "document_types": {
                "prd": {"detect_terms": ["产品需求文档"], "sections": []}
            },
            "status_terms": [{"term": "评审版", "stage": "review"}],
        }
        contract_path = self.write("custom-contract-no-schema.json", json.dumps(contract))

        _, payload = self.run_guard(
            build_prd(),
            doc_type="prd",
            stage="design-plan",
            contract_path=contract_path,
        )

        self.assertEqual("9.9.9", payload["contract_version"])
        self.assertNotEqual("TOOL_ERROR", payload["result"])

    def test_custom_contract_can_define_an_additional_document_type(self) -> None:
        contract = {
            "contract_version": "2.0.0",
            "stage_order": ["draft", "review", "design-plan"],
            "unresolved_values": ["-"],
            "trace_destinations": ["REQ", "OQ", "HYP", "EXCLUDED"],
            "transition_rules": {
                "feature-spec": {
                    "design-plan": {
                        "source_prd_required": True,
                        "allowed_source_stages": ["design-plan"],
                    }
                }
            },
            "document_types": {
                "alien": {"detect_terms": ["ALIEN"], "sections": []}
            },
            "status_terms": [{"term": "需求草案", "stage": "draft"}],
        }
        contract_path = self.write("custom-contract-alien.json", json.dumps(contract))

        _, payload = self.run_guard(
            "# Alien brief\n\nA complete custom-contract document.\n",
            doc_type="alien",
            stage="draft",
            contract_path=contract_path,
        )

        self.assertNotEqual("TOOL_ERROR", payload["result"])
        self.assertEqual("alien", payload["document_type"])

    def test_contract_controls_feature_spec_approval_evidence_requirement(self) -> None:
        spec = build_spec(status_evidence="-")
        _, default_payload = self.run_guard(
            spec,
            doc_type="feature-spec",
            stage="design-plan",
            source_content=build_prd(),
        )
        self.assert_finding(default_payload, "STATUS-EVIDENCE-MISSING")

        contract = json.loads(DEFAULT_CONTRACT.read_text(encoding="utf-8"))
        contract["transition_rules"]["feature-spec"]["design-plan"][
            "approval_evidence_required"
        ] = False
        contract_path = self.write("no-approval-evidence-contract.json", json.dumps(contract))
        _, custom_payload = self.run_guard(
            spec,
            doc_type="feature-spec",
            stage="design-plan",
            source_content=build_prd(),
            contract_path=contract_path,
        )
        self.assert_no_finding(custom_payload, "STATUS-EVIDENCE-MISSING")

    def test_unknown_document_type_is_a_structured_tool_error(self) -> None:
        _, payload = self.run_guard(
            build_prd(),
            doc_type="alien",
            stage="draft",
        )

        self.assertEqual(2, payload["exit_code"])
        self.assertEqual("TOOL_ERROR", payload["result"])
        self.assertIn("unsupported --doc-type", payload["error"])

    def test_design_plan_spec_requires_source_prd_argument(self) -> None:
        _, payload = self.run_guard(
            build_spec(), doc_type="feature-spec", stage="design-plan"
        )
        self.assert_blocked_by(payload, "SOURCE-PRD-REQUIRED")

    def test_source_prd_version_must_match_spec_declared_version(self) -> None:
        source = build_prd(
            version_rows=[("V1.0", "产品", "2026-08-06", "首次确认", "已确认")]
        )
        spec = build_spec(source_version="V0.9", source_status="已确认")
        _, payload = self.run_guard(
            spec,
            doc_type="feature-spec",
            stage="design-plan",
            source_content=source,
        )
        self.assert_blocked_by(payload, "SOURCE-PRD-VERSION-MISMATCH")

    def test_source_prd_review_status_cannot_support_design_plan_spec(self) -> None:
        source = build_prd(
            version_rows=[("V1.0", "产品", "2026-08-06", "评审前版本", "待研发评审")],
            review_status="待评审",
            review_evidence="评审尚未召开",
        )
        spec = build_spec(source_version="V1.0", source_status="已确认")
        _, payload = self.run_guard(
            spec,
            doc_type="feature-spec",
            stage="design-plan",
            source_content=source,
        )
        self.assert_blocked_by(payload, "SOURCE-PRD-STATUS-CONFLICT")

    def test_html_commented_prd_content_does_not_satisfy_review_gate(self) -> None:
        commented = "# 空壳产品需求文档\n\n<!--\n" + build_prd() + "\n-->\n"
        _, payload = self.run_guard(commented, doc_type="prd", stage="review")
        self.assertEqual("BLOCKED", payload["result"])
        self.assertFalse(payload["transition_eligible"])
        self.assert_finding(payload, "SECTION-BACKGROUND")

    def test_html_commented_source_prd_cannot_support_design_plan(self) -> None:
        commented_source = "# 空壳产品需求文档\n\n<!--\n" + build_prd() + "\n-->\n"
        _, payload = self.run_guard(
            build_spec(),
            doc_type="feature-spec",
            stage="design-plan",
            source_content=commented_source,
        )
        self.assert_blocked_by(payload, "SOURCE-PRD-TYPE")

    def test_trace_rows_cannot_swap_ac_and_test_between_features(self) -> None:
        source = build_prd(feature_ids=("F01", "F02"))
        trace = markdown_table(
            ["PRD 条目", "去向", "Spec 需求", "验收", "Test/Eval", "状态或阻塞项"],
            [
                ("F01", "REQ", "REQ-F01-01", "AC-F02-01", "TEST-F02-01", "已确认"),
                ("F02", "REQ", "REQ-F02-01", "AC-F01-01", "TEST-F01-01", "已确认"),
            ],
        )
        second_feature = textwrap.dedent(
            """
            ### F02 查询状态
            #### REQ-F02-01 返回当前状态
            - PRD 来源：V1.0；F02
            - 确认状态：已确认
            - 产品行为：系统必须返回指定记录的当前状态。
            - 验收映射：AC-F02-01
            - Test / Eval 映射：TEST-F02-01

            ##### AC-F02-01 查询结果
            - Given：授权用户持有有效编号
            - When：查询该编号
            - Then：返回当前状态

            ##### TEST-F02-01 查询测试
            预置一条记录，按编号查询并断言返回预置状态。
            """
        ).strip()
        spec = build_spec(trace_body=trace).replace(
            "\n\n## 双向追踪矩阵", f"\n\n{second_feature}\n\n## 双向追踪矩阵"
        )
        _, payload = self.run_guard(
            spec,
            doc_type="feature-spec",
            stage="design-plan",
            source_content=source,
        )
        self.assert_blocked_by(payload, "SPEC-TRACE-CROSS-FEATURE")

    def test_declared_source_path_must_match_supplied_source_file(self) -> None:
        spec = build_spec().replace("来源 PRD：source-prd.md", "来源 PRD：different-prd.md")
        _, payload = self.run_guard(
            spec,
            doc_type="feature-spec",
            stage="design-plan",
            source_content=build_prd(),
        )
        self.assert_blocked_by(payload, "SOURCE-PRD-DOCUMENT-MISMATCH")

    def test_same_basename_in_a_different_declared_directory_is_rejected(self) -> None:
        spec = build_spec().replace(
            "- 来源 PRD：source-prd.md",
            "- 来源 PRD：archive/source-prd.md",
        )
        _, payload = self.run_guard(
            spec,
            doc_type="feature-spec",
            stage="design-plan",
            source_content=build_prd(),
        )
        self.assert_blocked_by(payload, "SOURCE-PRD-DOCUMENT-MISMATCH")

    def test_unknown_declared_source_status_is_not_accepted(self) -> None:
        spec = build_spec(source_status="月面冻结")
        _, payload = self.run_guard(
            spec,
            doc_type="feature-spec",
            stage="design-plan",
            source_content=build_prd(),
        )
        self.assert_blocked_by(payload, "SOURCE-PRD-STATUS-UNKNOWN")

    def test_test_definition_needs_method_and_assertion_not_coverage_claim(self) -> None:
        spec = build_spec().replace(
            "对相同幂等键连续请求两次，断言只产生一条记录。", "已覆盖。"
        )
        _, payload = self.run_guard(
            spec,
            doc_type="feature-spec",
            stage="design-plan",
            source_content=build_prd(),
        )
        self.assert_blocked_by(payload, "SPEC-TEST-EMPTY")

    def test_setext_headings_are_valid_section_locations(self) -> None:
        document = textwrap.dedent(
            """
            单条申请产品需求文档
            ====================

            | 版本 | 作者 | 更新时间 | 变更说明 | 文档状态 |
            |---|---|---|---|---|
            | V0.9 | 产品 | 2026-08-06 | 提交评审 | 评审版 |

            需求背景
            --------
            当前授权用户需要在线提交一条申请，并获得可观察结果。

            需求范围
            --------
            本期仅处理单条申请；批量申请不在范围。

            功能清单
            --------
            | 功能编号 | 功能名称 | 本期范围 |
            |---|---|---|
            | F01 | 单条申请 | 包含 |

            功能需求
            --------
            F01 单条申请
            -----------
            授权用户提交后，系统只保存一次并返回编号。

            异常处理与验收
            --------------
            缺字段时拒绝；重复提交不新增记录；成功时返回编号。

            评审记录
            --------
            | 评审项 | 评审结论 | 记录 |
            |---|---|---|
            | 范围与规则 | 评审中 | REV-SETEXT |
            """
        ).strip() + "\n"
        _, payload = self.run_guard(document, doc_type="prd", stage="review")
        section_findings = [
            item for item in payload["findings"] if item["code"].startswith("SECTION-")
        ]
        self.assertEqual([], section_findings)

    def test_multiline_modeled_open_question_is_complete(self) -> None:
        document = build_complete_analysis(conclusion_line="当前仅形成方案评审输入。") + textwrap.dedent(
            """

            ## 待确认事项
            ### OQ-BIZ-01 供应商字段口径
            - 问题：待补充供应商字段的唯一主数据口径。
            - 影响：未确认会阻塞字段映射冻结。
            - 最晚决策阶段：研发评审前。
            """
        )
        _, payload = self.run_guard(
            document, doc_type="requirement-analysis", stage="review"
        )
        self.assert_no_finding(payload, "DOC-OQ-INCOMPLETE")
        self.assert_no_finding(payload, "DOC-PLACEHOLDER")

    def test_integer_version_matches_between_spec_and_source(self) -> None:
        source = build_prd(
            version_rows=[("V1", "产品", "2026-08-06", "首次确认", "已确认")]
        )
        spec = build_spec(source_version="V1", source_status="已确认")
        _, payload = self.run_guard(
            spec,
            doc_type="feature-spec",
            stage="design-plan",
            source_content=source,
        )
        self.assert_no_finding(payload, "SOURCE-PRD-VERSION-MISMATCH")

    def test_overindented_fence_does_not_hide_visible_placeholder(self) -> None:
        document = build_prd().replace(
            "## 需求范围",
            "    ```\nTODO: 关键业务规则尚未收口。\n    ```\n\n## 需求范围",
        )
        _, payload = self.run_guard(document, doc_type="prd", stage="review")
        self.assert_finding(payload, "DOC-PLACEHOLDER")

    def test_negated_current_status_cannot_enter_design_plan(self) -> None:
        document = build_prd().replace(
            "# 智能处理产品需求文档\n\n",
            "# 智能处理产品需求文档\n\n当前状态：尚未进入交接版\n\n",
        )
        _, payload = self.run_guard(document, doc_type="prd", stage="design-plan")
        self.assert_blocked_by(payload, "DOC-STATUS-NEGATED")
        self.assertFalse(payload["transition_eligible"])

    def test_top_status_must_match_latest_version_status(self) -> None:
        document = build_prd(
            version_rows=[("V1.0", "产品", "2026-08-06", "提交评审", "待研发评审")],
            review_status="待评审",
            review_evidence="REV-PENDING",
        ).replace(
            "# 智能处理产品需求文档\n\n",
            "# 智能处理产品需求文档\n\n当前状态：已确认\n\n",
        )
        _, payload = self.run_guard(document, doc_type="prd", stage="design-plan")
        self.assert_blocked_by(payload, "DOC-STATUS-CONFLICT")

    def test_negated_source_status_cannot_support_design_plan_spec(self) -> None:
        source = build_prd().replace(
            "# 智能处理产品需求文档\n\n",
            "# 智能处理产品需求文档\n\n当前状态：尚未进入交接版\n\n",
        )
        _, payload = self.run_guard(
            build_spec(),
            doc_type="feature-spec",
            stage="design-plan",
            source_content=source,
        )
        self.assert_blocked_by(payload, "SOURCE-PRD-QUALITY")

    def test_pending_spec_status_evidence_conflicts_with_design_plan(self) -> None:
        spec = build_spec(
            status_evidence="评审状态：待评审；DEC-PENDING 仅表示已创建评审单"
        )
        _, payload = self.run_guard(
            spec,
            doc_type="feature-spec",
            stage="design-plan",
            source_content=build_prd(),
        )
        self.assert_blocked_by(payload, "STATUS-REVIEW-CONFLICT")

    def test_resolved_blocker_in_evidence_is_not_a_status_conflict(self) -> None:
        spec = build_spec(status_evidence="DEC-001；评审已通过；风险项已解除，不再阻塞")
        _, payload = self.run_guard(
            spec,
            doc_type="feature-spec",
            stage="design-plan",
            source_content=build_prd(),
        )
        self.assertNotIn(
            "STATUS-REVIEW-CONFLICT",
            {finding["code"] for finding in payload["findings"]},
        )

    def test_pytest_command_with_exit_code_is_an_executable_test(self) -> None:
        spec = build_spec(test_body="运行 pytest -q tests/test_idempotency.py；预期退出码为 0。")
        _, payload = self.run_guard(
            spec,
            doc_type="feature-spec",
            stage="design-plan",
            source_content=build_prd(),
        )
        self.assertNotIn(
            "SPEC-TEST-EMPTY",
            {finding["code"] for finding in payload["findings"]},
        )

    def test_question_wording_does_not_close_open_question(self) -> None:
        document = build_complete_analysis(conclusion_line="当前仅形成方案评审输入。") + (
            "\n## 待确认事项\n"
            "- OQ-BIZ-01：是否已确认供应商字段口径？\n"
        )
        _, payload = self.run_guard(
            document, doc_type="requirement-analysis", stage="review"
        )
        self.assert_finding(payload, "DOC-OQ-INCOMPLETE")

    def test_same_source_item_cannot_be_required_and_excluded(self) -> None:
        trace = markdown_table(
            ["PRD 条目", "去向", "Spec 需求", "验收", "Test/Eval", "状态或阻塞项"],
            [
                ("F01", "REQ", "REQ-F01-01", "AC-F01-01", "TEST-F01-01", "已确认"),
                ("F01", "EXCLUDED", "-", "-", "-", "不在本次转换范围"),
            ],
        )
        _, payload = self.run_guard(
            build_spec(trace_body=trace),
            doc_type="feature-spec",
            stage="design-plan",
            source_content=build_prd(),
        )
        self.assert_blocked_by(payload, "SPEC-TRACE-SOURCE-CONFLICT")

    def test_trace_source_must_match_requirement_declared_source(self) -> None:
        source = build_prd(feature_ids=("F01", "F02"))
        spec = build_spec(requirement_source="V1.0；F02")
        _, payload = self.run_guard(
            spec,
            doc_type="feature-spec",
            stage="design-plan",
            source_content=source,
        )
        self.assert_blocked_by(payload, "SPEC-TRACE-SOURCE-MISMATCH")

    def test_invalid_transition_contract_returns_structured_tool_error(self) -> None:
        contract = json.loads(DEFAULT_CONTRACT.read_text(encoding="utf-8"))
        contract["transition_rules"] = []
        contract_path = self.write("invalid-transition-contract.json", json.dumps(contract))
        completed, payload = self.run_guard(
            build_spec(),
            doc_type="feature-spec",
            stage="design-plan",
            contract_path=contract_path,
        )
        self.assertEqual(2, completed.returncode)
        self.assertEqual("TOOL_ERROR", payload["result"])
        self.assertIn("transition_rules", payload["error"])

    def test_dash_is_not_valid_source_evidence_or_test_mapping(self) -> None:
        source = build_prd()
        spec = build_spec(
            source_version="-",
            source_status="-",
            status_evidence="-",
            requirement_source="-",
            test_mapping="-",
        )
        _, payload = self.run_guard(
            spec,
            doc_type="feature-spec",
            stage="design-plan",
            source_content=source,
        )
        self.assert_blocked_by(
            payload,
            "SPEC-SOURCE-VERSION",
            "SPEC-REQ-SOURCE",
            "STATUS-EVIDENCE-MISSING",
            "SPEC-REQ-TEST",
        )

    def test_acceptance_heading_without_assertions_is_empty(self) -> None:
        source = build_prd()
        spec = build_spec(ac_body="")
        _, payload = self.run_guard(
            spec,
            doc_type="feature-spec",
            stage="design-plan",
            source_content=source,
        )
        self.assert_blocked_by(payload, "SPEC-AC-EMPTY")

    def test_referenced_test_heading_without_body_is_empty(self) -> None:
        source = build_prd()
        spec = build_spec(test_body="")
        _, payload = self.run_guard(
            spec,
            doc_type="feature-spec",
            stage="design-plan",
            source_content=source,
        )
        self.assert_blocked_by(payload, "SPEC-TEST-EMPTY")

    def test_trace_prose_mentioning_f01_f02_is_not_a_mapping(self) -> None:
        source = build_prd(feature_ids=("F01", "F02"))
        trace = "本次来源范围包含 F01、F02；具体去向见后续设计。"
        spec = build_spec(trace_body=trace)
        _, payload = self.run_guard(
            spec,
            doc_type="feature-spec",
            stage="design-plan",
            source_content=source,
        )
        self.assert_blocked_by(payload, "SPEC-TRACE-MISSING-TARGET")

    def test_trace_target_must_resolve_to_a_defined_identifier(self) -> None:
        source = build_prd()
        trace = markdown_table(
            ["PRD 条目", "去向", "Spec 需求", "验收", "Test/Eval", "状态或阻塞项"],
            [("F01", "REQ", "REQ-F01-99", "AC-F01-99", "TEST-F01-99", "已确认")],
        )
        spec = build_spec(trace_body=trace)
        _, payload = self.run_guard(
            spec,
            doc_type="feature-spec",
            stage="design-plan",
            source_content=source,
        )
        self.assert_blocked_by(payload, "SPEC-TRACE-UNDEFINED-TARGET")

    def test_design_plan_trace_requires_destination_column(self) -> None:
        source = build_prd()
        trace = markdown_table(
            ["PRD 条目", "Spec 需求", "验收", "Test/Eval", "状态或阻塞项"],
            [("F01", "REQ-F01-01", "AC-F01-01", "TEST-F01-01", "已确认")],
        )
        spec = build_spec(trace_body=trace)
        _, payload = self.run_guard(
            spec,
            doc_type="feature-spec",
            stage="design-plan",
            source_content=source,
        )
        self.assert_blocked_by(payload, "SPEC-TRACE-COLUMNS")

    def test_design_plan_trace_requires_status_or_blocker_column(self) -> None:
        source = build_prd()
        trace = markdown_table(
            ["PRD 条目", "去向", "Spec 需求", "验收", "Test/Eval"],
            [("F01", "REQ", "REQ-F01-01", "AC-F01-01", "TEST-F01-01")],
        )
        spec = build_spec(trace_body=trace)
        _, payload = self.run_guard(
            spec,
            doc_type="feature-spec",
            stage="design-plan",
            source_content=source,
        )
        self.assert_blocked_by(payload, "SPEC-TRACE-COLUMNS")

    def test_defined_acceptance_must_be_referenced_by_a_requirement(self) -> None:
        source = build_prd()
        spec = build_spec(extra_ac=True)
        _, payload = self.run_guard(
            spec,
            doc_type="feature-spec",
            stage="design-plan",
            source_content=source,
        )
        self.assert_blocked_by(payload, "SPEC-ORPHAN-AC")

    def test_confirmed_prd_conflicts_with_pending_review_record(self) -> None:
        prd = build_prd(review_status="待评审", review_evidence="评审尚未召开")
        _, payload = self.run_guard(prd, doc_type="prd", stage="design-plan")
        self.assert_blocked_by(payload, "STATUS-REVIEW-CONFLICT")

    def test_incomplete_open_question_is_not_a_valid_modeled_unknown(self) -> None:
        source = build_prd()
        spec = build_spec(oq_line="- OQ-BIZ-01：待提供。", spec_status="评审用 Spec")
        _, payload = self.run_guard(
            spec,
            doc_type="feature-spec",
            stage="review",
            source_content=source,
        )
        self.assert_blocked_by(payload, "SPEC-OQ-INCOMPLETE")

    def test_closed_open_question_does_not_block_design_plan(self) -> None:
        source = build_prd()
        spec = build_spec(
            oq_line=(
                "- OQ-BIZ-01：原待确认是否允许批量处理；状态：已关闭；"
                "结论：本期不允许；影响：批量入口不实现；决策记录：DEC-001。"
            )
        )
        _, payload = self.run_guard(
            spec,
            doc_type="feature-spec",
            stage="design-plan",
            source_content=source,
        )
        self.assert_machine_clean(payload)
        self.assert_no_finding(payload, "SPEC-BLOCKING-OQ")
        self.assert_no_finding(payload, "SPEC-OQ-INCOMPLETE")

    def test_inline_code_pipe_does_not_shift_version_table_columns(self) -> None:
        prd = build_prd(
            version_rows=[
                ("V1.0", "产品", "2026-08-06", "支持 `A|B` 规则", "已确认")
            ]
        )
        _, payload = self.run_guard(prd, doc_type="prd", stage="design-plan")
        self.assert_machine_clean(payload)
        self.assertEqual("已确认", payload["detected_status"])
        self.assert_no_finding(payload, "DOC-STATUS-UNKNOWN")

    def test_gfm_table_without_outer_pipes_is_supported(self) -> None:
        prd = build_prd(outer_version_pipes=False)
        _, payload = self.run_guard(prd, doc_type="prd", stage="design-plan")
        self.assert_machine_clean(payload)
        self.assertEqual("已确认", payload["detected_status"])
        self.assert_no_finding(payload, "PRD-VERSION-TABLE")

    def test_bold_structured_field_names_are_parsed(self) -> None:
        source = build_prd()
        spec = build_spec(bold_fields=True)
        _, payload = self.run_guard(
            spec,
            doc_type="feature-spec",
            stage="design-plan",
            source_content=source,
        )
        self.assert_machine_clean(payload)
        self.assertEqual("可进入 Design/Plan", payload["detected_status"])

    def test_latest_version_is_selected_semantically_not_by_last_row(self) -> None:
        prd = build_prd(
            version_rows=[
                ("V1.1", "产品", "2026-08-06", "当前确认版本", "已确认"),
                ("V1.0", "产品", "2026-08-01", "历史评审版本", "待研发评审"),
            ]
        )
        _, payload = self.run_guard(prd, doc_type="prd", stage="design-plan")
        self.assert_machine_clean(payload)
        self.assertEqual("已确认", payload["detected_status"])

    def test_premature_claim_is_caught_when_document_has_no_status(self) -> None:
        analysis = build_complete_analysis(conclusion_line="研发已评审通过，可直接开发。")
        _, payload = self.run_guard(
            analysis, doc_type="requirement-analysis", stage="review"
        )
        self.assert_blocked_by(payload, "STATUS-PREMATURE-CLAIM")

    def test_unrelated_negation_does_not_suppress_premature_claim(self) -> None:
        analysis = build_complete_analysis(
            conclusion_line="现有证据不能证明效果，但研发已评审通过。"
        )
        _, payload = self.run_guard(
            analysis, doc_type="requirement-analysis", stage="review"
        )
        self.assert_blocked_by(payload, "STATUS-PREMATURE-CLAIM")

    def test_negation_scoped_to_claim_suppresses_premature_claim(self) -> None:
        analysis = build_complete_analysis(
            conclusion_line="研发尚未评审通过，不得写成“研发已评审通过”。"
        )
        _, payload = self.run_guard(
            analysis, doc_type="requirement-analysis", stage="review"
        )
        self.assertEqual(0, payload["exit_code"])
        self.assert_no_finding(payload, "STATUS-PREMATURE-CLAIM")

    def test_h1_document_title_does_not_satisfy_required_section(self) -> None:
        prd = build_prd(background_heading="# 需求背景")
        _, payload = self.run_guard(prd, doc_type="prd", stage="review")
        self.assert_blocked_by(payload, "SECTION-BACKGROUND")

    def test_reverse_substring_heading_does_not_satisfy_required_section(self) -> None:
        prd = build_prd(background_heading="## 背景")
        _, payload = self.run_guard(prd, doc_type="prd", stage="review")
        self.assert_blocked_by(payload, "SECTION-BACKGROUND")

    def test_malformed_contract_json_returns_structured_tool_error(self) -> None:
        contract = self.write("malformed-contract.json", "{not valid json")
        completed, payload = self.run_guard(
            build_complete_analysis(conclusion_line="本次只形成验证建议。"),
            doc_type="requirement-analysis",
            stage="draft",
            contract_path=contract,
        )
        self.assertEqual(2, completed.returncode)
        self.assertEqual("TOOL_ERROR", payload["result"])
        self.assertEqual(2, payload["exit_code"])
        self.assertIn("error", payload)

    def test_semantically_invalid_contract_returns_structured_tool_error(self) -> None:
        contract = self.write(
            "invalid-contract.json",
            json.dumps({"contract_version": "broken", "document_types": None}),
        )
        completed, payload = self.run_guard(
            build_complete_analysis(conclusion_line="本次只形成验证建议。"),
            doc_type="requirement-analysis",
            stage="draft",
            contract_path=contract,
        )
        self.assertEqual(2, completed.returncode)
        self.assertEqual("TOOL_ERROR", payload["result"])
        self.assertEqual(2, payload["exit_code"])
        self.assertIn("error", payload)

    def test_official_prd_templates_have_no_missing_section_findings(self) -> None:
        templates = [
            "platform-prd-template.md",
            "experience-optimization-prd-template.md",
            "agent-prd-template.md",
            "agent-prd-initial-release-template.md",
        ]
        for template_name in templates:
            with self.subTest(template=template_name):
                content = (PRD_TEMPLATE_ROOT / template_name).read_text(encoding="utf-8")
                _, payload = self.run_guard(content, doc_type="prd", stage="review")
                section_codes = sorted(
                    {
                        finding["code"]
                        for finding in payload["findings"]
                        if finding["code"].startswith("SECTION-")
                    }
                )
                self.assertEqual([], section_codes)
                self.assertEqual("prd", payload["document_type"])
                self.assertEqual("review", payload["target_stage"])

    def test_review_handoff_table_alone_does_not_satisfy_acceptance(self) -> None:
        prd = build_prd_with_optional_inline_acceptance(include_rule_table=False)
        _, payload = self.run_guard(prd, doc_type="prd", stage="review")
        section_codes = sorted(
            {
                finding["code"]
                for finding in payload["findings"]
                if finding["code"].startswith("SECTION-")
            }
        )
        self.assertEqual(["SECTION-ACCEPTANCE"], section_codes)
        self.assert_finding(payload, "SECTION-ACCEPTANCE")

    def test_nonempty_state_action_rule_table_satisfies_acceptance(self) -> None:
        prd = build_prd_with_optional_inline_acceptance(include_rule_table=True)
        _, payload = self.run_guard(prd, doc_type="prd", stage="review")
        section_codes = sorted(
            {
                finding["code"]
                for finding in payload["findings"]
                if finding["code"].startswith("SECTION-")
            }
        )
        self.assertEqual([], section_codes)
        self.assert_no_finding(payload, "SECTION-ACCEPTANCE")

    def test_self_test_json_mode_returns_structured_success(self) -> None:
        completed, payload = self.run_json_command(
            [sys.executable, str(SCRIPT), "--self-test", "--format", "json"]
        )
        self.assertEqual(0, completed.returncode)
        self.assertEqual(
            {
                "schema_version",
                "tool_version",
                "contract_version",
                "result",
                "exit_code",
                "checks",
                "failures",
            },
            set(payload),
        )
        self.assertEqual(SCHEMA_VERSION, payload["schema_version"])
        self.assertEqual(TOOL_VERSION, payload["tool_version"])
        self.assertEqual(CONTRACT_VERSION, payload["contract_version"])
        self.assertEqual("SELF_TEST_PASSED", payload["result"])
        self.assertEqual(0, payload["exit_code"])
        self.assertGreater(payload["checks"], 0)
        self.assertEqual([], payload["failures"])

    def test_invalid_enum_in_json_mode_returns_structured_tool_error(self) -> None:
        completed, payload = self.run_json_command(
            [
                sys.executable,
                str(SCRIPT),
                "--doc-type",
                "not-a-document-type",
                "--format",
                "json",
            ]
        )
        self.assertEqual(2, completed.returncode)
        self.assertEqual(
            {"schema_version", "tool_version", "contract_version", "result", "exit_code", "error"},
            set(payload),
        )
        self.assertEqual(SCHEMA_VERSION, payload["schema_version"])
        self.assertEqual(TOOL_VERSION, payload["tool_version"])
        self.assertEqual(CONTRACT_VERSION, payload["contract_version"])
        self.assertEqual("TOOL_ERROR", payload["result"])
        self.assertEqual(2, payload["exit_code"])
        self.assertIn("unsupported --doc-type", payload["error"])

    def test_non_utf8_source_prd_returns_structured_tool_error(self) -> None:
        document = self.write("spec.md", build_spec())
        source = self.temp_root / "source-prd.md"
        source.write_bytes(b"\xff\xfe\xfa\x80")
        completed, payload = self.run_json_command(
            [
                sys.executable,
                str(SCRIPT),
                str(document),
                "--doc-type",
                "feature-spec",
                "--stage",
                "design-plan",
                "--source-prd",
                str(source),
                "--format",
                "json",
            ]
        )
        self.assertEqual(2, completed.returncode)
        self.assertEqual(
            {
                "schema_version",
                "tool_version",
                "contract_version",
                "result",
                "exit_code",
                "error",
            },
            set(payload),
        )
        self.assertEqual(SCHEMA_VERSION, payload["schema_version"])
        self.assertEqual(TOOL_VERSION, payload["tool_version"])
        self.assertEqual(CONTRACT_VERSION, payload["contract_version"])
        self.assertEqual("TOOL_ERROR", payload["result"])
        self.assertEqual(2, payload["exit_code"])
        self.assertTrue(payload["error"])

    def test_raw_html_block_cannot_supply_prd_structure(self) -> None:
        document = "# 产品需求文档\n\n<script>\n" + build_prd() + "</script>\n"
        _, payload = self.run_guard(document, doc_type="prd", stage="review")
        self.assert_blocked_by(payload, "SECTION-BACKGROUND", "SECTION-SCOPE")

    def test_inline_code_comment_markers_do_not_hide_visible_placeholder(self) -> None:
        document = build_prd().replace(
            "当前人工流程存在重复录入，本次文档定义可验证的处理边界。",
            "系统字面量 `<!--` 只是示例。\nTODO: 关键业务规则仍未收口。\n字面量 `-->` 结束。",
        )
        _, payload = self.run_guard(document, doc_type="prd", stage="review")
        self.assert_blocked_by(payload, "DOC-PLACEHOLDER")

    def test_four_space_indented_tables_do_not_count_as_structure(self) -> None:
        version_table = markdown_table(
            ["版本", "作者", "更新时间", "变更说明", "文档状态"],
            [("V1.0", "产品", "2026-08-06", "首次确认", "已确认")],
        )
        indented = "\n".join("    " + line for line in version_table.splitlines())
        document = build_prd().replace(version_table, indented)
        _, payload = self.run_guard(document, doc_type="prd", stage="design-plan")
        self.assert_blocked_by(payload, "PRD-VERSION-TABLE")

    def test_invalid_backtick_fence_info_does_not_hide_placeholder(self) -> None:
        document = build_prd().replace(
            "## 需求背景",
            "```bad`info\nTODO: 规则仍未收口。\n```\n\n## 需求背景",
        )
        _, payload = self.run_guard(document, doc_type="prd", stage="review")
        self.assert_blocked_by(payload, "DOC-PLACEHOLDER")

    def test_postposed_and_prefix_status_negations_are_not_design_ready(self) -> None:
        for status in ("交接版尚未达成", "非交接版"):
            with self.subTest(status=status):
                document = build_prd().replace(
                    "# 智能处理产品需求文档\n\n",
                    f"# 智能处理产品需求文档\n\n当前状态：{status}\n\n",
                )
                _, payload = self.run_guard(document, doc_type="prd", stage="design-plan")
                self.assert_blocked_by(payload, "DOC-STATUS-NEGATED")
                self.assertFalse(payload["transition_eligible"])

    def test_status_example_in_prose_does_not_override_version_status(self) -> None:
        document = build_prd(
            version_rows=[("V1.0", "产品", "2026-08-06", "提交评审", "待研发评审")],
            review_status="待评审",
            review_evidence="REV-PENDING",
        ).replace(
            "当前人工流程存在重复录入，本次文档定义可验证的处理边界。",
            "示例句中的“当前状态：已确认”不是结构化当前状态。",
        )
        _, payload = self.run_guard(document, doc_type="prd", stage="design-plan")
        self.assertEqual("待研发评审", payload["detected_status"])
        self.assertFalse(payload["transition_eligible"])

    def test_opaque_source_identifier_is_not_design_plan_verifiable(self) -> None:
        spec = build_spec().replace("- 来源 PRD：source-prd.md", "- 来源 PRD：DOC-OLD")
        _, payload = self.run_guard(
            spec, doc_type="feature-spec", stage="design-plan", source_content=build_prd()
        )
        self.assert_blocked_by(payload, "SOURCE-PRD-DOCUMENT-UNVERIFIABLE")

    def test_reference_style_source_link_must_resolve_to_supplied_file(self) -> None:
        spec = build_spec().replace(
            "- 来源 PRD：source-prd.md", "- 来源 PRD：[错误来源][src]"
        ) + "\n[src]: archive/wrong-source.md\n"
        _, payload = self.run_guard(
            spec, doc_type="feature-spec", stage="design-plan", source_content=build_prd()
        )
        self.assert_blocked_by(payload, "SOURCE-PRD-DOCUMENT-MISMATCH")

    def test_excluded_trace_row_cannot_carry_or_trace_requirement(self) -> None:
        trace = markdown_table(
            ["PRD 条目", "去向", "Spec 需求", "验收", "Test/Eval", "状态或阻塞项"],
            [("F01", "EXCLUDED", "REQ-F01-01", "N/A", "N/A", "业务决定排除")],
        )
        _, payload = self.run_guard(
            build_spec(trace_body=trace),
            doc_type="feature-spec",
            stage="design-plan",
            source_content=build_prd(),
        )
        self.assert_blocked_by(payload, "SPEC-TRACE-DESTINATION-CONFLICT", "SPEC-TRACE-REQ-MISSING")

    def test_trace_rejects_unknown_source_and_wrong_source_version(self) -> None:
        cases = [
            (
                markdown_table(
                    ["PRD 条目", "去向", "Spec 需求", "验收", "Test/Eval", "状态或阻塞项"],
                    [
                        ("F01", "REQ", "REQ-F01-01", "AC-F01-01", "TEST-F01-01", "已确认"),
                        ("F99", "EXCLUDED", "-", "-", "-", "不在本期"),
                    ],
                ),
                "SPEC-TRACE-UNKNOWN-SOURCE",
            ),
            (
                markdown_table(
                    ["PRD 版本与条目", "去向", "Spec 需求", "验收", "Test/Eval", "状态或阻塞项"],
                    [("V999；F01", "REQ", "REQ-F01-01", "AC-F01-01", "TEST-F01-01", "已确认")],
                ),
                "SPEC-TRACE-VERSION-MISMATCH",
            ),
        ]
        for trace, code in cases:
            with self.subTest(code=code):
                _, payload = self.run_guard(
                    build_spec(trace_body=trace),
                    doc_type="feature-spec",
                    stage="design-plan",
                    source_content=build_prd(),
                )
                self.assert_blocked_by(payload, code)

    def test_trace_destination_must_be_an_exact_allowed_value(self) -> None:
        trace = markdown_table(
            ["PRD 条目", "去向", "Spec 需求", "验收", "Test/Eval", "状态或阻塞项"],
            [("F01", "NOT REQ", "REQ-F01-01", "AC-F01-01", "TEST-F01-01", "已确认")],
        )
        _, payload = self.run_guard(
            build_spec(trace_body=trace),
            doc_type="feature-spec",
            stage="design-plan",
            source_content=build_prd(),
        )
        self.assert_blocked_by(payload, "SPEC-TRACE-MISSING-TARGET")

    def test_multiple_candidate_trace_tables_are_ambiguous(self) -> None:
        second = markdown_table(
            ["PRD 条目", "去向", "Spec 需求", "验收", "Test/Eval", "状态或阻塞项"],
            [("F01", "EXCLUDED", "-", "-", "-", "历史排除")],
        )
        spec = build_spec() + f"\n### 历史追踪矩阵\n{second}\n"
        _, payload = self.run_guard(
            spec, doc_type="feature-spec", stage="design-plan", source_content=build_prd()
        )
        self.assert_blocked_by(payload, "SPEC-TRACE-MULTIPLE")

    def test_requirement_metadata_cannot_be_inherited_from_acceptance_child(self) -> None:
        spec = build_spec(ac_body=(
            "- PRD 来源：V1.0；F01\n- 确认状态：已确认\n- 验收映射：AC-F01-01\n"
            "- Test / Eval 映射：TEST-F01-01\n- Given：授权用户提交有效请求\n"
            "- When：系统处理请求\n- Then：只创建一条记录"
        ))
        for line in (
            "- PRD 来源：V1.0；F01\n",
            "- 确认状态：已确认\n",
            "- 验收映射：AC-F01-01\n",
            "- Test / Eval 映射：TEST-F01-01\n",
        ):
            spec = spec.replace(line, "", 1)
        _, payload = self.run_guard(
            spec, doc_type="feature-spec", stage="design-plan", source_content=build_prd()
        )
        self.assert_blocked_by(payload, "SPEC-REQ-SOURCE", "SPEC-REQ-AC", "SPEC-REQ-TEST")

    def test_acceptance_pending_value_is_unresolved(self) -> None:
        spec = build_spec(ac_body="- Given：待定\n- When：系统处理请求\n- Then：只创建一条记录")
        _, payload = self.run_guard(
            spec, doc_type="feature-spec", stage="design-plan", source_content=build_prd()
        )
        self.assert_blocked_by(payload, "SPEC-AC-EMPTY")

    def test_negated_test_actions_and_keyword_only_heading_are_not_executable(self) -> None:
        cases = [
            build_spec(test_body="不执行任何输入，也不断言预期结果。"),
            build_spec(test_body="").replace("TEST-F01-01 幂等性测试", "TEST-F01-01 输入与预期结果"),
        ]
        for spec in cases:
            _, payload = self.run_guard(
                spec, doc_type="feature-spec", stage="design-plan", source_content=build_prd()
            )
            self.assert_blocked_by(payload, "SPEC-TEST-EMPTY")

    def test_question_mark_does_not_close_unknown_in_table_or_heading(self) -> None:
        analysis = build_complete_analysis(conclusion_line="当前仅形成评审输入。") + (
            "\n## 待确认事项\n"
            + markdown_table(
                ["ID", "问题", "未确认影响", "状态"],
                [("OQ-BIZ-01", "-", "-", "已确认？")],
            )
        )
        _, analysis_payload = self.run_guard(
            analysis, doc_type="requirement-analysis", stage="review"
        )
        self.assert_blocked_by(analysis_payload, "DOC-OQ-INCOMPLETE")

        spec = build_spec(oq_line="### OQ-BIZ-01 状态：已确认？", spec_status="评审用 Spec")
        _, spec_payload = self.run_guard(
            spec, doc_type="feature-spec", stage="review", source_content=build_prd()
        )
        self.assert_blocked_by(spec_payload, "SPEC-OQ-INCOMPLETE")

    def test_invalid_custom_document_type_slug_is_a_tool_error(self) -> None:
        contract = json.loads(DEFAULT_CONTRACT.read_text(encoding="utf-8"))
        contract["document_types"]["Alien!"] = contract["document_types"].pop("prd")
        path = self.write("bad-type-contract.json", json.dumps(contract, ensure_ascii=False))
        document = self.write("alien.md", "# Alien\n")
        completed, payload = self.run_json_command(
            [sys.executable, str(SCRIPT), str(document), "--contract", str(path), "--format", "json"]
        )
        self.assertEqual(2, completed.returncode)
        self.assertEqual("TOOL_ERROR", payload["result"])

    def test_three_space_indented_atx_headings_are_valid(self) -> None:
        document = "\n".join(
            ("   " + line if re.match(r"^#{1,6}\s", line) else line)
            for line in build_prd().splitlines()
        )
        _, payload = self.run_guard(document, doc_type="prd", stage="design-plan")
        missing_sections = {
            finding["code"] for finding in payload["findings"] if finding["code"].startswith("SECTION-")
        }
        self.assertEqual(set(), missing_sections)
        self.assert_no_finding(payload, "PRD-STABLE-ID")

    def test_duplicate_semantic_version_with_conflicting_status_is_blocked(self) -> None:
        document = build_prd(
            version_rows=[
                ("V1.0", "产品", "2026-08-06", "确认", "已确认"),
                ("1.0", "产品", "2026-08-06", "回退评审", "待研发评审"),
            ]
        )
        _, payload = self.run_guard(document, doc_type="prd", stage="design-plan")
        self.assert_blocked_by(payload, "DOC-VERSION-DUPLICATE-CONFLICT")

    def test_confirmation_field_cannot_mix_unconfirmed_fact_with_temporary_confirmed_label(self) -> None:
        spec = build_spec().replace(
            "- 确认状态：已确认",
            "- 确认状态：尚未得到产品确认；字段暂写“已确认”",
        )
        _, payload = self.run_guard(
            spec, doc_type="feature-spec", stage="design-plan", source_content=build_prd()
        )
        self.assert_blocked_by(payload, "SPEC-REQ-CONFIRMATION")

    def test_multiline_code_span_comment_marker_cannot_hide_visible_placeholder(self) -> None:
        for middle in (
            "代码跨度结束",
            "| 这不是表格，也不会中断当前段落\n代码跨度结束",
            "<span>\n代码跨度结束",
            "2. 这不是可中断段落的有序列表起始项\n代码跨度结束",
        ):
            document = build_prd().replace(
                "当前人工流程存在重复录入，本次文档定义可验证的处理边界。",
                f"系统字面量 `<!--\n{middle}`，TODO: 关键业务规则仍未收口。\n"
                "系统字面量 `-->` 表示另一个转义示例。",
            )
            with self.subTest(middle=middle):
                _, payload = self.run_guard(document, doc_type="prd", stage="review")
                self.assert_blocked_by(payload, "DOC-PLACEHOLDER")

    def test_cdata_raw_html_block_cannot_supply_prd_structure(self) -> None:
        document = "<![CDATA[\n" + build_prd() + "]]>\n"
        _, payload = self.run_guard(document, doc_type="prd", stage="review")
        self.assert_blocked_by(payload, "SECTION-BACKGROUND", "PRD-STABLE-ID")

    def test_other_commonmark_raw_html_blocks_cannot_supply_prd_structure(self) -> None:
        wrappers = [
            ("<?pm-guard", "?>"),
            ("<!DOCTYPE", ">"),
            ("<custom-pm-block>", ""),
        ]
        for index, (opening, closing) in enumerate(wrappers):
            body = build_prd()
            if opening == "<custom-pm-block>":
                body = body.replace("\n\n", "\n")
            document = f"{opening}\n{body}{closing}\n\n"
            with self.subTest(opening=opening):
                _, payload = self.run_guard(
                    document,
                    doc_type="prd",
                    stage="review",
                )
                self.assert_blocked_by(payload, "SECTION-BACKGROUND", "PRD-STABLE-ID")

    def test_cdata_source_cannot_support_design_plan_spec(self) -> None:
        source = "<![CDATA[\n" + build_prd() + "]]>\n"
        _, payload = self.run_guard(
            build_spec(),
            doc_type="feature-spec",
            stage="design-plan",
            source_content=source,
        )
        self.assert_blocked_by(payload, "SOURCE-PRD-TYPE")

    def test_cdata_trace_table_does_not_count_as_traceability(self) -> None:
        hidden_trace = "<![CDATA[\n" + markdown_table(
            ["PRD 条目", "去向", "Spec 需求", "验收", "Test/Eval", "状态或阻塞项"],
            [("F01", "REQ", "REQ-F01-01", "AC-F01-01", "TEST-F01-01", "已确认")],
        ) + "\n]]>"
        _, payload = self.run_guard(
            build_spec(trace_body=hidden_trace),
            doc_type="feature-spec",
            stage="design-plan",
            source_content=build_prd(),
        )
        self.assert_blocked_by(payload, "SECTION-TRACEABILITY")

    def test_indented_line_after_paragraph_remains_visible_commonmark_text(self) -> None:
        document = build_prd().replace(
            "当前人工流程存在重复录入，本次文档定义可验证的处理边界。",
            "当前人工流程存在重复录入，本次文档定义可验证的处理边界。\n"
            "    TODO: 关键业务规则仍未收口。",
        )
        _, payload = self.run_guard(document, doc_type="prd", stage="review")
        self.assert_blocked_by(payload, "DOC-PLACEHOLDER")


if __name__ == "__main__":
    unittest.main(verbosity=2)
