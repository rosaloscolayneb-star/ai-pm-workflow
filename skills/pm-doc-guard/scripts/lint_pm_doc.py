#!/usr/bin/env python3
"""Deterministic lint checks for AI PM requirement and spec Markdown files."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import tempfile
from collections import Counter
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Iterable

SCRIPT_DIRECTORY = Path(__file__).resolve().parent
if str(SCRIPT_DIRECTORY) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIRECTORY))

from markdown_guard import (  # noqa: E402 - support direct script and file-based imports
    Heading,
    Table,
    heading_contexts,
    is_separator_row,
    mask_fenced_code,
    normalize_text,
    parse_headings,
    parse_tables,
    read_utf8,
    split_table_row,
)


SEVERITY_RANK = {"ERROR": 0, "WARNING": 1, "INFO": 2}
STAGES = ("auto", "draft", "review", "design-plan")
SCHEMA_VERSION = "1.0"
TOOL_VERSION = "2.0.0"
STAGE_RANK = {"draft": 0, "review": 1, "design-plan": 2}
DEFAULT_NEGATION_MARKERS = ("不得", "不能", "不代表", "尚未", "未通过", "没有")


@dataclass(frozen=True)
class Finding:
    severity: str
    code: str
    message: str
    line: int | None = None
    suggestion: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {key: value for key, value in asdict(self).items() if value is not None}


def load_contract(path: Path) -> dict[str, Any]:
    data = json.loads(read_utf8(path))
    if not isinstance(data, dict):
        raise ValueError("contract must be a JSON object")
    if not re.fullmatch(r"\d+\.\d+\.\d+", str(data.get("contract_version", ""))):
        raise ValueError("contract_version must use semantic version format")
    if data.get("output_schema") not in (None, "lint-result-schema.json"):
        raise ValueError("contract output_schema must be lint-result-schema.json")
    document_types = data.get("document_types")
    if not isinstance(document_types, dict) or not document_types:
        raise ValueError("contract must contain at least one document type")
    for doc_type, settings in document_types.items():
        if not isinstance(doc_type, str) or not re.fullmatch(r"[a-z0-9][a-z0-9-]*", doc_type):
            raise ValueError(f"document type name is not a stable slug: {doc_type!r}")
        if not isinstance(settings, dict) or not isinstance(settings.get("sections"), list):
            raise ValueError(f"document type {doc_type} must contain a sections list")
        if not isinstance(settings.get("detect_terms"), list) or not all(
            isinstance(value, str) and value.strip() for value in settings["detect_terms"]
        ):
            raise ValueError(f"document type {doc_type} must contain valid detect_terms")
        for section in settings["sections"]:
            if (
                not isinstance(section, dict)
                or not isinstance(section.get("code"), str)
                or not re.fullmatch(r"[A-Z][A-Z0-9-]+", section["code"])
                or not isinstance(section.get("name"), str)
                or not section["name"].strip()
                or not isinstance(section.get("aliases"), list)
                or not section["aliases"]
                or not all(isinstance(value, str) and value.strip() for value in section["aliases"])
            ):
                raise ValueError(f"document type {doc_type} contains an invalid section rule")
            severity = section.get("severity", {})
            if not isinstance(severity, dict) or any(
                value not in SEVERITY_RANK for value in severity.values()
            ):
                raise ValueError(f"document type {doc_type} contains an invalid section severity")
    status_terms = data.get("status_terms")
    if not isinstance(status_terms, list) or not status_terms:
        raise ValueError("contract must contain status_terms")
    for item in status_terms:
        if not isinstance(item, dict) or item.get("stage") not in STAGE_RANK or not item.get("term"):
            raise ValueError("contract contains an invalid status term")
    if data.get("stage_order") != ["draft", "review", "design-plan"]:
        raise ValueError("contract stage_order must be draft, review, design-plan")
    if not isinstance(data.get("unresolved_values"), list) or not data["unresolved_values"]:
        raise ValueError("contract must contain unresolved_values")
    # v2 introduced configurable negation markers.  Preserve compatibility
    # with valid v1 custom contracts by upgrading an omitted field in memory.
    data.setdefault("negation_markers", list(DEFAULT_NEGATION_MARKERS))
    if not isinstance(data.get("negation_markers"), list) or not all(
        isinstance(value, str) and value for value in data["negation_markers"]
    ):
        raise ValueError("contract must contain valid negation_markers")
    if data.get("trace_destinations") != ["REQ", "OQ", "HYP", "EXCLUDED"]:
        raise ValueError("contract trace_destinations are invalid")
    transition_rules = data.get("transition_rules")
    if not isinstance(transition_rules, dict):
        raise ValueError("contract transition_rules must be an object")
    feature_transitions = transition_rules.get("feature-spec")
    if not isinstance(feature_transitions, dict):
        raise ValueError("contract transition_rules.feature-spec must be an object")
    for transition_stage, rule in feature_transitions.items():
        if transition_stage not in STAGE_RANK or not isinstance(rule, dict):
            raise ValueError("contract contains an invalid feature-spec transition rule")
        if "allowed_source_stages" in rule and (
            not isinstance(rule["allowed_source_stages"], list)
            or any(stage not in STAGE_RANK for stage in rule["allowed_source_stages"])
        ):
            raise ValueError("contract allowed_source_stages are invalid")
        if "approval_evidence_required" in rule and type(rule["approval_evidence_required"]) is not bool:
            raise ValueError("contract approval_evidence_required must be boolean")
    return data


def detect_doc_type(
    text: str,
    headings: list[Heading],
    path: Path,
    contract: dict[str, Any],
) -> tuple[str, dict[str, int]]:
    heading_text = "\n".join(heading.title for heading in headings)
    sample = f"{path.name}\n{heading_text}\n{text[:4000]}".lower()
    scores: dict[str, int] = {}
    for doc_type, settings in contract["document_types"].items():
        score = 0
        for term in settings.get("detect_terms", []):
            lowered = term.lower()
            if lowered in heading_text.lower():
                score += 3
            elif lowered in sample:
                score += 1
        if doc_type == "feature-spec" and "spec" in path.stem.lower():
            score += 2
        if doc_type == "requirement-analysis" and "analysis" in path.stem.lower():
            score += 2
        if doc_type == "prd" and "prd" in path.stem.lower():
            score += 2
        scores[doc_type] = score
    winner = max(scores, key=scores.get)
    return winner, scores


def find_version_table(tables: list[Table]) -> Table | None:
    for table in tables:
        normalized = [normalize_text(header) for header in table.headers]
        if "版本" in normalized and any("文档状态" in value for value in normalized):
            return table
    return None


def parse_version(value: str) -> tuple[int, ...] | None:
    match = re.fullmatch(r"[vV]?(\d+(?:\.\d+)*)", value.strip())
    return tuple(int(part) for part in match.group(1).split(".")) if match else None


def current_version_row(table: Table) -> tuple[int, list[str]] | None:
    if not table.rows:
        return None
    normalized = [normalize_text(header) for header in table.headers]
    if "版本" not in normalized:
        return table.rows[-1]
    version_index = normalized.index("版本")
    ranked: list[tuple[tuple[int, ...], int, list[str]]] = []
    for line, cells in table.rows:
        if version_index >= len(cells):
            continue
        version = parse_version(cells[version_index])
        if version is not None:
            ranked.append((version, line, cells))
    if ranked:
        _, line, cells = max(ranked, key=lambda item: item[0])
        return line, cells
    return table.rows[-1]


def version_table_conflicts(table: Table) -> list[tuple[str, list[int], list[str]]]:
    normalized = [normalize_text(header) for header in table.headers]
    if "版本" not in normalized or not any("文档状态" in value for value in normalized):
        return []
    version_index = normalized.index("版本")
    status_index = next(index for index, value in enumerate(normalized) if "文档状态" in value)
    rows: dict[tuple[int, ...], list[tuple[int, str, str]]] = {}
    for line, cells in table.rows:
        if version_index >= len(cells):
            continue
        parsed = parse_version(cells[version_index])
        if parsed is None:
            continue
        rows.setdefault(parsed, []).append(
            (
                line,
                cells[version_index].strip(),
                table_cell(cells, status_index).strip(),
            )
        )
    return [
        (values[0][1], [line for line, _, _ in values], unique_statuses)
        for values in rows.values()
        if len(values) > 1
        and len(unique_statuses := list(dict.fromkeys(status for _, _, status in values))) > 1
    ]


def extract_current_version(tables: list[Table]) -> tuple[str | None, int | None]:
    table = find_version_table(tables)
    if not table:
        return None, None
    normalized = [normalize_text(header) for header in table.headers]
    if "版本" not in normalized or not (row := current_version_row(table)):
        return None, None
    line, cells = row
    index = normalized.index("版本")
    return (cells[index].strip(), line) if index < len(cells) else (None, line)


def extract_inline_status(lines: list[str]) -> tuple[str | None, int | None]:
    field_pattern = re.compile(
        r"^\s{0,3}(?:[-*+]\s+)?(?:\*{1,2}|__)?(?:文档状态|当前状态|Spec\s*状态)"
        r"(?:\*{1,2}|__)?\s*[：:]\s*(.+?)\s*$",
        re.I,
    )
    for index, line in enumerate(lines[:120], start=1):
        cleaned = re.sub(r"(?:\*\*|__)(.+?)(?:\*\*|__)", r"\1", line)
        cells = split_table_row(cleaned) if "|" in cleaned else []
        if len(cells) >= 2 and normalize_text(cells[0]) in {"文档状态", "当前状态", "spec状态"}:
            return cells[1].strip(), index
        field_match = field_pattern.match(cleaned)
        if field_match:
            return field_match.group(1).strip().strip("|"), index
    return None, None


def extract_version_status(tables: list[Table]) -> tuple[str | None, int | None]:
    version_table = find_version_table(tables)
    if version_table and version_table.rows:
        normalized = [normalize_text(header) for header in version_table.headers]
        status_index = next(index for index, value in enumerate(normalized) if "文档状态" in value)
        selected = current_version_row(version_table)
        if not selected:
            return None, None
        line, cells = selected
        if status_index < len(cells):
            return cells[status_index].strip(), line
    return None, None


def extract_explicit_status(lines: list[str], tables: list[Table]) -> tuple[str | None, int | None]:
    inline_status = extract_inline_status(lines)
    return inline_status if inline_status[0] is not None else extract_version_status(tables)


def status_term_is_negated(status: str, start: int) -> bool:
    before = status[max(0, start - 12) : start]
    after = status[start : start + 30]
    return bool(
        re.search(
            r"(?:尚未|还未|并未|未曾|没有|未|非|不(?:是|属于|处于))"
            r"(?:进入|达到|成为|完成|获得|通过)?\s*$",
            before,
        )
        or re.search(r"^(?:交接版|评审后封版|已确认|可进入\s*Design/Plan).{0,8}(?:尚未|还未|未|并非|不是).{0,6}(?:达成|完成|成立|生效|确认)", after, re.I)
    )


def status_has_internal_conflict(status: str | None, contract: dict[str, Any]) -> bool:
    if not status:
        return False
    stage, terms = stage_for_status(status, contract)
    negative_fact = re.search(
        r"尚未(?:得到|获得|完成|通过)?[^；;，,]{0,12}(?:确认|批准|评审)|"
        r"(?:未通过|未批准|待评审|评审未开始)",
        status,
    )
    return bool(stage == "design-plan" and terms and negative_fact)


def negated_status_terms(status: str | None, contract: dict[str, Any]) -> list[str]:
    if not status:
        return []
    result: list[str] = []
    lowered = status.lower()
    for item in contract.get("status_terms", []):
        term = item["term"]
        cursor = 0
        while (start := lowered.find(term.lower(), cursor)) >= 0:
            if status_term_is_negated(status, start):
                result.append(term)
            cursor = start + len(term)
    return list(dict.fromkeys(result))


def stage_for_status(status: str | None, contract: dict[str, Any]) -> tuple[str | None, list[str]]:
    if not status:
        return None, []
    stages: list[str] = []
    terms: list[str] = []
    for item in contract.get("status_terms", []):
        lowered_term = item["term"].lower()
        cursor = 0
        while (start := status.lower().find(lowered_term, cursor)) >= 0:
            if not status_term_is_negated(status, start):
                stages.append(item["stage"])
                terms.append(item["term"])
                break
            cursor = start + len(lowered_term)
    unique = list(dict.fromkeys(stages))
    return (unique[0] if len(unique) == 1 else None), terms


def section_present(headings: list[Heading], aliases: list[str]) -> bool:
    normalized_aliases = [normalize_text(alias) for alias in aliases]
    return any(
        alias == heading.normalized or alias in heading.normalized
        for heading in headings
        for alias in normalized_aliases
        if heading.level >= 2 and alias and heading.normalized
    )


def modeled_unknown_is_closed(value: str) -> bool:
    closed = r"已确认|已解决|已关闭|关闭完成|不再阻塞|无需处理"
    for match in re.finditer(r"(?:状态|结论|处理状态|关闭状态)\s*[：:]\s*([^；;\n]+)", value):
        candidate = match.group(1).strip()
        if not re.search(r"[?？]|是否|尚未|未确认|待确认", candidate) and re.fullmatch(
            rf"(?:{closed})(?:[。.!！]?)", candidate
        ):
            return True
    return bool(
        re.search(rf"(?:本项|该问题|该事项)\s*(?:{closed})(?:[。.!！]|$)", value)
        and not re.search(r"(?:本项|该问题|该事项).{0,8}[?？]", value)
    )


def modeled_unknown_block(
    line_number: int, lines: list[str], headings: list[Heading]
) -> str:
    candidates = [heading for heading in headings if heading.line <= line_number]
    if candidates:
        nearest = max(candidates, key=lambda heading: heading.line)
        if re.search(r"\b(?:OQ|HYP|CONFLICT)-[A-Z0-9-]+\b", nearest.title, re.I):
            return heading_block(lines, headings, nearest)
    start = max(0, line_number - 1)
    collected = [lines[start]]
    for cursor in range(start + 1, min(len(lines), start + 8)):
        value = lines[cursor]
        if re.match(r"^#{1,6}\s", value) or re.search(
            r"\b(?:OQ|HYP|CONFLICT)-[A-Z0-9-]+\b", value, re.I
        ):
            break
        if value.strip() and not re.match(r"^\s+(?:[-*]\s*)?", value):
            break
        collected.append(value)
    return "\n".join(collected)


def add_placeholder_findings(
    findings: list[Finding],
    lines: list[str],
    headings: list[Heading],
    contexts: list[str],
    stage: str,
    contract: dict[str, Any],
) -> None:
    severity = "WARNING" if stage == "draft" else "ERROR"
    literals = contract.get("placeholder_literals", [])
    angle_terms = contract.get("placeholder_angle_terms", [])
    modeled_unknown = re.compile(r"\b(?:OQ|HYP|CONFLICT)-[A-Z0-9-]+\b", re.I)
    impact_marker = re.compile(r"影响|阻塞|冻结|不影响|最晚|决策阶段|评审前|发布前|上线前", re.I)
    for index, (line, context) in enumerate(zip(lines, contexts), start=1):
        found = next((value for value in literals if value.lower() in line.lower()), None)
        item_block = modeled_unknown_block(index, lines, headings)
        if (
            found in {"待提供", "待补充", "待填写"}
            and modeled_unknown.search(f"{context}\n{item_block}")
            and impact_marker.search(item_block)
        ):
            found = None
        if found:
            findings.append(
                Finding(
                    severity,
                    "DOC-PLACEHOLDER",
                    f"存在未收口占位内容：{found}",
                    index,
                    "回填真实内容，或改为带影响和决策阶段的 OQ-*。",
                )
            )
        for match in re.finditer(r"<([^>\n]{1,60})>", line):
            value = match.group(1)
            if any(term in value for term in angle_terms):
                findings.append(
                    Finding(
                        severity,
                        "DOC-ANGLE-PLACEHOLDER",
                        f"存在模板占位符：<{value}>",
                        index,
                        "删除模板占位符，或记录为显式未知项。",
                    )
                )
                break


def add_empty_structured_findings(
    findings: list[Finding],
    lines: list[str],
    tables: list[Table],
    stage: str,
) -> None:
    severity = "WARNING" if stage == "draft" else "ERROR"
    field_pattern = re.compile(r"^\s*[-*]\s+(?:\*{1,2})?([^：:*]{1,40})(?:\*{1,2})?\s*[：:]\s*$")
    for index, line in enumerate(lines, start=1):
        match = field_pattern.match(line)
        if match:
            findings.append(
                Finding(
                    severity,
                    "DOC-EMPTY-FIELD",
                    f"结构化字段为空：{match.group(1).strip()}",
                    index,
                    "填写真实值，或使用带影响的待确认/OQ/N/A 说明。",
                )
            )
    for table in tables:
        for line, cells in table.rows:
            if len(cells) != len(table.headers):
                findings.append(
                    Finding(
                        severity,
                        "DOC-TABLE-COLUMN-MISMATCH",
                        f"表格数据列数 {len(cells)} 与表头列数 {len(table.headers)} 不一致。",
                        line,
                        "修复未转义的管道符或补齐缺失单元格。",
                    )
                )
            padded = cells + [""] * max(0, len(table.headers) - len(cells))
            missing = [
                table.headers[index]
                for index, value in enumerate(padded[: len(table.headers)])
                if not value.strip()
            ]
            if missing:
                findings.append(
                    Finding(
                        severity,
                        "DOC-EMPTY-TABLE-CELL",
                        f"表格数据行存在空字段：{', '.join(missing)}",
                        line,
                        "未知写成待定/待确认并说明影响；不适用写 N/A 和原因。",
                    )
                )


def add_unknown_item_findings(
    findings: list[Finding],
    lines: list[str],
    tables: list[Table],
    contexts: list[str],
    doc_type: str,
    stage: str,
    contract: dict[str, Any],
) -> None:
    code = "SPEC-OQ-INCOMPLETE" if doc_type == "feature-spec" else "DOC-OQ-INCOMPLETE"
    severity = "WARNING" if stage == "draft" else "ERROR"
    id_pattern = re.compile(r"\b(?:OQ|HYP|CONFLICT)-[A-Z0-9-]+\b", re.I)
    checked_lines: set[int] = set()
    headings = parse_headings(lines)

    for table in tables:
        id_index = table_header_index(table, ["ID", "编号"], contains=False)
        if id_index is None:
            id_index = table_header_index(table, ["编号", "问题编号", "事项编号"])
        question_index = table_header_index(table, ["待确认内容", "确认内容", "待确认事项", "问题", "未知项"])
        impact_index = table_header_index(table, ["未确认影响", "影响", "受影响范围"])
        stage_index = table_header_index(table, ["最晚决策阶段", "最晚决定阶段", "决策阶段", "最晚确认阶段"])
        status_index = table_header_index(table, ["状态", "结论或状态", "评审状态"])
        if id_index is None:
            continue
        for line, cells in table.rows:
            identifier = table_cell(cells, id_index)
            if not id_pattern.search(identifier):
                continue
            checked_lines.add(line)
            status_value = table_cell(cells, status_index)
            if modeled_unknown_is_closed(f"状态：{status_value}"):
                continue
            question = table_cell(cells, question_index)
            impact = table_cell(cells, impact_index)
            decision_stage = table_cell(cells, stage_index)
            missing: list[str] = []
            if question_index is None or value_is_unresolved(question, contract):
                missing.append("待确认问题")
            if impact_index is None or value_is_unresolved(impact, contract):
                missing.append("未确认影响")
            if doc_type == "feature-spec" and (stage_index is None or value_is_unresolved(decision_stage, contract)):
                missing.append("最晚决策阶段")
            if missing:
                findings.append(
                    Finding(
                        severity,
                        code,
                        f"{identifier.strip()} 未完整建模：缺少 {', '.join(missing)}。",
                        line,
                        "写清真实问题、影响、受影响需求和最晚决策阶段；已关闭则填写明确关闭状态。",
                    )
                )

    for index, line in enumerate(lines, start=1):
        if index in checked_lines or not (identifier_match := id_pattern.search(line)):
            continue
        item_text = modeled_unknown_block(index, lines, headings)
        if modeled_unknown_is_closed(item_text):
            continue
        context = contexts[index - 1] if index - 1 < len(contexts) else ""
        if not re.search(r"待确认|假设|冲突|open question|\bOQ\b", f"{context} {line}", re.I):
            continue
        item_match = id_pattern.search(item_text)
        after_id = item_text[item_match.end() :] if item_match else line[identifier_match.end() :]
        has_question = bool(
            re.search(r"[\u4e00-\u9fffA-Za-z0-9]{2,}", after_id)
            and not re.fullmatch(r"[\s：:|;；,，.-]*(?:待提供|待补充|待填写|TBD|TBC)?[\s|;；,，.-]*", after_id, re.I)
        )
        has_impact = bool(re.search(r"影响|阻塞|冻结|不影响", item_text))
        has_stage = bool(re.search(r"最晚|决策阶段|评审前|Design|Plan|开发前|发布前|上线前", item_text, re.I))
        missing = []
        if not has_question:
            missing.append("待确认问题")
        if not has_impact:
            missing.append("未确认影响")
        if doc_type == "feature-spec" and not has_stage:
            missing.append("最晚决策阶段")
        if missing:
            findings.append(
                Finding(
                    severity,
                    code,
                    f"{identifier_match.group(0).upper()} 未完整建模：缺少 {', '.join(missing)}。",
                    index,
                    "补全未知项结构，或明确标记为已解决/已关闭。",
                )
            )


def extract_heading_ids(headings: list[Heading], pattern: str) -> list[tuple[str, int]]:
    result: list[tuple[str, int]] = []
    compiled = re.compile(pattern, re.I)
    for heading in headings:
        match = compiled.search(heading.title)
        if match:
            result.append((match.group(1).upper(), heading.line))
    return result


def add_duplicate_definition_findings(
    findings: list[Finding], definitions: list[tuple[str, int]], code: str
) -> None:
    locations: dict[str, list[int]] = {}
    for identifier, line in definitions:
        locations.setdefault(identifier, []).append(line)
    for identifier, lines in locations.items():
        if len(lines) > 1:
            findings.append(
                Finding(
                    "ERROR",
                    code,
                    f"{identifier} 被定义多次，位置：{', '.join(map(str, lines))}",
                    lines[1],
                    "保留一个主定义位置，其余位置只引用编号。",
                )
            )


def heading_block(lines: list[str], headings: list[Heading], target: Heading) -> str:
    end = len(lines) + 1
    found_target = False
    for heading in headings:
        if heading.line == target.line:
            found_target = True
            continue
        if found_target and heading.level <= target.level:
            end = heading.line
            break
    return "\n".join(lines[target.line - 1 : end - 1])


def heading_direct_block(lines: list[str], headings: list[Heading], target: Heading) -> str:
    """Return a heading and its direct body, excluding all nested heading blocks."""

    end = next(
        (heading.line for heading in headings if heading.line > target.line),
        len(lines) + 1,
    )
    return "\n".join(lines[target.line - 1 : end - 1])


def field_value(block: str, names: list[str]) -> str | None:
    alternatives = "|".join(re.escape(name) for name in names)
    pattern = re.compile(rf"^\s*(?:[-*]\s*)?(?:{alternatives})\s*[：:]\s*(.+)", re.I)
    for line in block.splitlines():
        cleaned = re.sub(r"(?:\*\*|__)(.+?)(?:\*\*|__)", r"\1", line)
        match = pattern.search(cleaned)
        if match:
            return match.group(1).strip()
    return None


def value_is_unresolved(value: str | None, contract: dict[str, Any]) -> bool:
    if not value:
        return True
    stripped = value.strip().strip("| ")
    unresolved_values = {str(item).strip().lower() for item in contract.get("unresolved_values", [])}
    if re.fullmatch(r"[-—–_/\\.]+", stripped) or stripped.lower() in unresolved_values:
        return True
    if any(literal.lower() in value.lower() for literal in contract.get("placeholder_literals", [])):
        return True
    if re.fullmatch(r"(?:待定|待确认|未知|未定义|待设计)(?:[。.!！]?)", stripped, re.I):
        return True
    return bool(re.search(r"<[^>]+>", value))


def table_header_index(table: Table, candidates: Iterable[str], contains: bool = True) -> int | None:
    normalized = [normalize_text(header) for header in table.headers]
    wanted = [normalize_text(value) for value in candidates]
    for index, header in enumerate(normalized):
        if any((value in header if contains else value == header) for value in wanted if value):
            return index
    return None


def table_cell(cells: list[str], index: int | None) -> str:
    return cells[index].strip() if index is not None and index < len(cells) else ""


def extract_named_value(
    lines: list[str],
    tables: list[Table],
    names: Iterable[str],
    limit: int = 180,
) -> tuple[str | None, int | None]:
    normalized_names = {normalize_text(name) for name in names}
    for index, line in enumerate(lines[:limit], start=1):
        cleaned = re.sub(r"(?:\*\*|__)(.+?)(?:\*\*|__)", r"\1", line)
        match = re.match(r"^\s*(?:[-*]\s*)?([^：:|]{1,50})\s*[：:]\s*(.+?)\s*$", cleaned)
        if match and normalize_text(match.group(1)) in normalized_names:
            return match.group(2).strip().strip("|"), index
    for table in tables:
        if table.line > limit:
            continue
        normalized_headers = [normalize_text(header) for header in table.headers]
        if len(table.headers) == 2 and (
            normalized_headers[0] in {"字段", "项目", "属性"}
            or normalized_headers[1] in {"内容", "值", "说明"}
        ):
            for line, cells in table.rows:
                if len(cells) >= 2 and normalize_text(cells[0]) in normalized_names:
                    return cells[1].strip(), line
    return None, None


def ids_in_text(value: str | None, prefix: str) -> list[str]:
    if not value:
        return []
    if prefix in {"F", "T"}:
        pattern = rf"\b{prefix}\d{{2,}}\b"
    else:
        pattern = rf"\b{re.escape(prefix)}-[A-Z0-9]+(?:-[A-Z0-9]+)*\b"
    return [match.upper() for match in re.findall(pattern, value, re.I)]


def meaningful_block(block: str) -> bool:
    for line in block.splitlines()[1:]:
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or is_separator_row(split_table_row(stripped)):
            continue
        if re.fullmatch(r"[-*|\s]+", stripped):
            continue
        return True
    return False


def heading_matches(headings: list[Heading], lines: list[str], pattern: str) -> bool:
    compiled = re.compile(pattern, re.I)
    return any(
        heading.level >= 2
        and compiled.search(heading.title)
        and meaningful_block(heading_block(lines, headings, heading))
        for heading in headings
    )


def equivalent_section_present(
    doc_type: str,
    section_code: str,
    aliases: list[str],
    lines: list[str],
    headings: list[Heading],
    tables: list[Table],
    contexts: list[str],
) -> bool:
    """Accept equivalent content structures while keeping H1 and empty headings out."""
    if section_present(headings, aliases):
        matching = [
            heading
            for heading in headings
            if heading.level >= 2
            and any(normalize_text(alias) in heading.normalized for alias in aliases)
        ]
        if any(meaningful_block(heading_block(lines, headings, heading)) for heading in matching):
            return True

    feature_headings = [
        heading
        for heading in headings
        if heading.level >= 2 and re.search(r"\b[FT]\d{2,}\b", heading.title, re.I)
    ]
    requirement_headings = [
        heading
        for heading in headings
        if heading.level >= 2 and re.search(r"\bREQ-[A-Z0-9]+(?:-[A-Z0-9]+)+\b", heading.title, re.I)
    ]
    cleaned_lines = [re.sub(r"(?:\*\*|__)(.+?)(?:\*\*|__)", r"\1", line) for line in lines]

    if doc_type == "prd":
        if section_code == "SECTION-BACKGROUND":
            return heading_matches(headings, lines, r"需求背景|业务背景|背景与目标|为什么做")
        if section_code == "SECTION-SCOPE":
            return heading_matches(headings, lines, r"需求范围|本期范围|范围与非目标|做什么")
        if section_code == "SECTION-FUNCTION-LIST":
            for table in tables:
                id_index = table_header_index(table, ["功能编号", "任务编号", "编号"])
                name_index = table_header_index(table, ["功能名称", "功能模块", "任务名称", "核心交付"])
                if id_index is not None and name_index is not None and any(
                    re.fullmatch(r"[FT]\d{2,}", table_cell(cells, id_index), re.I)
                    and not value_is_unresolved(table_cell(cells, name_index), {"placeholder_literals": []})
                    for _, cells in table.rows
                ):
                    return True
            return bool(feature_headings)
        if section_code == "SECTION-REQUIREMENTS":
            return any(meaningful_block(heading_block(lines, headings, heading)) for heading in feature_headings)
        if section_code == "SECTION-ACCEPTANCE":
            if heading_matches(headings, lines, r"验收|异常|失败替代|状态.*验收"):
                return True
            if any(re.search(r"(?:异常与验收|验收标准|失败替代)\s*[：:]\s*\S", line) for line in cleaned_lines):
                return True
            for table in tables:
                context = contexts[table.line - 1] if table.line - 1 < len(contexts) else ""
                if not re.search(r"\b[FT]\d{2,}\b", context, re.I):
                    continue
                has_acceptance = table_header_index(
                    table, ["验收", "可观察结果", "未通过处理"]
                ) is not None
                has_state_rules = (
                    table_header_index(table, ["状态 / 操作", "状态或操作", "状态", "操作"])
                    is not None
                    and table_header_index(table, ["产品规则", "规则", "结果"])
                    is not None
                )
                if table.rows and (has_acceptance or has_state_rules):
                    return True
            return False
        if section_code == "SECTION-REVIEW":
            if heading_matches(headings, lines, r"评审|交接|决策记录"):
                return True
            return any(
                table_header_index(table, ["评审对象", "评审状态", "评审结论"]) is not None
                for table in tables
            )

    if doc_type == "feature-spec":
        if section_code == "SECTION-METADATA":
            has_source = any("来源prd" in normalize_text(line) or "来源版本与状态" in normalize_text(line) for line in lines[:120])
            has_status = any("spec状态" in normalize_text(line) for line in lines[:120])
            return has_source and has_status
        if section_code == "SECTION-INTENT":
            return heading_matches(headings, lines, r"产品意图|问题与目标|目标与范围")
        if section_code == "SECTION-SCOPE":
            return heading_matches(headings, lines, r"(?:^|[\s.、])范围|范围与非目标|包含|不包含|非目标")
        if section_code == "SECTION-SCENARIOS":
            if heading_matches(headings, lines, r"用户场景|业务场景|使用场景|\bSCN-[A-Z0-9-]+"):
                return True
            joined = "\n".join(cleaned_lines)
            return all(re.search(rf"(?:^|\n)\s*(?:[-*]\s*)?{name}\s*[：:]\s*\S", joined, re.I) for name in ("角色", "触发", "预期结果"))
        if section_code == "SECTION-REQUIREMENTS":
            return any(meaningful_block(heading_block(lines, headings, heading)) for heading in requirement_headings)
        if section_code == "SECTION-TRACEABILITY":
            for table in tables:
                context = contexts[table.line - 1] if table.line - 1 < len(contexts) else ""
                has_source = table_header_index(table, ["PRD 条目", "PRD 版本与条目", "PRD来源"]) is not None
                has_destination = table_header_index(table, ["去向", "Spec 需求", "Spec需求"]) is not None
                if ("追踪" in context or has_source) and has_source and has_destination and table.rows:
                    return True
            return False

    return False


def add_prd_checks(
    findings: list[Finding],
    lines: list[str],
    headings: list[Heading],
    tables: list[Table],
    stage: str,
) -> None:
    version_table = find_version_table(tables)
    if not version_table:
        severity = "WARNING" if stage == "draft" else "ERROR"
        findings.append(
            Finding(
                severity,
                "PRD-VERSION-TABLE",
                "没有找到同时包含“版本”和“文档状态”的版本记录表。",
                suggestion="新增版本、作者、更新时间、变更说明和文档状态。",
            )
        )
    else:
        normalized = [normalize_text(header) for header in version_table.headers]
        required_headers = {
            "版本": "版本",
            "作者": "作者",
            "更新时间": "更新时间",
            "变更说明": "变更说明",
            "文档状态": "文档状态",
        }
        missing_headers = [label for key, label in required_headers.items() if key not in normalized]
        if missing_headers:
            severity = "WARNING" if stage == "draft" else "ERROR"
            findings.append(
                Finding(
                    severity,
                    "PRD-VERSION-COLUMNS",
                    f"版本记录缺少字段：{', '.join(missing_headers)}",
                    version_table.line,
                )
            )
        version_index = normalized.index("版本")
        if not version_table.rows:
            findings.append(Finding("ERROR", "PRD-VERSION-EMPTY", "版本记录表没有数据行。", version_table.line))
        else:
            selected = current_version_row(version_table)
            if not selected:
                findings.append(Finding("ERROR", "PRD-VERSION-EMPTY", "版本记录表没有可识别的数据行。", version_table.line))
                return
            line, cells = selected
            version_value = cells[version_index] if version_index < len(cells) else ""
            if not re.fullmatch(r"[vV]?\d+(?:\.\d+)*", version_value.strip()):
                findings.append(
                    Finding("WARNING", "PRD-VERSION-FORMAT", f"无法识别版本号：{version_value or '空'}", line)
                )

    feature_defs = extract_heading_ids(headings, r"\b([FT]\d{2,})\b")
    if not feature_defs:
        severity = "WARNING" if stage == "draft" else "ERROR"
        findings.append(
            Finding(
                severity,
                "PRD-STABLE-ID",
                "功能正文没有稳定的 F01/T01 类编号。",
                suggestion="为可独立评审和追踪的功能分配稳定编号。",
            )
        )
    add_duplicate_definition_findings(findings, feature_defs, "PRD-DUPLICATE-ID")

    list_ids: list[tuple[str, int]] = []
    invalid_list_ids: list[tuple[str, int]] = []
    for table in tables:
        normalized_headers = [normalize_text(header) for header in table.headers]
        id_index = next(
            (
                index
                for index, header in enumerate(normalized_headers)
                if header in {"功能编号", "编号", "功能id", "任务编号"}
            ),
            None,
        )
        if id_index is None:
            continue
        for line, cells in table.rows:
            if id_index >= len(cells):
                continue
            value = cells[id_index].strip().upper()
            if re.fullmatch(r"[FT]\d{2,}", value):
                list_ids.append((value, line))
            elif re.fullmatch(r"[FT]\d+", value):
                invalid_list_ids.append((value, line))
    for value, line in invalid_list_ids:
        findings.append(
            Finding("ERROR", "PRD-ID-FORMAT", f"功能编号格式不稳定：{value}", line, "使用 F01/T01 类编号。")
        )
    list_locations: dict[str, list[int]] = {}
    for identifier, line in list_ids:
        list_locations.setdefault(identifier, []).append(line)
    for identifier, locations in list_locations.items():
        if len(locations) > 1:
            findings.append(
                Finding("ERROR", "PRD-DUPLICATE-LIST-ID", f"功能清单重复定义 {identifier}。", locations[1])
            )
    if list_ids and feature_defs:
        list_set = {identifier for identifier, _ in list_ids}
        detail_set = {identifier for identifier, _ in feature_defs}
        missing_details = sorted(list_set - detail_set)
        missing_list = sorted(detail_set - list_set)
        severity = "WARNING" if stage == "draft" else "ERROR"
        if missing_details:
            findings.append(
                Finding(severity, "PRD-LIST-DETAIL-MISMATCH", f"功能清单存在但正文未定义：{', '.join(missing_details)}")
            )
        if missing_list:
            findings.append(
                Finding(severity, "PRD-DETAIL-LIST-MISMATCH", f"功能正文存在但清单未列出：{', '.join(missing_list)}")
            )


def add_spec_checks(
    findings: list[Finding],
    lines: list[str],
    headings: list[Heading],
    tables: list[Table],
    contexts: list[str],
    stage: str,
    contract: dict[str, Any],
    blocked_report: bool,
    source_prd: Path | None,
) -> None:
    source_document, source_document_line = extract_named_value(lines, tables, ["来源 PRD"])
    source_version_status, source_version_line = extract_named_value(
        lines, tables, ["来源版本与状态", "来源 PRD 版本与状态", "来源版本"]
    )
    conversion_scope, conversion_scope_line = extract_named_value(lines, tables, ["转换范围"])
    if value_is_unresolved(source_document, contract):
        severity = "WARNING" if stage == "draft" else "ERROR"
        findings.append(
            Finding(
                severity,
                "SPEC-SOURCE-DOCUMENT",
                "没有找到有效的来源 PRD 标识。",
                source_document_line,
                suggestion="记录唯一来源 PRD、版本、状态和转换范围。",
            )
        )
    if value_is_unresolved(source_version_status, contract):
        severity = "WARNING" if stage == "draft" else "ERROR"
        findings.append(
            Finding(
                severity,
                "SPEC-SOURCE-VERSION",
                "没有找到有效的来源 PRD 版本与状态。",
                source_version_line,
                "同时记录可识别版本号和来源状态。",
            )
        )
    if value_is_unresolved(conversion_scope, contract):
        scope_text = "\n".join(
            heading_block(lines, headings, heading)
            for heading in headings
            if heading.level >= 2 and re.search(r"范围", heading.title)
        )
        if not re.search(r"\b[FT]\d{2,}\b", scope_text, re.I):
            findings.append(
                Finding(
                    "ERROR" if stage == "design-plan" else "WARNING",
                    "SPEC-CONVERSION-SCOPE",
                    "没有找到可追溯的转换范围。",
                    conversion_scope_line,
                    "在元数据或范围章节列出本次转换的 F/T 编号。",
                )
            )
    transition_rule = (
        contract.get("transition_rules", {})
        .get("feature-spec", {})
        .get(stage, {})
    )
    if transition_rule.get("source_prd_required") and source_prd is None:
        findings.append(
            Finding(
                "ERROR",
                "SOURCE-PRD-REQUIRED",
                "Design/Plan 门槛必须通过 --source-prd 提供真实来源 PRD。",
                suggestion="传入来源文件后校验版本、状态、质量和逐项追踪。",
            )
        )

    requirement_defs = extract_heading_ids(headings, r"\b(REQ-[A-Z0-9]+(?:-[A-Z0-9]+)+)\b")
    acceptance_defs = extract_heading_ids(headings, r"\b(AC-[A-Z0-9]+(?:-[A-Z0-9]+)+)\b")
    if blocked_report and requirement_defs:
        findings.append(
            Finding(
                "ERROR",
                "SPEC-BLOCKED-HAS-REQ",
                "状态为“转换阻塞”时不应生成规范性 REQ-*。",
                requirement_defs[0][1],
                "只保留来源映射、缺口和受影响范围。",
            )
        )
    if not requirement_defs:
        if blocked_report:
            findings.append(Finding("INFO", "SPEC-BLOCKED-NO-REQ", "转换阻塞报告未生成规范性需求，符合状态约束。"))
        else:
            findings.append(
                Finding("ERROR", "SPEC-NO-REQ", "没有找到 REQ-* 规范性需求定义。", suggestion="只把已确认产品决定写成 REQ-*。")
            )
        return
    add_duplicate_definition_findings(findings, requirement_defs, "SPEC-DUPLICATE-REQ")
    add_duplicate_definition_findings(findings, acceptance_defs, "SPEC-DUPLICATE-AC")
    defined_ac = {identifier for identifier, _ in acceptance_defs}
    acceptance_headings = {
        identifier: next(heading for heading in headings if heading.line == line)
        for identifier, line in acceptance_defs
    }
    defined_test, meaningful_test = extract_test_definitions(
        lines, headings, tables, contexts, contract
    )
    referenced_ac: set[str] = set()
    referenced_test: set[str] = set()

    requirement_headings = {
        identifier: next(heading for heading in headings if heading.line == line)
        for identifier, line in requirement_defs
    }
    for identifier, heading in requirement_headings.items():
        block = heading_direct_block(lines, headings, heading)
        source = field_value(block, ["PRD 来源", "来源 PRD", "需求来源"])
        if value_is_unresolved(source, contract):
            findings.append(
                Finding(
                    "ERROR",
                    "SPEC-REQ-SOURCE",
                    f"{identifier} 缺少可追溯的 PRD 来源。",
                    heading.line,
                    "填写 PRD 版本、功能编号及章节或表格行。",
                )
            )

        confirmation = field_value(block, ["确认状态", "产品确认状态"])
        confirmed = bool(
            confirmation
            and "已确认" in confirmation
            and not re.search(
                r"未确认|待确认|尚未.{0,12}确认|未(?:得到|获得).{0,8}确认|"
                r"部分确认|暂写|示例|假定|假设",
                confirmation,
            )
        )
        if not confirmation:
            severity = "ERROR" if stage == "design-plan" else "WARNING"
            findings.append(
                Finding(severity, "SPEC-REQ-CONFIRMATION", f"{identifier} 没有产品确认状态。", heading.line)
            )
        elif stage == "design-plan" and not confirmed:
            findings.append(
                Finding(
                    "ERROR",
                    "SPEC-REQ-CONFIRMATION",
                    f"{identifier} 在 Design/Plan 基线中不是明确的“已确认”产品决定。",
                    heading.line,
                    "冻结为 OQ/HYP/CONFLICT，或回填真实产品确认记录。",
                )
            )
        elif not confirmed and re.search(r"必须|不得", block):
            findings.append(
                Finding(
                    "ERROR",
                    "SPEC-NONCONFIRMED-NORMATIVE",
                    f"{identifier} 尚未确认，却使用了规范性“必须/不得”。",
                    heading.line,
                    "改为 OQ/HYP/CONFLICT，或提供真实产品确认依据。",
                )
            )

        acceptance = field_value(block, ["验收映射", "AC 映射"])
        ac_ids = re.findall(r"\bAC-[A-Z0-9]+(?:-[A-Z0-9]+)+\b", acceptance or "", re.I)
        if not ac_ids:
            findings.append(
                Finding("ERROR", "SPEC-REQ-AC", f"{identifier} 没有 AC-* 验收映射。", heading.line)
            )
        else:
            normalized_ac = {value.upper() for value in ac_ids}
            referenced_ac.update(normalized_ac)
            missing = sorted(normalized_ac - defined_ac)
            if missing:
                findings.append(
                    Finding(
                        "ERROR",
                        "SPEC-AC-UNDEFINED",
                        f"{identifier} 引用了未定义验收：{', '.join(missing)}",
                        heading.line,
                    )
                )
            req_feature = re.match(r"REQ-([FT]\d+)-", identifier, re.I)
            wrong_feature = [
                value.upper()
                for value in ac_ids
                if req_feature
                and (match := re.match(r"AC-([FT]\d+)-", value, re.I))
                and match.group(1).upper() != req_feature.group(1).upper()
            ]
            if wrong_feature:
                findings.append(
                    Finding(
                        "ERROR",
                        "SPEC-AC-CROSS-FEATURE",
                        f"{identifier} 映射到其他功能的验收：{', '.join(wrong_feature)}",
                        heading.line,
                    )
                )

        test_mapping = field_value(block, ["Test / Eval 映射", "Test/Eval 映射", "测试或评测映射"])
        test_ids = {
            value.upper()
            for value in re.findall(r"\b(?:TEST|EVAL)-[A-Z0-9]+(?:-[A-Z0-9]+)*\b", test_mapping or "", re.I)
        }
        if value_is_unresolved(test_mapping, contract) or "待设计" in (test_mapping or "") or not test_ids:
            severity = "ERROR" if stage == "design-plan" else "WARNING"
            findings.append(
                Finding(
                    severity,
                    "SPEC-REQ-TEST",
                    f"{identifier} 尚无有效 Test / Eval 去向。",
                    heading.line,
                    "关联 TEST-* 或 EVAL-*；评审阶段可保留待设计，但不得进入 Design/Plan。",
                )
            )
        else:
            referenced_test.update(test_ids)
            undefined_test = sorted(test_ids - defined_test)
            if undefined_test:
                findings.append(
                    Finding(
                        "ERROR" if stage == "design-plan" else "WARNING",
                        "SPEC-TEST-UNDEFINED",
                        f"{identifier} 引用了未定义 Test/Eval：{', '.join(undefined_test)}。",
                        heading.line,
                    )
                )
            empty_test = sorted(test_ids & defined_test - meaningful_test)
            if empty_test:
                findings.append(
                    Finding(
                        "ERROR" if stage == "design-plan" else "WARNING",
                        "SPEC-TEST-EMPTY",
                        f"{identifier} 引用的 Test/Eval 没有可执行定义：{', '.join(empty_test)}。",
                        heading.line,
                        "补充输入或样本、执行/判定方法与可观察断言；仅有编号标题不算定义。",
                    )
                )

    for identifier in sorted(referenced_ac & defined_ac):
        heading = acceptance_headings[identifier]
        block = heading_block(lines, headings, heading)
        missing_fields = [
            name
            for name in ("Given", "When", "Then")
            if value_is_unresolved(field_value(block, [name]), contract)
        ]
        if missing_fields:
            findings.append(
                Finding(
                    "ERROR" if stage == "design-plan" else "WARNING",
                    "SPEC-AC-EMPTY",
                    f"{identifier} 缺少可判定内容：{', '.join(missing_fields)}。",
                    heading.line,
                    "补充 Given / When / Then 或等价的前置、触发和可观察结果。",
                )
            )

    orphan_ac = sorted(defined_ac - referenced_ac)
    if orphan_ac:
        findings.append(
            Finding(
                "ERROR" if stage in {"review", "design-plan"} else "WARNING",
                "SPEC-ORPHAN-AC",
                f"存在未被任何 REQ 引用的 AC：{', '.join(orphan_ac)}。",
                acceptance_headings[orphan_ac[0]].line,
            )
        )

    if stage == "design-plan":
        for index, line in enumerate(lines, start=1):
            item_text = modeled_unknown_block(index, lines, headings)
            if (
                re.search(r"\bOQ-[A-Z0-9-]+\b", line, re.I)
                and not modeled_unknown_is_closed(item_text)
                and re.search(
                r"待确认|待定义|待定|阻塞|冻结|未知", item_text
                )
            ):
                findings.append(
                    Finding(
                        "ERROR",
                        "SPEC-BLOCKING-OQ",
                        "Design/Plan 基线仍包含未解决或阻塞的 OQ-*。",
                        index,
                        "先回填 PRD 的唯一主记录，再更新 Spec。",
                    )
                )


def extract_prd_scope_ids(lines: list[str], headings: list[Heading], tables: list[Table]) -> set[str]:
    table_ids: set[str] = set()
    for table in tables:
        id_index = table_header_index(table, ["功能编号", "任务编号", "编号"])
        name_index = table_header_index(table, ["功能名称", "任务名称", "功能模块", "核心交付"])
        if id_index is None or name_index is None:
            continue
        for _, cells in table.rows:
            value = table_cell(cells, id_index).upper()
            if re.fullmatch(r"[FT]\d{2,}", value) and table_cell(cells, name_index).strip():
                table_ids.add(value)
    if table_ids:
        return table_ids
    return {
        identifier
        for identifier, _ in extract_heading_ids(headings, r"\b([FT]\d{2,})\b")
    }


def find_trace_table(tables: list[Table], contexts: list[str]) -> Table | None:
    matches = find_trace_tables(tables, contexts)
    return matches[0] if matches else None


def find_trace_tables(tables: list[Table], contexts: list[str]) -> list[Table]:
    matches: list[Table] = []
    for table in tables:
        context = contexts[table.line - 1] if table.line - 1 < len(contexts) else ""
        source_index = table_header_index(table, ["PRD 版本与条目", "PRD 条目", "来源条目"])
        destination_index = table_header_index(table, ["去向", "Spec 需求", "规范性需求"])
        if "追踪" in context and source_index is not None and destination_index is not None:
            matches.append(table)
    return matches


def executable_test_definition(value: str, contract: dict[str, Any]) -> bool:
    if value_is_unresolved(value, contract):
        return False
    if re.search(r"不(?:执行|运行|提供|准备|检查|验证|做)\w{0,4}|不断言|无断言|没有.{0,4}断言|未执行", value):
        return False
    method = re.search(
        r"方法|步骤|输入|样本|数据集|预置|准备|请求|调用|执行|运行|提交|查询|测试命令|"
        r"pytest|unittest|given|when|fixture|command",
        value,
        re.I,
    )
    assertion = re.search(
        r"断言|预期|可观察|判定|目标|阈值|退出码|结果|返回|等于|只产生|"
        r"必须|不得|应当|then|assert|expect|pass|fail",
        value,
        re.I,
    )
    return bool(method and assertion)


def evidence_has_unresolved_conflict(value: str) -> bool:
    """Return whether approval evidence still carries an unresolved negative state."""

    if re.search(
        r"待(?:产品|业务|研发|技术)?评审|评审中|评审未开始|未开始.*评审|"
        r"未通过|驳回|尚未批准|未批准",
        value,
        re.I,
    ):
        return True
    for match in re.finditer(r"阻塞", value):
        prefix = value[max(0, match.start() - 6) : match.start()]
        if not re.search(r"不再|已经解除|已解除|解除|无|没有", prefix):
            return True
    return False


def extract_test_definitions(
    lines: list[str],
    headings: list[Heading],
    tables: list[Table],
    contexts: list[str],
    contract: dict[str, Any],
) -> tuple[set[str], set[str]]:
    heading_definitions = extract_heading_ids(
        headings, r"\b((?:TEST|EVAL)-[A-Z0-9]+(?:-[A-Z0-9]+)*)\b"
    )
    definitions = {identifier for identifier, _ in heading_definitions}
    meaningful = {
        identifier
        for identifier, line in heading_definitions
        if executable_test_definition(
            "\n".join(
                heading_direct_block(
                    lines,
                    headings,
                    next(heading for heading in headings if heading.line == line),
                ).splitlines()[1:]
            ),
            contract,
        )
    }
    for table in tables:
        context = contexts[table.line - 1] if table.line - 1 < len(contexts) else ""
        if not re.search(r"测试|评测|eval|test", context, re.I) or "追踪" in context:
            continue
        id_index = table_header_index(table, ["ID", "编号"], contains=False)
        if id_index is None:
            id_index = 0 if table.headers else None
        content_indices = {
            index
            for index, header in enumerate(table.headers)
            if re.search(r"方法|步骤|断言|预期|判定|样本|目标|输入|输出|规则|结果", header, re.I)
        }
        for _, cells in table.rows:
            for identifier in re.findall(r"\b(?:TEST|EVAL)-[A-Z0-9]+(?:-[A-Z0-9]+)*\b", table_cell(cells, id_index), re.I):
                normalized = identifier.upper()
                definitions.add(normalized)
                content = "\n".join(
                    cells[index]
                    for index in sorted(content_indices)
                    if index < len(cells) and not value_is_unresolved(cells[index], contract)
                )
                if executable_test_definition(content, contract):
                    meaningful.add(normalized)
    for index, line in enumerate(lines, start=1):
        context = contexts[index - 1] if index - 1 < len(contexts) else ""
        if not re.search(r"测试|评测|eval|test", context, re.I) or re.search(r"映射\s*[：:]", line):
            continue
        match = re.match(r"^\s*(?:[-*]\s*)?((?:TEST|EVAL)-[A-Z0-9]+(?:-[A-Z0-9]+)*)\b", line, re.I)
        if match:
            normalized = match.group(1).upper()
            definitions.add(normalized)
            remainder = line[match.end() :].strip(" \t：:|;；,，.-")
            if executable_test_definition(remainder, contract):
                meaningful.add(normalized)
    return definitions, meaningful


def resolve_declared_source_target(declared: str, lines: list[str]) -> str:
    inline = re.search(r"\]\((?:\s*<)?([^)>]+?\.md(?:own)?)(?:>|\s+[\"']).*?\)", declared, re.I)
    if inline:
        return inline.group(1).strip()
    reference = re.search(r"\[[^\]]+\]\[([^\]]+)\]", declared)
    if reference:
        label = reference.group(1).strip()
        definition = re.compile(rf"^\s{{0,3}}\[{re.escape(label)}\]:\s*(?:<([^>]+)>|(\S+))", re.I)
        for line in lines:
            if match := definition.match(line):
                return (match.group(1) or match.group(2)).strip()
        return ""
    return declared.strip().strip("<>")


def add_source_coverage_checks(
    findings: list[Finding],
    spec_document: Path,
    spec_lines: list[str],
    spec_headings: list[Heading],
    spec_tables: list[Table],
    spec_contexts: list[str],
    source_prd: Path,
    stage: str,
    contract: dict[str, Any],
) -> None:
    source_text = read_utf8(source_prd)
    source_lines = mask_fenced_code(source_text.splitlines())
    source_headings = parse_headings(source_lines)
    source_tables = parse_tables(source_lines)
    detected_type, type_scores = detect_doc_type(
        "\n".join(source_lines), source_headings, source_prd, contract
    )
    if detected_type != "prd" or type_scores.get("prd", 0) < 3:
        findings.append(
            Finding(
                "ERROR",
                "SOURCE-PRD-TYPE",
                f"来源文件无法可靠识别为 PRD，评分：{type_scores}",
                suggestion="传入唯一的来源 PRD，而不是普通说明或其他类型文档。",
            )
        )
        return

    source_version, source_version_line = extract_current_version(source_tables)
    source_status, source_status_line = extract_explicit_status(source_lines, source_tables)
    source_stage, _ = stage_for_status(source_status, contract)
    declared_source, declared_source_line = extract_named_value(spec_lines, spec_tables, ["来源 PRD"])
    declared_version_status, declared_line = extract_named_value(
        spec_lines, spec_tables, ["来源版本与状态", "来源 PRD 版本与状态", "来源版本"]
    )
    if value_is_unresolved(declared_source, contract):
        findings.append(
            Finding("ERROR", "SPEC-SOURCE-DOCUMENT", "来源 PRD 字段没有有效文档标识。", declared_source_line)
        )
    elif declared_source:
        declared_path = resolve_declared_source_target(declared_source, spec_lines)
        local_match = re.search(r"(?:[A-Za-z]:[\\/])?[^；;|]+?\.md(?:own)?", declared_path, re.I)
        path_mismatch = False
        if not re.match(r"https?://", declared_path, re.I) and local_match:
            candidate = Path(local_match.group(0).strip(" `").replace("\\", "/"))
            if not candidate.is_absolute():
                candidate = spec_document.parent / candidate
            path_mismatch = candidate.resolve() != source_prd.resolve()
        if path_mismatch:
            findings.append(
                Finding(
                    "ERROR",
                    "SOURCE-PRD-DOCUMENT-MISMATCH",
                    f"Spec 声明来源 {declared_source}，实际传入文件为 {source_prd}。",
                    declared_source_line,
                    "传入声明的唯一来源文件，或先修正 Spec 的来源路径。",
                )
            )
        elif not local_match or re.match(r"https?://", declared_path, re.I):
            findings.append(
                Finding(
                    "ERROR" if stage == "design-plan" else "WARNING",
                    "SOURCE-PRD-DOCUMENT-UNVERIFIABLE",
                    f"Spec 的来源标识无法与 --source-prd 本地文件确定性对应：{declared_source}。",
                    declared_source_line,
                    "在来源字段填写相对 Spec 文件的本地 Markdown 路径；远程链接另作为补充证据。",
                )
            )
    if value_is_unresolved(declared_version_status, contract):
        findings.append(
            Finding("ERROR", "SPEC-SOURCE-VERSION", "来源版本与状态不是有效值。", declared_line)
        )
    else:
        declared_versions = re.findall(r"\b[vV]?\d+(?:\.\d+)*\b", declared_version_status or "")
        if source_version and declared_versions:
            actual = source_version.lower().lstrip("v")
            declared = declared_versions[0].lower().lstrip("v")
            if actual != declared:
                findings.append(
                    Finding(
                        "ERROR",
                        "SOURCE-PRD-VERSION-MISMATCH",
                        f"Spec 声明来源版本 {declared_versions[0]}，实际 PRD 当前版本为 {source_version}。",
                        declared_line,
                    )
                )
        elif not source_version or not declared_versions:
            findings.append(
                Finding(
                    "ERROR" if stage == "design-plan" else "WARNING",
                    "SOURCE-PRD-VERSION-MISMATCH",
                    "无法同时识别 Spec 声明版本和来源 PRD 当前版本。",
                    declared_line or source_version_line,
                )
            )
        declared_stage, _ = stage_for_status(declared_version_status, contract)
        if not declared_stage or negated_status_terms(declared_version_status, contract):
            findings.append(
                Finding(
                    "ERROR" if stage == "design-plan" else "WARNING",
                    "SOURCE-PRD-STATUS-UNKNOWN",
                    f"Spec 声明的来源状态无法归一化：{declared_version_status}。",
                    declared_line,
                    "使用来源 PRD 中真实、唯一的当前状态。",
                )
            )
        elif source_stage and source_stage != declared_stage:
            findings.append(
                Finding(
                    "ERROR",
                    "SOURCE-PRD-STATUS-CONFLICT",
                    f"Spec 声明的来源状态与实际 PRD 不一致：声明={declared_version_status}，实际={source_status}。",
                    declared_line,
                )
            )

    allowed_source_stages = (
        contract.get("transition_rules", {})
        .get("feature-spec", {})
        .get(stage, {})
        .get("allowed_source_stages", [])
    )
    if allowed_source_stages and source_stage not in allowed_source_stages:
        findings.append(
            Finding(
                "ERROR",
                "SOURCE-PRD-STATUS-CONFLICT",
                f"Design/Plan Spec 的来源 PRD 必须已有可信封版或确认状态；当前为 {source_status or '未知'}。",
                source_status_line,
            )
        )

    source_lint_stage = source_stage or ("review" if stage == "design-plan" else "draft")
    source_result = lint_document(source_prd, contract, "prd", source_lint_stage, None, False)
    if source_result["summary"]["ERROR"]:
        findings.append(
            Finding(
                "ERROR" if stage == "design-plan" else "WARNING",
                "SOURCE-PRD-QUALITY",
                f"来源 PRD 自身未通过 {source_lint_stage} 门槛：{source_result['summary']['ERROR']} 个 ERROR。",
                source_status_line,
                "先修复并评审来源 PRD，再更新 Spec。",
            )
        )

    source_ids = extract_prd_scope_ids(source_lines, source_headings, source_tables)
    trace_tables = find_trace_tables(spec_tables, spec_contexts)
    trace_table = trace_tables[0] if trace_tables else None
    if not trace_table:
        findings.append(
            Finding(
                "ERROR" if stage == "design-plan" else "WARNING",
                "SPEC-TRACE-MISSING-TARGET",
                "没有找到可解析的双向追踪矩阵。",
                suggestion="使用包含 PRD 条目、去向、Spec 需求、验收、Test/Eval 和状态的表格。",
            )
        )
        return
    if len(trace_tables) > 1:
        findings.append(
            Finding(
                "ERROR" if stage == "design-plan" else "WARNING",
                "SPEC-TRACE-MULTIPLE",
                f"找到多张候选追踪矩阵，位置：{', '.join(str(table.line) for table in trace_tables)}。",
                trace_tables[1].line,
                "只保留一张当前规范性追踪矩阵；历史版本移到明确标注的非规范性附件。",
            )
        )

    source_index = table_header_index(trace_table, ["PRD 版本与条目", "PRD 条目", "来源条目"])
    destination_index = table_header_index(trace_table, ["去向", "处置"])
    requirement_index = table_header_index(trace_table, ["Spec 需求", "规范性需求"])
    acceptance_index = table_header_index(trace_table, ["验收"])
    test_index = table_header_index(trace_table, ["Test / Eval", "Test/Eval", "测试或评测"])
    status_index = table_header_index(trace_table, ["状态或阻塞项", "状态", "阻塞项"])
    required_columns = {
        "PRD 条目": source_index,
        "去向": destination_index,
        "Spec 需求": requirement_index,
        "验收": acceptance_index,
        "Test/Eval": test_index,
        "状态或阻塞项": status_index,
    }
    missing_columns = [name for name, index in required_columns.items() if index is None]
    if missing_columns:
        findings.append(
            Finding(
                "ERROR" if stage == "design-plan" else "WARNING",
                "SPEC-TRACE-COLUMNS",
                f"追踪矩阵缺少列：{', '.join(missing_columns)}。",
                trace_table.line,
            )
        )

    defined_req = {identifier for identifier, _ in extract_heading_ids(spec_headings, r"\b(REQ-[A-Z0-9]+(?:-[A-Z0-9]+)+)\b")}
    defined_ac = {identifier for identifier, _ in extract_heading_ids(spec_headings, r"\b(AC-[A-Z0-9]+(?:-[A-Z0-9]+)+)\b")}
    defined_test, _ = extract_test_definitions(
        spec_lines, spec_headings, spec_tables, spec_contexts, contract
    )
    rows_by_source: dict[str, list[tuple[int, list[str]]]] = {}
    destinations_by_source: dict[str, set[str]] = {}
    traced_req: set[str] = set()
    req_declared_sources: dict[str, set[str]] = {}
    req_declared_ac: dict[str, set[str]] = {}
    req_declared_test: dict[str, set[str]] = {}
    for req_identifier, req_line in extract_heading_ids(
        spec_headings, r"\b(REQ-[A-Z0-9]+(?:-[A-Z0-9]+)+)\b"
    ):
        req_heading = next(heading for heading in spec_headings if heading.line == req_line)
        req_block = heading_direct_block(spec_lines, spec_headings, req_heading)
        req_declared_sources[req_identifier] = {
            value.upper()
            for value in re.findall(
                r"\b[FT]\d{2,}\b",
                field_value(req_block, ["PRD 来源", "来源 PRD", "需求来源"]) or "",
                re.I,
            )
        }
        req_declared_ac[req_identifier] = {
            value.upper()
            for value in re.findall(
                r"\bAC-[A-Z0-9]+(?:-[A-Z0-9]+)+\b",
                field_value(req_block, ["验收映射", "AC 映射"]) or "",
                re.I,
            )
        }
        req_declared_test[req_identifier] = {
            value.upper()
            for value in re.findall(
                r"\b(?:TEST|EVAL)-[A-Z0-9]+(?:-[A-Z0-9]+)*\b",
                field_value(req_block, ["Test / Eval 映射", "Test/Eval 映射", "测试或评测映射"]) or "",
                re.I,
            )
        }
    for line, cells in trace_table.rows:
        source_cell = table_cell(cells, source_index)
        row_source_ids = {value.upper() for value in re.findall(r"\b[FT]\d{2,}\b", source_cell, re.I)}
        for identifier in row_source_ids:
            rows_by_source.setdefault(identifier, []).append((line, cells))
        unknown_source_ids = sorted(row_source_ids - source_ids)
        if unknown_source_ids:
            findings.append(
                Finding(
                    "ERROR",
                    "SPEC-TRACE-UNKNOWN-SOURCE",
                    f"追踪矩阵包含来源 PRD 范围中不存在的条目：{', '.join(unknown_source_ids)}。",
                    line,
                )
            )
        row_versions = re.findall(r"\b[vV](\d+(?:\.\d+)*)\b", source_cell)
        if source_version and row_versions:
            actual_version = source_version.lower().lstrip("v")
            if any(version.lower() != actual_version for version in row_versions):
                findings.append(
                    Finding(
                        "ERROR",
                        "SPEC-TRACE-VERSION-MISMATCH",
                        f"追踪行声明版本 {', '.join('V' + value for value in row_versions)}，来源 PRD 为 {source_version}。",
                        line,
                    )
                )
        destination = table_cell(cells, destination_index).strip().strip("`*_ ").upper()
        requirement_value = table_cell(cells, requirement_index)
        kinds = [destination] if destination in {"REQ", "OQ", "HYP", "EXCLUDED"} else []
        if len(kinds) != 1:
            findings.append(
                Finding(
                    "ERROR" if stage == "design-plan" else "WARNING",
                    "SPEC-TRACE-MISSING-TARGET",
                    "追踪行必须有且只有一个去向：REQ、OQ、HYP 或 EXCLUDED。",
                    line,
                )
            )
            continue
        kind = kinds[0]
        for source_identifier in row_source_ids:
            destinations_by_source.setdefault(source_identifier.upper(), set()).add(kind)
        req_ids = set(re.findall(r"\bREQ-[A-Z0-9]+(?:-[A-Z0-9]+)+\b", requirement_value, re.I))
        req_ids = {value.upper() for value in req_ids}
        if kind == "REQ":
            traced_req.update(req_ids)
            if not req_ids:
                findings.append(Finding("ERROR", "SPEC-TRACE-MISSING-TARGET", "REQ 去向没有填写 Spec 需求。", line))
            undefined_req = sorted(req_ids - defined_req)
            if undefined_req:
                findings.append(
                    Finding("ERROR", "SPEC-TRACE-UNDEFINED-TARGET", f"追踪矩阵引用未定义 REQ：{', '.join(undefined_req)}。", line)
                )
            ac_ids = {value.upper() for value in re.findall(r"\bAC-[A-Z0-9]+(?:-[A-Z0-9]+)+\b", table_cell(cells, acceptance_index), re.I)}
            if not ac_ids or ac_ids - defined_ac:
                missing_ac = sorted(ac_ids - defined_ac)
                message = "REQ 去向没有有效 AC。" if not ac_ids else f"追踪矩阵引用未定义 AC：{', '.join(missing_ac)}。"
                findings.append(Finding("ERROR", "SPEC-TRACE-UNDEFINED-TARGET", message, line))
            test_ids = {value.upper() for value in re.findall(r"\b(?:TEST|EVAL)-[A-Z0-9]+(?:-[A-Z0-9]+)*\b", table_cell(cells, test_index), re.I)}
            if not test_ids or test_ids - defined_test:
                severity = "ERROR" if stage == "design-plan" else "WARNING"
                missing_test = sorted(test_ids - defined_test)
                message = "REQ 去向没有有效 Test/Eval。" if not test_ids else f"追踪矩阵引用未定义 Test/Eval：{', '.join(missing_test)}。"
                findings.append(Finding(severity, "SPEC-TRACE-UNDEFINED-TARGET", message, line))

            expected_sources = set().union(*(req_declared_sources.get(value, set()) for value in req_ids))
            expected_ac = set().union(*(req_declared_ac.get(value, set()) for value in req_ids))
            expected_test = set().union(*(req_declared_test.get(value, set()) for value in req_ids))
            feature_refs = set()
            for value in req_ids | ac_ids | test_ids:
                match = re.search(r"-(F\d{2,}|T\d{2,})(?:-|$)", value, re.I)
                if match:
                    feature_refs.add(match.group(1).upper())
            if row_source_ids and feature_refs and feature_refs != {value.upper() for value in row_source_ids}:
                findings.append(
                    Finding(
                        "ERROR",
                        "SPEC-TRACE-CROSS-FEATURE",
                        "追踪行的 PRD 条目与 REQ/AC/Test/Eval 功能编号不一致。",
                        line,
                    )
                )
            if expected_sources != {value.upper() for value in row_source_ids}:
                findings.append(
                    Finding(
                        "ERROR",
                        "SPEC-TRACE-SOURCE-MISMATCH",
                        "追踪行来源与 REQ 正文声明的 PRD 来源不一致。",
                        line,
                    )
                )
            if expected_ac != ac_ids or expected_test != test_ids:
                findings.append(
                    Finding(
                        "ERROR",
                        "SPEC-TRACE-MAPPING-MISMATCH",
                        "追踪行的 AC 或 Test/Eval 与 REQ 正文映射不一致。",
                        line,
                    )
                )
        elif req_ids:
            findings.append(
                Finding(
                    "ERROR",
                    "SPEC-TRACE-DESTINATION-CONFLICT",
                    f"{kind} 去向不得携带规范性 REQ：{', '.join(sorted(req_ids))}。",
                    line,
                )
            )
        if kind in {"OQ", "HYP"}:
            marker = rf"\b{kind}-[A-Z0-9-]+\b"
            row_text = " | ".join(cells)
            if not re.search(marker, row_text, re.I):
                findings.append(Finding("ERROR", "SPEC-TRACE-MISSING-TARGET", f"{kind} 去向没有对应编号。", line))
        elif kind == "EXCLUDED" and value_is_unresolved(table_cell(cells, status_index), contract):
            findings.append(Finding("ERROR", "SPEC-TRACE-MISSING-TARGET", "EXCLUDED 去向缺少排除原因或状态。", line))

    missing_source = sorted(source_ids - set(rows_by_source))
    conflicting_destinations = sorted(
        identifier
        for identifier, destinations in destinations_by_source.items()
        if len(destinations) > 1
    )
    if conflicting_destinations:
        findings.append(
            Finding(
                "ERROR",
                "SPEC-TRACE-SOURCE-CONFLICT",
                f"同一 PRD 条目存在互斥去向：{', '.join(conflicting_destinations)}。",
                trace_table.line,
                "每个来源条目只能选择 REQ、OQ、HYP 或 EXCLUDED 中的一类处置；多个 REQ 可合并在同类处置中。",
            )
        )
    if missing_source:
        severity = "ERROR" if stage == "design-plan" else "WARNING"
        findings.append(
            Finding(
                severity,
                "SPEC-PRD-COVERAGE",
                f"来源 PRD 条目没有结构化去向：{', '.join(missing_source)}。",
                trace_table.line,
                "逐项映射到 REQ、OQ、HYP 或 EXCLUDED。",
            )
        )
    missing_req_trace = sorted(defined_req - traced_req)
    if missing_req_trace:
        findings.append(
            Finding(
                "ERROR" if stage == "design-plan" else "WARNING",
                "SPEC-TRACE-REQ-MISSING",
                f"规范性需求未进入追踪矩阵：{', '.join(missing_req_trace)}。",
                trace_table.line,
            )
        )

    for identifier, line in extract_heading_ids(spec_headings, r"\b(REQ-[A-Z0-9]+(?:-[A-Z0-9]+)+)\b"):
        heading = next(item for item in spec_headings if item.line == line)
        block = heading_direct_block(spec_lines, spec_headings, heading)
        source_value = field_value(block, ["PRD 来源", "来源 PRD", "需求来源"])
        source_refs = {value.upper() for value in re.findall(r"\b[FT]\d{2,}\b", source_value or "", re.I)}
        if source_ids and (not source_refs or source_refs - source_ids):
            findings.append(
                Finding(
                    "ERROR",
                    "SPEC-REQ-SOURCE-MISMATCH",
                    f"{identifier} 的 PRD 来源不存在于当前来源范围：{source_value or '空'}。",
                    line,
                )
            )


def add_quality_language_checks(
    findings: list[Finding],
    lines: list[str],
    contexts: list[str],
    contract: dict[str, Any],
) -> None:
    relevant_context = re.compile(r"验收|评测|eval|指标|发布门", re.I)
    fuzzy_terms = contract.get("fuzzy_quality_terms", [])
    uncertainty = contract.get("uncertainty_markers", [])
    measures = contract.get("measure_markers", [])
    for index, (line, context) in enumerate(zip(lines, contexts), start=1):
        if not relevant_context.search(context) and not relevant_context.search(line):
            continue
        term = next((value for value in fuzzy_terms if value.lower() in line.lower()), None)
        if not term:
            continue
        resolved = any(value.lower() in line.lower() for value in uncertainty + measures)
        if not resolved:
            findings.append(
                Finding(
                    "WARNING",
                    "QUALITY-UNMEASURABLE",
                    f"质量表述不可直接判定：{term}",
                    index,
                    "补充口径、样本、判定规则和目标，或记录为 OQ-EVAL-*。",
                )
            )


def add_status_checks(
    findings: list[Finding],
    lines: list[str],
    current_stage: str | None,
    target_stage: str,
    status_line: int | None,
    doc_type: str,
    headings: list[Heading],
    tables: list[Table],
    contexts: list[str],
    contract: dict[str, Any],
) -> None:
    def claim_is_negated(line: str, claim: str) -> bool:
        start = line.find(claim)
        if start < 0:
            return False
        before = line[max(0, start - 14) : start]
        after = line[start + len(claim) : start + len(claim) + 12]
        markers = contract.get("negation_markers", [])
        scoped_markers = [
            re.escape(marker)
            for marker in markers
            if marker in {"尚未", "未通过", "没有", "不代表"}
        ]
        scoped_pattern = "|".join(scoped_markers)
        return bool(
            (scoped_pattern and re.search(rf"(?:{scoped_pattern})[^；;。,.，]{{0,8}}$", before))
            or re.search(r"不能认定|无法证明|不得(?:声称|写成|表述为)", before)
            or re.search(r"不成立|并非事实|尚无证据", after)
        )

    if current_stage and STAGE_RANK[target_stage] > STAGE_RANK[current_stage]:
        findings.append(
            Finding(
                "ERROR" if target_stage == "design-plan" else "WARNING",
                "STATUS-TARGET-AHEAD",
                f"目标门槛 {target_stage} 高于文档当前可识别阶段 {current_stage}。",
                status_line,
                "机器可检查目标结构，但不得把结果解释为已经获得阶段批准。",
            )
        )

    effective_stage = current_stage or target_stage
    if effective_stage in {"draft", "review"}:
        for index, line in enumerate(lines, start=1):
            claim = next((value for value in contract.get("premature_claims", []) if value in line), None)
            if claim and not claim_is_negated(line, claim):
                findings.append(
                    Finding(
                        "ERROR",
                        "STATUS-PREMATURE-CLAIM",
                        f"当前状态与结论冲突：{claim}",
                        index,
                        "保留真实评审状态和证据，不提前写开发或技术结论。",
                    )
                )
    if current_stage == "design-plan" or target_stage == "design-plan":
        transition_rule = (
            contract.get("transition_rules", {})
            .get(doc_type, {})
            .get(target_stage, {})
        )
        approval_evidence_required = transition_rule.get("approval_evidence_required", True)
        if doc_type == "feature-spec":
            evidence, evidence_line = extract_named_value(lines, tables, ["状态证据", "评审证据", "决策记录"])
            has_evidence = bool(
                not value_is_unresolved(evidence, contract)
                and not re.search(r"机器检查|自动检查|lint|文档检查通过|尚无|待确认|待提供|待补充", evidence or "", re.I)
            )
            conflict = evidence_has_unresolved_conflict(evidence or "")
        else:
            review_headings = [
                heading
                for heading in headings
                if heading.level >= 2 and re.search(r"评审记录|评审与交接|评审结果|决策记录", heading.title)
            ]
            review_text = "\n".join(heading_block(lines, headings, heading) for heading in review_headings)
            review_rows: list[str] = []
            for table in tables:
                context = contexts[table.line - 1] if table.line - 1 < len(contexts) else ""
                if re.search(r"评审|交接|决策", context):
                    review_rows.extend(" | ".join(cells) for _, cells in table.rows)
            evidence_text = "\n".join([review_text, *review_rows])
            has_evidence = bool(review_headings and re.search(r"已确认|已通过|通过|同意|批准|决策记录|证据", evidence_text))
            conflict = evidence_has_unresolved_conflict(evidence_text)
            evidence_line = review_headings[0].line if review_headings else status_line
        if approval_evidence_required and not has_evidence:
            findings.append(
                Finding(
                    "ERROR" if doc_type != "requirement-analysis" else "WARNING",
                    "STATUS-EVIDENCE-MISSING",
                    "文档处于已确认或交接状态，但没有找到评审或状态证据位置。",
                    status_line,
                )
            )
        if conflict:
            findings.append(
                Finding(
                    "ERROR",
                    "STATUS-REVIEW-CONFLICT",
                    "文档声明为已确认或交接状态，但评审记录仍显示待评审、未开始、未通过或阻塞。",
                    evidence_line,
                    "保留真实状态；获得可追溯结论后再升级文档。",
                )
            )


def add_writing_findings(findings: list[Finding], lines: list[str], contract: dict[str, Any]) -> None:
    for index, line in enumerate(lines, start=1):
        for phrase in contract.get("meta_phrases", []):
            if phrase in line:
                findings.append(
                    Finding("INFO", "WRITING-META", f"正文包含写作或维护元话语：{phrase}", index)
                )
                break
        for phrase in contract.get("generic_phrases", []):
            if phrase in line:
                if phrase in {"沿用现状", "后续确认"} and re.search(r"OQ-|待确认事项|假设|冲突", line, re.I):
                    continue
                severity = "WARNING" if phrase in {"沿用现状", "后续确认"} else "INFO"
                findings.append(
                    Finding(
                        severity,
                        "WRITING-GENERIC",
                        f"表述需要落到具体对象、规则或结果：{phrase}",
                        index,
                    )
                )
                break

    normalized_lines: list[tuple[int, str]] = []
    for index, line in enumerate(lines, start=1):
        stripped = re.sub(r"\s+", "", line.strip())
        if len(stripped) >= 40 and not line.lstrip().startswith(("#", "|")):
            normalized_lines.append((index, stripped))
    counts = Counter(value for _, value in normalized_lines)
    seen: set[str] = set()
    for line, value in normalized_lines:
        if counts[value] > 1 and value not in seen:
            seen.add(value)
            findings.append(
                Finding("INFO", "WRITING-DUPLICATE", "存在完全重复的长句或段落。", line, "保留一个主记录位置。")
            )


def lint_document(
    document: Path,
    contract: dict[str, Any],
    requested_type: str = "auto",
    requested_stage: str = "auto",
    source_prd: Path | None = None,
    strict: bool = False,
) -> dict[str, Any]:
    text = read_utf8(document)
    raw_lines = text.splitlines()
    lines = mask_fenced_code(raw_lines)
    headings = parse_headings(lines)
    tables = parse_tables(lines)
    contexts = heading_contexts(lines)
    findings: list[Finding] = []

    if not text.strip():
        findings.append(Finding("ERROR", "DOC-EMPTY", "文档为空。"))

    detected_type, scores = detect_doc_type("\n".join(lines), headings, document, contract)
    doc_type = detected_type if requested_type == "auto" else requested_type
    if requested_type == "auto":
        top_score = max(scores.values())
        winners = [name for name, value in scores.items() if value == top_score]
        ordered_scores = sorted(scores.values(), reverse=True)
        runner_up = ordered_scores[1] if len(ordered_scores) > 1 else 0
        if top_score < 3 or len(winners) > 1 or top_score - runner_up < 2:
            findings.append(
                Finding(
                    "ERROR",
                    "DOC-TYPE-AMBIGUOUS",
                    f"无法可靠识别文档类型，评分：{scores}",
                    suggestion="使用 --doc-type 明确指定 requirement-analysis、prd 或 feature-spec。",
                )
            )

    status, status_line = extract_explicit_status(lines, tables)
    current_stage, matched_status_terms = stage_for_status(status, contract)
    if (version_table := find_version_table(tables)) is not None:
        for version, conflict_lines, conflict_statuses in version_table_conflicts(version_table):
            findings.append(
                Finding(
                    "ERROR",
                    "DOC-VERSION-DUPLICATE-CONFLICT",
                    f"同一版本 {version} 存在互相冲突的状态：{', '.join(conflict_statuses)}；位置：{', '.join(map(str, conflict_lines))}。",
                    conflict_lines[-1],
                    "每个语义版本只保留一条当前记录；历史变化使用新版本号。",
                )
            )
    if status and not current_stage and len(matched_status_terms) > 1:
        findings.append(
            Finding(
                "ERROR",
                "DOC-STATUS-AMBIGUOUS",
                f"同一当前状态字段包含多个阶段：{status}",
                status_line,
                "只保留一个可执行的当前状态；历史状态放入版本记录。",
            )
        )
    elif status and not current_stage:
        findings.append(
            Finding(
                "WARNING",
                "DOC-STATUS-UNKNOWN",
                f"无法归一化当前状态：{status}",
                status_line,
                "保留公司状态，同时用 --stage 指定本次目标门槛。",
            )
        )
    stage = requested_stage if requested_stage != "auto" else (current_stage or "draft")
    negated_terms = negated_status_terms(status, contract)
    if negated_terms:
        findings.append(
            Finding(
                "ERROR" if stage == "design-plan" else "WARNING",
                "DOC-STATUS-NEGATED",
                f"当前状态是否定表达，不能据此进入更高阶段：{', '.join(negated_terms)}。",
                status_line,
                "填写真实当前状态；未达到的阶段放入目标或待确认字段。",
            )
        )
    if status_has_internal_conflict(status, contract):
        findings.append(
            Finding(
                "ERROR" if stage in {"review", "design-plan"} else "WARNING",
                "DOC-STATUS-CONFLICT",
                "当前状态字段同时包含未确认事实与已确认/交接结论。",
                status_line,
                "只填写一个真实当前状态；示例、目标或暂写内容移出当前状态字段。",
            )
        )

    inline_status, inline_status_line = extract_inline_status(lines)
    version_status, version_status_line = extract_version_status(tables)
    if inline_status and version_status:
        inline_stage, _ = stage_for_status(inline_status, contract)
        version_stage, _ = stage_for_status(version_status, contract)
        conflict = bool(
            (inline_stage and version_stage and inline_stage != version_stage)
            or (negated_status_terms(inline_status, contract) and version_stage)
            or (inline_stage is None and version_stage is not None and inline_status != version_status)
        )
        if conflict:
            findings.append(
                Finding(
                    "ERROR" if stage in {"review", "design-plan"} else "WARNING",
                    "DOC-STATUS-CONFLICT",
                    f"顶部当前状态与最新版本记录冲突：顶部={inline_status}，版本记录={version_status}。",
                    inline_status_line or version_status_line,
                    "只保留一个真实当前状态，历史状态留在旧版本行。",
                )
            )
    if requested_stage == "auto" and not current_stage:
        findings.append(
            Finding(
                "WARNING",
                "DOC-STAGE-UNKNOWN",
                "没有找到唯一、可识别的当前文档状态；按 draft 门槛检查。",
                status_line,
                "补充当前状态，或使用 --stage 指定目标门槛。",
            )
        )

    settings = contract["document_types"].get(doc_type)
    if not settings:
        findings.append(Finding("ERROR", "DOC-TYPE-UNSUPPORTED", f"不支持的文档类型：{doc_type}"))
    else:
        blocked_report = doc_type == "feature-spec" and bool(status and "转换阻塞" in status)
        for section in settings.get("sections", []):
            if blocked_report and section["code"] == "SECTION-REQUIREMENTS":
                continue
            if not equivalent_section_present(
                doc_type,
                section["code"],
                section["aliases"],
                lines,
                headings,
                tables,
                contexts,
            ):
                severity = section.get("severity", {}).get(stage)
                if severity:
                    findings.append(
                        Finding(
                            severity,
                            section["code"],
                            f"缺少“{section['name']}”内容位置。",
                            suggestion="可以使用同义标题，但必须保留等价内容。",
                        )
                    )

    add_placeholder_findings(findings, lines, headings, contexts, stage, contract)
    add_empty_structured_findings(findings, lines, tables, stage)
    add_unknown_item_findings(findings, lines, tables, contexts, doc_type, stage, contract)
    add_quality_language_checks(findings, lines, contexts, contract)
    add_status_checks(
        findings,
        lines,
        current_stage,
        stage,
        status_line,
        doc_type,
        headings,
        tables,
        contexts,
        contract,
    )
    add_writing_findings(findings, lines, contract)

    if doc_type == "prd":
        add_prd_checks(findings, lines, headings, tables, stage)
    elif doc_type == "feature-spec":
        blocked_report = bool(status and "转换阻塞" in status)
        add_spec_checks(findings, lines, headings, tables, contexts, stage, contract, blocked_report, source_prd)
        if source_prd:
            add_source_coverage_checks(
                findings,
                document,
                lines,
                headings,
                tables,
                contexts,
                source_prd,
                stage,
                contract,
            )
    elif source_prd:
        findings.append(Finding("INFO", "SOURCE-PRD-IGNORED", "--source-prd 仅用于 Feature Spec 覆盖检查。"))

    unique: dict[tuple[str, str, int | None, str], Finding] = {}
    for finding in findings:
        unique[(finding.severity, finding.code, finding.line, finding.message)] = finding
    ordered = sorted(
        unique.values(),
        key=lambda finding: (SEVERITY_RANK[finding.severity], finding.line or 0, finding.code),
    )
    counts = {severity: sum(item.severity == severity for item in ordered) for severity in SEVERITY_RANK}
    type_undetermined = any(finding.code == "DOC-TYPE-AMBIGUOUS" for finding in ordered)
    result = "BLOCKED" if counts["ERROR"] else "PASS_WITH_WARNINGS" if counts["WARNING"] else "PASS_MACHINE_CHECK"
    exit_code = 2 if type_undetermined else 1 if counts["ERROR"] or (strict and counts["WARNING"]) else 0
    contract_payload = json.dumps(contract, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    ruleset_payload = (
        contract_payload.encode("utf-8")
        + b"\0"
        + Path(__file__).resolve().read_bytes()
    )
    transition_eligible = exit_code == 0 and (
        current_stage is not None and STAGE_RANK[current_stage] >= STAGE_RANK[stage]
    )
    return {
        "schema_version": SCHEMA_VERSION,
        "tool_version": TOOL_VERSION,
        "contract_version": contract.get("contract_version"),
        "ruleset_sha256": hashlib.sha256(ruleset_payload).hexdigest(),
        "document": str(document.resolve()),
        "document_type": doc_type,
        "target_stage": stage,
        "strict": strict,
        "detected_status": status,
        "detected_stage": current_stage,
        "result": result,
        "machine_gate_result": result,
        "exit_code": exit_code,
        "transition_eligible": transition_eligible,
        "human_approval_required": stage in {"review", "design-plan"},
        "summary": counts,
        "findings": [finding.to_dict() for finding in ordered],
        "disclaimer": "机器检查通过不代表业务、产品、研发评审或上线审批通过。",
    }


def format_text(result: dict[str, Any]) -> str:
    summary = result["summary"]
    output = [
        f"Document: {result['document']}",
        f"Type: {result['document_type']}",
        f"Target stage: {result['target_stage']}",
        f"Detected status: {result['detected_status'] or 'unknown'}",
        f"Result: {result['result']}",
        f"Summary: ERROR={summary['ERROR']} WARNING={summary['WARNING']} INFO={summary['INFO']}",
    ]
    for finding in result["findings"]:
        location = f" line {finding['line']}" if "line" in finding else ""
        output.append(f"{finding['severity']} {finding['code']}{location}: {finding['message']}")
        if finding.get("suggestion"):
            output.append(f"  Fix: {finding['suggestion']}")
    output.append(result["disclaimer"])
    return "\n".join(output)


def run_self_test(contract: dict[str, Any], json_output: bool = False) -> int:
    fixtures = {
        "analysis.md": (
            "auto",
            "draft",
            """# 需求分析
