"""Parse top-level agent-sync managed rule blocks."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import NamedTuple


MARKER_RE = re.compile(r"<!-- agent-sync:(begin|end):(.+) -->")
COPILOT_RULES_DIR = Path(".copilot/instructions")
COPILOT_RULE_SUFFIX = ".instructions.md"
ANTIGRAVITY_RULE_BYTE_LIMIT = 24_000
ANTIGRAVITY_RULE_HEADER = (
    "---\ntrigger: always_on\n"
    "description: Agent rule synced by agent-sync from personal hub.\n"
    "---\n\n<!-- agent-sync:generated:antigravity-global-rule -->\n\n"
)
ANTIGRAVITY_RETIRED_RULE_HEADER = ANTIGRAVITY_RULE_HEADER.replace(
    "trigger: always_on\n", "trigger: manual\n", 1
)


class ManagedRuleBlock(NamedTuple):
    name: str
    start: int
    end: int
    text: str


class StructuralIssue(NamedTuple):
    kind: str
    name: str
    offset: int


class ManagedRuleParse(NamedTuple):
    blocks: list[ManagedRuleBlock]
    issues: list[StructuralIssue]


MATH_PRIORITY = (
    "> **路由优先级**：数学论文相关请求优先走下方 "
    "[Math Router Rule]，不要先用通用 skill router。"
)


def _marker_lines(text: str):
    offset = 0
    for line in text.splitlines(keepends=True):
        marker_line = line
        if marker_line.endswith("\r\n"):
            marker_line = marker_line[:-2]
        elif marker_line.endswith(("\n", "\r")):
            marker_line = marker_line[:-1]
        match = MARKER_RE.fullmatch(marker_line)
        if match:
            yield offset, marker_line, match.groups()
        offset += len(line)


def preferred_newline(text: str) -> str:
    match = re.search(r"\r\n|\n|\r", text)
    return match.group(0) if match else "\n"


def has_terminal_newline(text: str) -> bool:
    return text.endswith(("\r\n", "\n", "\r"))


def build_managed_block(
    name: str,
    source: str,
    include_priority: bool,
) -> str:
    newline = preferred_newline(source)
    block = f"<!-- agent-sync:begin:{name} -->{newline}"
    if include_priority and name == "math-router-rule":
        block += MATH_PRIORITY + newline + newline
    block += source
    if not has_terminal_newline(block):
        block += newline
    return block + f"<!-- agent-sync:end:{name} -->"


def _copilot_rule_prefix(name: str) -> str:
    return (
        f"---\nname: {name}\n"
        "description: Agent rule synced by agent-sync from personal hub.\n"
    )


def build_copilot_rule(name: str, source: str) -> str:
    prefix = _copilot_rule_prefix(json.dumps(name, ensure_ascii=False))
    body = prefix + 'applyTo: "**"\n---\n\n' + source
    if not has_terminal_newline(body):
        body += preferred_newline(source)
    return body


def is_generated_copilot_rule(name: str, content: bytes) -> bool:
    prefixes = (
        _copilot_rule_prefix(json.dumps(name, ensure_ascii=False)).encode("utf-8"),
        _copilot_rule_prefix(name).encode("utf-8"),
    )
    return content.replace(b"\r\n", b"\n").startswith(prefixes)


def copilot_rule_matches(home: Path, name: str, source: str) -> bool:
    path = home / COPILOT_RULES_DIR / f"{name}{COPILOT_RULE_SUFFIX}"
    try:
        return (
            not path.is_symlink()
            and path.is_file()
            and path.read_bytes() == build_copilot_rule(name, source).encode("utf-8")
        )
    except OSError:
        return False


def source_marker_issues(name: str, text: str) -> list[StructuralIssue]:
    return [
        StructuralIssue("source-own-marker", marker_name, offset)
        for offset, _line, (_kind, marker_name) in _marker_lines(text)
        if marker_name == name
    ]


def parse_managed_blocks(
    text: str,
    known_names: set[str],
) -> ManagedRuleParse:
    """Parse known top-level blocks and report ambiguous structure."""
    blocks: list[ManagedRuleBlock] = []
    issues: list[StructuralIssue] = []
    active_name: str | None = None
    active_start = 0
    for offset, marker_line, (kind, name) in _marker_lines(text):
        if active_name is None:
            if name not in known_names:
                continue
            if kind == "begin":
                active_name = name
                active_start = offset
            else:
                issues.append(StructuralIssue("stray-end", name, offset))
            continue
        if name != active_name:
            continue
        if kind == "begin":
            issues.append(StructuralIssue("ambiguous-begin", name, offset))
            continue
        end = offset + len(marker_line)
        blocks.append(
            ManagedRuleBlock(
                active_name,
                active_start,
                end,
                text[active_start:end],
            )
        )
        active_name = None
    if active_name is not None:
        issues.append(
            StructuralIssue("unclosed-begin", active_name, active_start)
        )
    return ManagedRuleParse(blocks, issues)


def top_level_managed_blocks(
    text: str,
    known_names: set[str],
) -> list[ManagedRuleBlock]:
    """Compatibility wrapper returning only blocks."""
    return parse_managed_blocks(text, known_names).blocks


_ANTIGRAVITY_PREFIX_READ_BYTES = 256


def _read_antigravity_header_prefix(path: Path) -> bytes | None:
    try:
        with path.open("rb") as handle:
            return handle.read(_ANTIGRAVITY_PREFIX_READ_BYTES).replace(b"\r\n", b"\n")
    except OSError:
        return None


def antigravity_rule_files(home: Path) -> list[Path]:
    """Return only modular global rules carrying our generated header."""
    directory = home / ".gemini" / "config" / "rules"
    headers = (
        ANTIGRAVITY_RULE_HEADER.encode("utf-8"),
        ANTIGRAVITY_RETIRED_RULE_HEADER.encode("utf-8"),
    )
    found: list[Path] = []
    for path in sorted(directory.glob("agent-sync-*.md")):
        if path.is_symlink() or not path.is_file():
            continue
        prefix = _read_antigravity_header_prefix(path)
        if prefix is not None and prefix.startswith(headers):
            found.append(path)
    return found


def unlink_if_retired_antigravity_rule(path: Path) -> bool:
    """Remove a modular rule file only if it is still an exact retired stub."""
    if path.is_symlink() or not path.is_file():
        return False
    if path.read_bytes() != ANTIGRAVITY_RETIRED_RULE_HEADER.encode("utf-8"):
        return False
    path.unlink()
    return True


def parse_rule_target(
    target: Path,
    known_names: set[str],
) -> ManagedRuleParse | None:
    """Read each rule file independently, including modular Gemini outputs."""
    is_gemini = target.name == "GEMINI.md" and target.parent.name == ".gemini"
    paths = [target] if target.is_file() else []
    if is_gemini:
        paths.extend(antigravity_rule_files(target.parent.parent))
    if not paths:
        return None
    blocks: list[ManagedRuleBlock] = []
    issues: list[StructuralIssue] = []
    for path in paths:
        with path.open("r", encoding="utf-8", newline="") as handle:
            text = handle.read()
        module_names = known_names
        if is_gemini and path != target:
            module_names = known_names | {
                match.group(2) for match in MARKER_RE.finditer(text)
            }
        parsed = parse_managed_blocks(text, module_names)
        blocks.extend(parsed.blocks)
        issues.extend(parsed.issues)
        issues.extend(
            StructuralIssue("stale-rule", block.name, block.start)
            for block in parsed.blocks
            if block.name not in known_names
        )
        if is_gemini and path != target:
            normalized = text.replace("\r\n", "\n")
            if normalized.startswith(ANTIGRAVITY_RETIRED_RULE_HEADER):
                if normalized != ANTIGRAVITY_RETIRED_RULE_HEADER:
                    issues.append(
                        StructuralIssue(
                            "inactive-rule",
                            parsed.blocks[0].name if parsed.blocks else path.name,
                            parsed.blocks[0].start if parsed.blocks else 0,
                        )
                    )
            elif normalized.startswith(ANTIGRAVITY_RULE_HEADER):
                if len(parsed.blocks) != 1 or (
                    normalized
                    != ANTIGRAVITY_RULE_HEADER
                    + parsed.blocks[0].text.replace("\r\n", "\n")
                    + "\n"
                ):
                    issues.append(
                        StructuralIssue("unexpected-module-content", path.name, 0)
                    )
        if is_gemini and len(text.encode("utf-8")) > ANTIGRAVITY_RULE_BYTE_LIMIT:
            issues.append(StructuralIssue("oversize-file", path.name, 0))
    return ManagedRuleParse(blocks, issues)
