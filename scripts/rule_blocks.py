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
ANTIGRAVITY_DEFAULT_DESCRIPTION = (
    "Agent rule synced by agent-sync from personal hub."
)
ANTIGRAVITY_GENERATED_MARKER = (
    "<!-- agent-sync:generated:antigravity-global-rule -->"
)
ANTIGRAVITY_RULE_HEADER = (
    "---\ntrigger: always_on\n"
    f"description: {ANTIGRAVITY_DEFAULT_DESCRIPTION}\n"
    f"---\n\n{ANTIGRAVITY_GENERATED_MARKER}\n\n"
)
ANTIGRAVITY_RETIRED_RULE_HEADER = ANTIGRAVITY_RULE_HEADER.replace(
    "trigger: always_on\n", "trigger: manual\n", 1
)
DOMAIN_INDEX_BLOCK_NAME = "domain-rules-index"
CORE_RULES_BYTE_BUDGET_WARN = 12_288
VALID_RULE_TIERS = ("core", "domain")
VALID_RULE_TRIGGERS = ("always_on", "model_decision")
_FRONTMATTER_KNOWN_KEYS = frozenset({"tier", "trigger", "description", "stub"})
_FRONTMATTER_RE = re.compile(
    r"\A---(?:\r\n|\n|\r)(?P<yaml>.*?)^---(?:\r\n|\n|\r|\Z)",
    re.DOTALL | re.MULTILINE,
)
_YAML_SCALAR_LINE_RE = re.compile(r"^([A-Za-z_][A-Za-z0-9_-]*):[ \t]*(.*)$")
_AGY_HEADER_RE = re.compile(
    r"\A---\n"
    r"trigger: (?P<trigger>always_on|model_decision|manual)\n"
    r"description: (?P<desc>[^\n]+)\n"
    r"---\n\n"
    r"<!-- agent-sync:generated:antigravity-global-rule -->\n\n"
)


class RuleMetadata(NamedTuple):
    tier: str
    trigger: str
    description: str
    stub: str
    body: str
    has_frontmatter: bool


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


def _unquote_yaml_scalar(raw: str) -> str:
    value = raw.strip()
    if len(value) >= 2 and value[0] == '"' and value[-1] == '"':
        try:
            parsed = json.loads(value)
            if isinstance(parsed, str):
                return parsed
        except json.JSONDecodeError:
            return value[1:-1]
    if len(value) >= 2 and value[0] == "'" and value[-1] == "'":
        return value[1:-1].replace("''", "'")
    return value


def _extract_frontmatter(source: str) -> tuple[dict[str, str] | None, str]:
    match = _FRONTMATTER_RE.match(source)
    if match is None:
        return None, source
    fields: dict[str, str] = {}
    for line in match.group("yaml").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        kv = _YAML_SCALAR_LINE_RE.match(line.rstrip("\r\n"))
        if kv is None:
            return None, source
        key, raw_value = kv.groups()
        fields[key.strip()] = _unquote_yaml_scalar(raw_value)
    if not fields or not (set(fields) & _FRONTMATTER_KNOWN_KEYS):
        return None, source
    body = re.sub(r"^(?:\r\n|\n|\r)+", "", source[match.end():])
    return fields, body


def _single_line(value: str) -> str:
    return " ".join(value.replace("\r", " ").replace("\n", " ").split())


def parse_rule_source(source: str) -> RuleMetadata:
    """Parse optional YAML frontmatter; rules without frontmatter default to core/always_on."""
    fields, body = _extract_frontmatter(source)
    if fields is None:
        return RuleMetadata(
            tier="core",
            trigger="always_on",
            description=ANTIGRAVITY_DEFAULT_DESCRIPTION,
            stub="",
            body=source,
            has_frontmatter=False,
        )
    tier = fields.get("tier", "core").strip() or "core"
    default_trigger = "model_decision" if tier == "domain" else "always_on"
    trigger = fields.get("trigger", default_trigger).strip() or default_trigger
    description = _single_line(fields.get("description", "")) or ANTIGRAVITY_DEFAULT_DESCRIPTION
    stub = _single_line(fields.get("stub", ""))
    return RuleMetadata(
        tier=tier,
        trigger=trigger,
        description=description,
        stub=stub,
        body=body,
        has_frontmatter=True,
    )


def rule_metadata_issues(name: str, source: str) -> list[StructuralIssue]:
    issues: list[StructuralIssue] = []
    if name == DOMAIN_INDEX_BLOCK_NAME:
        issues.append(StructuralIssue("reserved-rule-name", name, 0))
    fields, _body = _extract_frontmatter(source)
    if fields is None:
        return issues
    tier = fields.get("tier", "core").strip() or "core"
    if tier not in VALID_RULE_TIERS:
        issues.append(StructuralIssue("invalid-tier", name, 0))
    if "trigger" in fields:
        trigger = fields["trigger"].strip()
        if trigger not in VALID_RULE_TRIGGERS:
            issues.append(StructuralIssue("invalid-trigger", name, 0))
    return issues


def build_antigravity_rule_header(meta: RuleMetadata) -> str:
    if (
        meta.trigger == "always_on"
        and meta.description == ANTIGRAVITY_DEFAULT_DESCRIPTION
    ):
        return ANTIGRAVITY_RULE_HEADER
    effective_description = meta.description
    if meta.trigger == "model_decision" and meta.stub:
        effective_description = f"{meta.description} | {meta.stub}"
    desc_yaml = (
        ANTIGRAVITY_DEFAULT_DESCRIPTION
        if effective_description == ANTIGRAVITY_DEFAULT_DESCRIPTION
        else json.dumps(effective_description, ensure_ascii=False)
    )
    return (
        f"---\ntrigger: {meta.trigger}\n"
        f"description: {desc_yaml}\n"
        f"---\n\n{ANTIGRAVITY_GENERATED_MARKER}\n\n"
    )