## 决策摘要
- 建议：先验证
## 证据台账
| 结论 | 类型 | 来源 |
|---|---|---|
| 用户重复录入 | 内部事实 | 工单记录 |
## 方案比较
规则方案与大模型工作流均需验证。
## 最小范围
只验证一个录入场景。
## 假设实验
如果字段抽取无法稳定复现，则停止使用大模型方案。
""",
            0,
        ),
        "bad-prd.md": (
            "prd",
            "review",
            """# AI 客服产品需求文档
| 版本 | 作者 | 更新时间 | 变更说明 | 文档状态 |
|---|---|---|---|---|
| V0.1 | 产品 | YYYY-MM-DD | TBD | 待研发评审 |
## 需求背景
需要全面提升服务质量。
## 需求范围
待补充。
## 功能需求
### AI 回答
验收：功能正常。
研发已评审通过，可直接开发。
""",
            1,
        ),
        "review-spec.md": (
            "feature-spec",
            "review",
            """# 客服回答 Feature Spec
## 元数据与就绪结论
| 字段 | 内容 |
|---|---|
| 来源 PRD | 客服 PRD |
| 来源版本与状态 | V0.3；待研发评审 |
| Spec 状态 | 评审用 Spec |
## 产品意图
### 范围
仅覆盖政策问答。
## 用户场景
用户提交政策问题后收到回答。
## 规范性需求
### F01 回答
#### REQ-F01-01 返回回答
- PRD 来源：V0.3；F01
- 确认状态：已确认
- 产品行为：产品返回回答。
- 验收映射：AC-F01-01
- Test / Eval 映射：EVAL-F01-01
##### AC-F01-01
- Given：用户提交问题
- When：系统完成处理
- Then：展示回答
## AI 行为与评测
##### EVAL-F01-01 回答字段测试
- 样本来源：合成样本并明确标注
- 判定规则：回答必须包含政策名称与生效日期字段
- OQ-EVAL-01：确认生产发布阈值；影响：阻塞生产发布门；最晚决策阶段：发布前；状态：待确认。
## 双向追踪矩阵
| PRD 条目 | Spec 需求 | 验收 | Eval |
|---|---|---|---|
| F01 | REQ-F01-01 | AC-F01-01 | EVAL-F01-01 |
""",
            0,
        ),
        "bad-spec.md": (
            "feature-spec",
            "design-plan",
            """# Feature Spec
