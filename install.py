#!/usr/bin/env python3
"""Install the AI PM workflow bundle for Codex and Cursor."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import shutil
import tempfile
import urllib.error
import urllib.request
import zipfile


PACKAGE_VERSION = "1.0.0"

MATT_REPO = "mattpocock/skills"
MATT_COMMIT = "6654f6b60cd9d5be8b54c6fafe44346dabeb3b76"
MATT_SKILLS = {
    "grill-with-docs": "skills/engineering/grill-with-docs",
    "grilling": "skills/productivity/grilling",
    "domain-modeling": "skills/engineering/domain-modeling",
    "to-questionnaire": "skills/productivity/to-questionnaire",
    "prototype": "skills/engineering/prototype",
    "wait-what": "skills/productivity/wait-what",
    "teach": "skills/productivity/teach",
    "to-tickets": "skills/engineering/to-tickets",
    "implement": "skills/engineering/implement",
    "tdd": "skills/engineering/tdd",
    "diagnosing-bugs": "skills/engineering/diagnosing-bugs",
    "code-review": "skills/engineering/code-review",
    "handoff": "skills/productivity/handoff",
}

UI_REPO = "nextlevelbuilder/ui-ux-pro-max-skill"
UI_COMMIT = "e353a508767c6d39f0e7698b084dbfc8699fffd3"
UI_PATH = ".claude/skills/ui-ux-pro-max"

AGENCY_REPO = "msitarzewski/agency-agents"
AGENCY_COMMIT = "ebe9c99acb5c96f9468de368d8bead775387d1a7"
AGENCY_ROLES = {
    "agency-ux-researcher": ("design/design-ux-researcher.md", "ux-researcher"),
    "agency-product-manager": ("product/product-manager.md", "product-manager"),
    "agency-software-architect": (
        "engineering/engineering-software-architect.md",
        "software-architect",
    ),
    "agency-reality-checker": (
        "testing/testing-reality-checker.md",
        "reality-checker",
    ),
    "agency-security-architect": (
        "security/security-architect.md",
        "security-architect",
    ),
    "agency-ux-architect": ("design/design-ux-architect.md", "ux-architect"),
}


def download_repo(repo: str, commit: str, target: Path) -> Path:
    target.mkdir(parents=True, exist_ok=True)
    archive = target / "repo.zip"
    url = f"https://codeload.github.com/{repo}/zip/{commit}"
    request = urllib.request.Request(url, headers={"User-Agent": "ai-pm-workflow-installer"})
    with urllib.request.urlopen(request, timeout=90) as response:
        archive.write_bytes(response.read())

    extract_root = target / "extracted"
    extract_root.mkdir()
    base = extract_root.resolve()
    with zipfile.ZipFile(archive) as bundle:
        for member in bundle.infolist():
            resolved = (extract_root / member.filename).resolve()
            if resolved != base and base not in resolved.parents:
                raise RuntimeError(f"Unsafe archive member: {member.filename}")
        bundle.extractall(extract_root)

    roots = [path for path in extract_root.iterdir() if path.is_dir()]
    if len(roots) != 1:
        raise RuntimeError(f"Unexpected archive layout for {repo}")
    return roots[0]


def remove_unsupported_frontmatter_fields(skill_file: Path) -> None:
    lines = skill_file.read_text(encoding="utf-8").splitlines(keepends=True)
    if not lines or lines[0].strip() != "---":
        raise RuntimeError(f"Missing frontmatter: {skill_file}")
    closing = next(
        (index for index, line in enumerate(lines[1:], start=1) if line.strip() == "---"),
        None,
    )
    if closing is None:
        raise RuntimeError(f"Unclosed frontmatter: {skill_file}")
    blocked = ("disable-model-invocation:", "argument-hint:")
    frontmatter = [line for line in lines[1:closing] if not line.lstrip().startswith(blocked)]
    skill_file.write_text("".join([lines[0], *frontmatter, *lines[closing:]]), encoding="utf-8")


def parse_agency_source(source: Path) -> tuple[str, str, str]:
    text = source.read_text(encoding="utf-8")
    match = re.match(r"^---\s*\n(.*?)\n---\s*\n(.*)$", text, flags=re.DOTALL)
    if not match:
        raise RuntimeError(f"Invalid Agency source: {source}")
    header, body = match.groups()

    def field(name: str) -> str:
        found = re.search(rf"^{re.escape(name)}:\s*(.+)$", header, flags=re.MULTILINE)
        if not found:
            raise RuntimeError(f"Missing {name} in {source}")
        value = found.group(1).strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        return value

    return field("name"), field("description"), body.rstrip() + "\n"


def write_agency_role(
    source: Path,
    skill_name: str,
    agent_slug: str,
    staged_skills: Path,
    staged_agents: Path,
) -> None:
    display_name, description, body = parse_agency_source(source)
    skill_dir = staged_skills / skill_name
    skill_dir.mkdir(parents=True)
    skill_text = (
        "---\n"
        f"name: {skill_name}\n"
        f"description: {json.dumps(description, ensure_ascii=False)}\n"
        "metadata:\n"
        f"  source_repo: {json.dumps(AGENCY_REPO)}\n"
        f"  source_commit: {json.dumps(AGENCY_COMMIT)}\n"
        "---\n\n"
        f"# {display_name}\n\n"
        "Use this role as an ADVISORY reviewer. Do not treat its output as product approval, "
        "user evidence, technical proof, or permission to change scope.\n\n"
        f"{body}"
    )
    (skill_dir / "SKILL.md").write_text(skill_text, encoding="utf-8", newline="\n")

    staged_agents.mkdir(parents=True, exist_ok=True)
    toml = (
        f"name = {json.dumps(display_name, ensure_ascii=False)}\n"
        f"description = {json.dumps(description, ensure_ascii=False)}\n"
        f"developer_instructions = {json.dumps(body, ensure_ascii=False)}\n"
    )
    (staged_agents / f"{agent_slug}.toml").write_text(toml, encoding="utf-8", newline="\n")


def validate_skills(skills_root: Path) -> list[str]:
    names: list[str] = []
    for skill_dir in sorted(path for path in skills_root.iterdir() if path.is_dir()):
        skill_file = skill_dir / "SKILL.md"
        if not skill_file.is_file():
            raise RuntimeError(f"Missing SKILL.md: {skill_dir}")
        text = skill_file.read_text(encoding="utf-8")
        header = re.match(r"^---\s*\n(.*?)\n---", text, flags=re.DOTALL)
        if not header:
            raise RuntimeError(f"Invalid frontmatter: {skill_file}")
        name_match = re.search(r"^name:\s*([^\n]+)$", header.group(1), flags=re.MULTILINE)
        description_match = re.search(
            r"^description:\s*([^\n]+)$", header.group(1), flags=re.MULTILINE
        )
        if not name_match or not description_match:
            raise RuntimeError(f"Missing name or description: {skill_file}")
        declared = name_match.group(1).strip().strip("\"'")
        if declared != skill_dir.name:
            raise RuntimeError(f"Skill name mismatch: {declared} != {skill_dir.name}")
        if re.search(r"^(disable-model-invocation|argument-hint):", header.group(1), re.MULTILINE):
            raise RuntimeError(f"Unsupported Codex frontmatter: {skill_file}")
        names.append(declared)
    return names


def copy_or_backup(source: Path, destination: Path, backup_root: Path | None) -> None:
    if destination.exists():
        if backup_root is None:
            raise RuntimeError(f"Destination already exists: {destination}")
        backup = backup_root / destination.parent.name / destination.name
        backup.parent.mkdir(parents=True, exist_ok=True)
        if destination.is_dir():
            shutil.copytree(destination, backup)
            shutil.rmtree(destination)
        else:
            shutil.copy2(destination, backup)
            destination.unlink()
    if source.is_dir():
        shutil.copytree(source, destination)
    else:
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, destination)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--codex-home",
        type=Path,
        default=Path(os.environ.get("CODEX_HOME") or (Path.home() / ".codex")),
    )
    parser.add_argument("--force", action="store_true", help="Back up and replace existing targets")
    parser.add_argument("--dry-run", action="store_true", help="Download and validate without installing")
    args = parser.parse_args()

    repo_root = Path(__file__).resolve().parent
    bundled_skills = repo_root / "skills"
    codex_home = args.codex_home.expanduser().resolve()
    final_skills = codex_home / "skills"
    final_agents = codex_home / "agents"

    with tempfile.TemporaryDirectory(prefix="ai-pm-workflow-") as temporary:
        temp = Path(temporary)
        staged_skills = temp / "stage" / "skills"
        staged_agents = temp / "stage" / "agents"
        shutil.copytree(bundled_skills, staged_skills)

        matt = download_repo(MATT_REPO, MATT_COMMIT, temp / "matt")
        for name, relative in MATT_SKILLS.items():
            shutil.copytree(matt / relative, staged_skills / name)
            remove_unsupported_frontmatter_fields(staged_skills / name / "SKILL.md")

        ui = download_repo(UI_REPO, UI_COMMIT, temp / "ui")
        shutil.copytree(ui / UI_PATH, staged_skills / "ui-ux-pro-max")
        remove_unsupported_frontmatter_fields(staged_skills / "ui-ux-pro-max" / "SKILL.md")
        ui_skill = staged_skills / "ui-ux-pro-max" / "SKILL.md"
        ui_text = ui_skill.read_text(encoding="utf-8")
        final_search = (final_skills / "ui-ux-pro-max" / "scripts" / "search.py").as_posix()
        ui_text = ui_text.replace(
            "${CLAUDE_PLUGIN_ROOT}/.claude/skills/ui-ux-pro-max/scripts/search.py",
            final_search,
        )
        ui_skill.write_text(ui_text, encoding="utf-8", newline="\n")

        agency = download_repo(AGENCY_REPO, AGENCY_COMMIT, temp / "agency")
        for skill_name, (relative, agent_slug) in AGENCY_ROLES.items():
            write_agency_role(
                agency / relative,
                skill_name,
                agent_slug,
                staged_skills,
                staged_agents,
            )

        installed_names = validate_skills(staged_skills)
        agent_files = sorted(staged_agents.glob("*.toml"))

        collisions = [final_skills / name for name in installed_names if (final_skills / name).exists()]
        collisions.extend(final_agents / path.name for path in agent_files if (final_agents / path.name).exists())
        if collisions and not args.force and not args.dry_run:
            joined = "\n  - ".join(str(path) for path in collisions)
            raise RuntimeError(
                "Existing targets found; nothing was installed. Re-run with --force to back them up:\n  - "
                + joined
            )

        print(f"Validated {len(installed_names)} skills and {len(agent_files)} Codex agents.")
        if args.dry_run:
            print("Dry run complete; no files installed.")
            return 0

        backup_root = None
        if args.force:
            from datetime import datetime, timezone

            stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
            backup_root = codex_home / "backups" / f"ai-pm-workflow-{stamp}"

        final_skills.mkdir(parents=True, exist_ok=True)
        final_agents.mkdir(parents=True, exist_ok=True)
        for name in installed_names:
            copy_or_backup(staged_skills / name, final_skills / name, backup_root)
        for agent_file in agent_files:
            copy_or_backup(agent_file, final_agents / agent_file.name, backup_root)

    print(f"AI PM Workflow bundle {PACKAGE_VERSION} installed to {codex_home}")
    if backup_root:
        print(f"Previous targets backed up to {backup_root}")
    print("Restart Codex or Cursor before first use, then invoke $ai-pm-workflow.")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, RuntimeError, urllib.error.URLError, zipfile.BadZipFile) as error:
        raise SystemExit(f"Installation failed: {error}")