def parse_antigravity_generated_header(text: str) -> tuple[str, str, str] | None:
    match = _AGY_HEADER_RE.match(text)
    if match is None:
        return None
    return match.group(0), match.group("trigger"), text[match.end():]


def format_rule_path(rules_dir: Path, name: str, home: Path) -> str:
    rule_path = (rules_dir / f"{name}.md").resolve()
    try:
        relative = rule_path.relative_to(home.resolve())
        return f"~/{relative.as_posix()}"
    except ValueError:
        return rule_path.as_posix()


def build_domain_index_block(
    domain_rules: list[tuple[str, RuleMetadata]],
    rules_dir: Path,
    home: Path,
) -> str:
    lines = [
        f"<!-- agent-sync:begin:{DOMAIN_INDEX_BLOCK_NAME} -->",
        "[Domain Rules Index — On-Demand]",
        "",
        "Read the matching rule file below before acting when a task matches its trigger. Always honor the inline red-line summaries:",
        "",
    ]
    for name, meta in domain_rules:
        path_str = format_rule_path(rules_dir, name, home)
        entry = f"- **{name}** (`{path_str}`): {meta.description}"
        if meta.stub:
            entry += f" | {meta.stub}"
        lines.append(entry)
    lines.append(f"<!-- agent-sync:end:{DOMAIN_INDEX_BLOCK_NAME} -->")
    return "\n".join(lines)


def estimate_tokens(text: str) -> int:
    cjk = sum(
        1
        for ch in text
        if "\u4e00" <= ch <= "\u9fff"
        or "\u3000" <= ch <= "\u303f"
        or "\uff00" <= ch <= "\uffef"
    )
    non_cjk = len(text) - cjk
    return round(cjk / 1.5 + non_cjk / 3.5)


def build_managed_block(
    name: str,
    source: str,
    include_priority: bool,
) -> str:
    body = parse_rule_source(source).body
    newline = preferred_newline(body)
    block = f"<!-- agent-sync:begin:{name} -->{newline}"
    if include_priority and name == "math-router-rule":
        block += MATH_PRIORITY + newline + newline
    block += body
    if not has_terminal_newline(block):
        block += newline
    return block + f"<!-- agent-sync:end:{name} -->"


def _copilot_rule_prefix(name: str) -> str:
    return (
        f"---\nname: {name}\n"
        f"description: {ANTIGRAVITY_DEFAULT_DESCRIPTION}\n"
    )


def build_copilot_rule(name: str, source: str) -> str:
    body_source = parse_rule_source(source).body
    prefix = _copilot_rule_prefix(json.dumps(name, ensure_ascii=False))
    body = prefix + 'applyTo: "**"\n---\n\n' + body_source
    if not has_terminal_newline(body):
        body += preferred_newline(body_source)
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


_ANTIGRAVITY_PREFIX_READ_BYTES = 4096


def _read_antigravity_header_prefix(path: Path) -> str | None:
    try:
        with path.open("rb") as handle:
            raw = handle.read(_ANTIGRAVITY_PREFIX_READ_BYTES)
            return raw.decode("utf-8", errors="replace").replace("\r\n", "\n")
    except OSError:
        return None


def antigravity_rule_files(home: Path) -> list[Path]:
    """Return only modular global rules carrying our generated header."""
    directory = home / ".gemini" / "config" / "rules"
    found: list[Path] = []
    for path in sorted(directory.glob("agent-sync-*.md")):
        if path.is_symlink() or not path.is_file():
            continue
        prefix = _read_antigravity_header_prefix(path)
        if prefix is not None and parse_antigravity_generated_header(prefix) is not None:
            found.append(path)
    return found


def antigravity_module_header_matches(home: Path, name: str, source: str) -> bool:
    """Return True when the modular Antigravity file carries the expected header."""
    path = home / ".gemini" / "config" / "rules" / f"agent-sync-{name}.md"
    if path.is_symlink() or not path.is_file():
        return False
    expected = build_antigravity_rule_header(parse_rule_source(source))
    prefix = _read_antigravity_header_prefix(path)
    return prefix is not None and prefix.startswith(expected)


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
            header_parsed = parse_antigravity_generated_header(normalized)
            if header_parsed is not None:
                _header_text, trigger, rest = header_parsed
                if trigger == "manual":
                    if rest != "":
                        issues.append(
                            StructuralIssue(
                                "inactive-rule",
                                parsed.blocks[0].name if parsed.blocks else path.name,
                                parsed.blocks[0].start if parsed.blocks else 0,
                            )
                        )
                else:
                    if len(parsed.blocks) != 1 or (
                        rest != parsed.blocks[0].text.replace("\r\n", "\n") + "\n"
                    ):
                        issues.append(
                            StructuralIssue("unexpected-module-content", path.name, 0)
                        )
        if is_gemini and len(text.encode("utf-8")) > ANTIGRAVITY_RULE_BYTE_LIMIT:
            issues.append(StructuralIssue("oversize-file", path.name, 0))
    return ManagedRuleParse(blocks, issues)