## 元数据与就绪结论
| 字段 | 内容 |
|---|---|
| 来源版本与状态 | V1.0；已确认 |
| Spec 状态 | 可进入 Design/Plan |
## 产品意图
### 范围
回答问题。
## 用户场景
用户提问。
## 规范性需求
#### REQ-F01-01 回答
- 产品行为：返回回答。
## 双向追踪矩阵
| PRD 条目 | Spec 需求 |
|---|---|
| F01 | REQ-F01-01 |
""",
            1,
        ),
        "fenced-and-oq.md": (
            "requirement-analysis",
            "draft",
            """# 需求分析
## 决策摘要
- 建议：先验证
## 证据台账
| 结论 | 类型 | 来源 |
|---|---|---|
| 当前流程存在重复录入 | 内部事实 | 已提供流程记录 |
## 方案比较
比较固定规则与模型抽取。
## 最小范围
只验证一个字段抽取场景。
## 假设实验
- OQ-BIZ-01：待提供真实样本；未提供将阻塞效果判断。
```text
TODO: 代码示例中的文本不属于文档内容
```
""",
            0,
        ),
        "blocked-spec.md": (
            "feature-spec",
            "draft",
            """# 客服回答 Feature Spec
## 元数据与就绪结论
| 字段 | 内容 |
|---|---|
| 来源 PRD | 客服 PRD |
| 来源版本与状态 | V0.2；需求草案 |
| Spec 状态 | 转换阻塞 |
## 产品意图
### 范围
仅记录 F01 的转换缺口。
## 用户场景
核心触发条件尚未形成产品决定。
## 双向追踪矩阵
| PRD 条目 | 去向 | 状态 |
|---|---|---|
| F01 | OQ-BIZ-01 | 阻塞 |
""",
            0,
        ),
        "ambiguous.md": (
            "auto",
            "draft",
            """# 普通记录
