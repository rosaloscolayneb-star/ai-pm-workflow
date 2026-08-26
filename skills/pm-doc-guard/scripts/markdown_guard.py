"""CommonMark-biased parsing helpers for the PM document quality gate.

This module deliberately masks code and raw HTML before structural parsing so
examples cannot satisfy or bypass document requirements accidentally.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable


@dataclass(frozen=True)
class Heading:
    line: int
    level: int
    title: str
    normalized: str


@dataclass(frozen=True)
class Table:
    line: int
    headers: list[str]
    rows: list[tuple[int, list[str]]]


def read_utf8(path: Path) -> str:
    return path.read_text(encoding="utf-8-sig", errors="strict")


def normalize_text(value: str) -> str:
    value = re.sub(r"^[\s\d.、()（）]+", "", value.strip())
    return re.sub(r"[\s`*_《》<>：:（）()\-/]+", "", value).lower()


def mask_fenced_code(lines: list[str]) -> list[str]:
    """Mask CommonMark code and raw HTML while preserving visible prose positions."""

    masked: list[str] = []
    in_fence = False
    fence_char = ""
    fence_length = 0
    in_comment = False
    inline_code_ticks = 0
    html_close_tag: str | None = None
    html_close_marker: str | None = None
    in_html_block = False
    paragraph_open = False

    def tick_run_length(line: str, start: int) -> int:
        end = start
        while end < len(line) and line[end] == "`":
            end += 1
        return end - start

    def has_closing_tick_run(line_index: int, column: int, length: int) -> bool:
        """Find a later exact run; ambiguous spans are masked conservatively."""

        for candidate_index in range(line_index, len(lines)):
            candidate = lines[candidate_index]
            cursor = column if candidate_index == line_index else 0
            while cursor < len(candidate):
                tick = candidate.find("`", cursor)
                if tick < 0:
                    break
                run_length = tick_run_length(candidate, tick)
                if run_length == length:
                    return True
                cursor = tick + run_length
        return False

    def guarded_code_text(value: str) -> str:
        """Keep blocker tokens from code spans while masking structural syntax."""

        return " ".join(
            match.group(0)
            for match in re.finditer(
                r"\[TODO|TODO:|\b(?:TBD|TBC|FIXME)\b|\?\?\?|\{\{|"
                r"待确认|待提供|待补充|待填写|待定|未知|未定义",
                value,
                re.I,
            )
        )

    def strip_comments(line: str, line_index: int) -> str:
        nonlocal in_comment, inline_code_ticks
        visible: list[str] = []
        cursor = 0
        while cursor < len(line):
            if in_comment:
                end = line.find("-->", cursor)
                if end < 0:
                    return "".join(visible)
                in_comment = False
                cursor = end + 3
                continue
            if inline_code_ticks:
                next_tick = line.find("`", cursor)
                if next_tick < 0:
                    visible.append(guarded_code_text(line[cursor:]))
                    return "".join(visible)
                visible.append(guarded_code_text(line[cursor:next_tick]))
                run_length = tick_run_length(line, next_tick)
                cursor = next_tick + run_length
                if run_length == inline_code_ticks:
                    inline_code_ticks = 0
                continue
            next_tick = line.find("`", cursor)
            next_comment = line.find("<!--", cursor)
            if next_tick >= 0 and (next_comment < 0 or next_tick < next_comment):
                visible.append(line[cursor:next_tick])
                run_length = tick_run_length(line, next_tick)
                end_run = next_tick + run_length
                if has_closing_tick_run(line_index, end_run, run_length):
                    inline_code_ticks = run_length
                else:
                    visible.append(line[next_tick:end_run])
                cursor = end_run
                continue
            start = next_comment
            if start < 0:
                visible.append(line[cursor:])
                break
            visible.append(line[cursor:start])
            in_comment = True
            cursor = start + 4
        return "".join(visible)

    for line_index, raw_line in enumerate(lines):
        if in_fence:
            closing = re.match(r"^ {0,3}(`{3,}|~{3,})[ \t]*$", raw_line)
            if (
                closing
                and closing.group(1)[0] == fence_char
                and len(closing.group(1)) >= fence_length
            ):
                in_fence = False
                fence_char = ""
                fence_length = 0
            masked.append("")
            paragraph_open = False
            continue

        indented = bool(re.match(r"^(?: {4,}|\t)", raw_line))
        if indented and not paragraph_open and not in_comment and not inline_code_ticks:
            masked.append("")
            paragraph_open = False
            continue

        line = strip_comments(raw_line, line_index)
        if html_close_marker:
            if html_close_marker in line:
                html_close_marker = None
            masked.append("")
            paragraph_open = False
            continue
        if html_close_tag:
            if re.search(rf"</{re.escape(html_close_tag)}\s*>", line, re.I):
                html_close_tag = None
            masked.append("")
            paragraph_open = False
            continue
        if in_html_block:
            if not line.strip():
                in_html_block = False
            masked.append("")
            paragraph_open = False
            continue

        raw_marker = re.match(r"^ {0,3}(?P<marker><\?|<!\[CDATA\[|<![A-Z])", line)
        if raw_marker:
            marker = raw_marker.group("marker")
            close_marker = "?>" if marker == "<?" else "]]>" if marker == "<![CDATA[" else ">"
            if close_marker not in line[raw_marker.end() :]:
                html_close_marker = close_marker
            masked.append("")
            paragraph_open = False
            continue
        raw_tag = re.match(r"^ {0,3}<(?P<tag>script|pre|style|textarea)(?:\s|>|$)", line, re.I)
        if raw_tag:
            tag = raw_tag.group("tag")
            if not re.search(rf"</{re.escape(tag)}\s*>", line, re.I):
                html_close_tag = tag
            masked.append("")
            paragraph_open = False
            continue
        if re.match(
            r"^ {0,3}</?(?:address|article|aside|base|basefont|blockquote|body|caption|center|"
            r"col|colgroup|dd|details|dialog|dir|div|dl|dt|fieldset|figcaption|figure|footer|"
            r"form|frame|frameset|h[1-6]|head|header|hr|html|iframe|legend|li|link|main|menu|"
            r"menuitem|nav|noframes|ol|optgroup|option|p|param|search|section|summary|table|"
            r"tbody|td|tfoot|th|thead|title|tr|track|ul)(?:\s|/?>|$)",
            line,
            re.I,
        ):
            in_html_block = True
            masked.append("")
            paragraph_open = False
            continue
        if not paragraph_open and re.match(
            r"^ {0,3}(?:<[A-Za-z][A-Za-z0-9-]*(?:\s+[^<>]*)?\s*/?>|"
            r"</[A-Za-z][A-Za-z0-9-]*\s*>)[ \t]*$",
            line,
        ):
            # CommonMark HTML block type 7: a complete custom tag at block
            # start masks lines until the next blank line.
            in_html_block = True
            masked.append("")
            paragraph_open = False
            continue

        opening = re.match(r"^ {0,3}(?P<fence>`{3,}|~{3,})(?P<info>.*)$", line)
        if opening and not (opening.group("fence").startswith("`") and "`" in opening.group("info")):
            in_fence = True
            fence_char = opening.group("fence")[0]
            fence_length = len(opening.group("fence"))
            masked.append("")
            paragraph_open = False
            continue
        masked.append(line)
        paragraph_open = bool(line.strip()) and not bool(
            re.match(r"^ {0,3}#{1,6}\s", line)
            or re.match(r"^\s*\|", line)
            or re.match(r"^ {0,3}(?:-{3,}|\*{3,}|_{3,})[ \t]*$", line)
        )
    return masked


def parse_headings(lines: list[str]) -> list[Heading]:
    headings: list[Heading] = []
    index = 0
    while index < len(lines):
        line = lines[index]
        match = re.match(r"^ {0,3}(#{1,6})\s+(.+?)\s*$", line)
        if match:
            title = re.sub(r"\s+#+\s*$", "", match.group(2)).strip()
            headings.append(Heading(index + 1, len(match.group(1)), title, normalize_text(title)))
            index += 1
            continue
        if index + 1 < len(lines):
            underline = re.match(r"^ {0,3}(=+|-+)[ \t]*$", lines[index + 1])
            title = line.strip()
            if underline and title and not title.startswith(("|", "<!--", "```", "~~~")):
                level = 1 if underline.group(1).startswith("=") else 2
                headings.append(Heading(index + 1, level, title, normalize_text(title)))
                index += 2
                continue
        index += 1
    return headings


def split_table_row(line: str) -> list[str]:
    """Split a Markdown table row without treating code-span pipes as separators."""
    stripped = line.strip()
    if stripped.startswith("|"):
        stripped = stripped[1:]
    if stripped.endswith("|") and not stripped.endswith(r"\|"):
        stripped = stripped[:-1]

    cells: list[str] = []
    current: list[str] = []
    index = 0
    code_fence = 0
    while index < len(stripped):
        char = stripped[index]
        if char == "\\" and index + 1 < len(stripped) and stripped[index + 1] == "|":
            current.append("|")
            index += 2
            continue
        if char == "`":
            cursor = index
            while cursor < len(stripped) and stripped[cursor] == "`":
                cursor += 1
            run = cursor - index
            current.extend("`" * run)
            if code_fence == 0:
                code_fence = run
            elif code_fence == run:
                code_fence = 0
            index = cursor
            continue
        if char == "|" and code_fence == 0:
            cells.append("".join(current).strip())
            current = []
        else:
            current.append(char)
        index += 1
    cells.append("".join(current).strip())
    return cells


def is_separator_row(cells: Iterable[str]) -> bool:
    values = list(cells)
    return bool(values) and all(re.fullmatch(r":?-{3,}:?", cell.replace(" ", "")) for cell in values)


def parse_tables(lines: list[str]) -> list[Table]:
    tables: list[Table] = []
    index = 0
    while index + 1 < len(lines):
        if "|" not in lines[index]:
            index += 1
            continue
        headers = split_table_row(lines[index])
        separator = split_table_row(lines[index + 1])
        if not is_separator_row(separator) or len(headers) != len(separator):
            index += 1
            continue
        rows: list[tuple[int, list[str]]] = []
        cursor = index + 2
        while cursor < len(lines) and "|" in lines[cursor] and lines[cursor].strip():
            cells = split_table_row(lines[cursor])
            if not is_separator_row(cells):
                rows.append((cursor + 1, cells))
            cursor += 1
        tables.append(Table(index + 1, headers, rows))
        index = cursor
    return tables


def heading_contexts(lines: list[str]) -> list[str]:
    contexts: list[str] = []
    stack: list[tuple[int, str]] = []
    headings_by_line = {heading.line: heading for heading in parse_headings(lines)}
    for index, _line in enumerate(lines, start=1):
        if index in headings_by_line:
            heading = headings_by_line[index]
            level = heading.level
            while stack and stack[-1][0] >= level:
                stack.pop()
            stack.append((level, heading.title))
        contexts.append(" / ".join(title for _, title in stack))
    return contexts