这里没有足够信息判断文档类型。
""",
            2,
        ),
    }
    failures: list[str] = []
    with tempfile.TemporaryDirectory(prefix="pm-doc-guard-") as temp_dir:
        root = Path(temp_dir)
        for filename, (doc_type, stage, content, expected) in fixtures.items():
            path = root / filename
            path.write_text(content, encoding="utf-8")
            result = lint_document(path, contract, doc_type, stage)
            if result["exit_code"] != expected:
                failures.append(
                    f"{filename}: expected {expected}, got {result['exit_code']} ({result['summary']})"
                )
        bom_path = root / "bom-crlf-analysis.md"
        bom_content = fixtures["analysis.md"][2].replace("\n", "\r\n")
        bom_path.write_bytes(b"\xef\xbb\xbf" + bom_content.encode("utf-8"))
        bom_result = lint_document(bom_path, contract, "requirement-analysis", "draft")
        if bom_result["exit_code"] != 0:
            failures.append(
                f"bom-crlf-analysis.md: expected 0, got {bom_result['exit_code']} ({bom_result['summary']})"
            )
        warning_path = root / "warning-analysis.md"
        warning_content = re.sub(r"\n## 假设实验[\s\S]*", "\n", fixtures["analysis.md"][2])
        warning_path.write_text(warning_content, encoding="utf-8")
        warning_result = lint_document(warning_path, contract, "requirement-analysis", "review")
        strict_result = lint_document(warning_path, contract, "requirement-analysis", "review", strict=True)
        if warning_result["exit_code"] != 0 or warning_result["result"] != "PASS_WITH_WARNINGS":
            failures.append(
                f"warning-analysis.md: expected non-strict PASS_WITH_WARNINGS/0, got "
                f"{warning_result['result']}/{warning_result['exit_code']}"
            )
        if strict_result["exit_code"] != 1:
            failures.append(
                f"warning-analysis.md strict: expected 1, got {strict_result['exit_code']}"
            )
    if failures:
        if json_output:
            print(
                json.dumps(
                    {
                        "schema_version": SCHEMA_VERSION,
                        "tool_version": TOOL_VERSION,
                        "contract_version": contract.get("contract_version"),
                        "result": "SELF_TEST_FAILED",
                        "exit_code": 2,
                        "checks": len(fixtures) + 3,
                        "failures": failures,
                    },
                    ensure_ascii=False,
                    indent=2,
                )
            )
        else:
            print("SELF-TEST FAILED")
            for failure in failures:
                print(f"- {failure}")
        return 2
    if json_output:
        print(
            json.dumps(
                {
                    "schema_version": SCHEMA_VERSION,
                    "tool_version": TOOL_VERSION,
                    "contract_version": contract.get("contract_version"),
                    "result": "SELF_TEST_PASSED",
                    "exit_code": 0,
                    "checks": len(fixtures) + 3,
                    "failures": [],
                },
                ensure_ascii=False,
                indent=2,
            )
        )
    else:
        print(f"SELF-TEST PASSED ({len(fixtures) + 3} checks)")
    return 0


class GuardArgumentParser(argparse.ArgumentParser):
    def error(self, message: str) -> None:
        raise ValueError(message)


def build_parser() -> argparse.ArgumentParser:
    parser = GuardArgumentParser(description="Lint AI PM requirement and Feature Spec Markdown files.")
    parser.add_argument("document", nargs="?", type=Path, help="Markdown document to inspect")
    # Document types are contract-defined.  Validate this option only after the
    # selected contract has been loaded so custom contracts can add stable slugs.
    parser.add_argument("--doc-type", default="auto")
    parser.add_argument("--stage", choices=STAGES, default="auto", help="Target quality gate")
    parser.add_argument("--source-prd", type=Path, help="Optional source PRD for Feature Spec coverage checks")
    parser.add_argument("--contract", type=Path, help="Override document contract JSON")
    parser.add_argument("--format", choices=("text", "json"), default="text")
    parser.add_argument("--strict", action="store_true", help="Return exit 1 when warnings are present")
    parser.add_argument("--self-test", action="store_true")
    return parser


def main() -> int:
    cli_args = sys.argv[1:]
    wants_json = "--format=json" in cli_args or any(
        cli_args[index] == "--format" and index + 1 < len(cli_args) and cli_args[index + 1] == "json"
        for index in range(len(cli_args))
    )
    try:
        args = build_parser().parse_args()
    except ValueError as error:
        payload = {
            "schema_version": SCHEMA_VERSION,
            "tool_version": TOOL_VERSION,
            "result": "TOOL_ERROR",
            "exit_code": 2,
            "error": str(error),
        }
        if wants_json:
            print(json.dumps(payload, ensure_ascii=False, indent=2))
        else:
            print(f"TOOL_ERROR: {error}", file=sys.stderr)
        return 2
    default_contract = Path(__file__).resolve().parent.parent / "references" / "document-contract.json"
    contract_path = args.contract or default_contract
    try:
        contract = load_contract(contract_path)
        allowed_doc_types = {"auto", *contract["document_types"]}
        if args.doc_type not in allowed_doc_types:
            allowed = ", ".join(sorted(allowed_doc_types))
            raise ValueError(f"unsupported --doc-type {args.doc_type!r}; choose one of: {allowed}")
        if args.self_test:
            return run_self_test(contract, args.format == "json")
        if not args.document:
            raise ValueError("document is required unless --self-test is used")
        if not args.document.is_file():
            raise ValueError(f"document not found: {args.document}")
        if args.source_prd and not args.source_prd.is_file():
            raise ValueError(f"source PRD not found: {args.source_prd}")
        if args.source_prd:
            read_utf8(args.source_prd)
        result = lint_document(args.document, contract, args.doc_type, args.stage, args.source_prd, args.strict)
    except (OSError, UnicodeError, json.JSONDecodeError, ValueError, TypeError, AttributeError) as error:
        if args.format == "json":
            print(
                json.dumps(
                    {
                        "schema_version": SCHEMA_VERSION,
                        "tool_version": TOOL_VERSION,
                        "contract_version": locals().get("contract", {}).get("contract_version"),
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
    return int(result["exit_code"])


if __name__ == "__main__":
    raise SystemExit(main())
