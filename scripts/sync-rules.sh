#!/bin/bash
# sync-rules.sh — inject rule markdown blocks from hub/rules into agent configs
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
# shellcheck source=lib.sh
source "$SCRIPT_DIR/lib.sh"

RULES_DIR="$HUB_ROOT/rules"
TARGET="all"
if [ "$#" -gt 0 ]; then
    if [ "$#" -ne 2 ] || [ "$1" != "--target" ] || [ "$2" != "antigravity" ]; then
        echo "Usage: agent-sync rules [--target antigravity]" >&2
        exit 1
    fi
    TARGET="antigravity"
fi

if [ ! -d "$RULES_DIR" ]; then
    echo "[rules] no rules/ directory in hub — skip"
    exit 0
fi

echo "━━━ agent-sync rules sync ━━━"

python3 - "$SCRIPT_DIR" "$RULES_DIR" "$HOME" "$TARGET" <<'PY'
import hashlib
import re
import sys
from pathlib import Path

sys.path.insert(0, sys.argv[1])
from rule_blocks import (
    ANTIGRAVITY_RULE_BYTE_LIMIT,
    ANTIGRAVITY_RETIRED_RULE_HEADER,
    COPILOT_RULES_DIR,
    COPILOT_RULE_SUFFIX,
    DOMAIN_INDEX_BLOCK_NAME,
    MARKER_RE,
    MATH_PRIORITY,
    build_antigravity_rule_header,
    build_copilot_rule,
    build_domain_index_block,
    build_managed_block,
    antigravity_rule_files,
    is_generated_copilot_rule,
    parse_managed_blocks,
    parse_rule_source,
    preferred_newline,
    rule_metadata_issues,
    source_marker_issues,
    unlink_if_retired_antigravity_rule,
)
from rule_transaction import OutputTransactionError, publish_outputs

rules_dir = Path(sys.argv[2])
home = Path(sys.argv[3])
target_selection = sys.argv[4]

def read_raw(path):
    with path.open("r", encoding="utf-8", newline="") as handle:
        return handle.read()

def trim_trailing_separator(value):
    value = re.sub(r"(?:(?:\r\n|\n|\r)[ \t]*)+$", "", value)
    return value if value.strip() else ""

def trim_leading_separator(value):
    value = re.sub(r"^(?:[ \t]*(?:\r\n|\n|\r))+", "", value)
    return value if value.strip() else ""

def join_without_fragment(before, after):
    before = trim_trailing_separator(before)
    after = trim_leading_separator(after)
    return before + ("\n\n" if before and after else "") + after

def join_removed_parts(parts):
    cleaned = []
    last = len(parts) - 1
    for index, part in enumerate(parts):
        if index:
            part = trim_leading_separator(part)
        if index < last:
            part = trim_trailing_separator(part)
        if part:
            cleaned.append(part)
    return "\n\n".join(cleaned)

def remove_fragment(value, fragment):
    parts = value.split(fragment)
    if len(parts) == 1:
        return value
    return join_removed_parts(parts)

def remove_created_matches(value, fragment):
    prefix = [0] * len(fragment)
    matched = 0
    for index in range(1, len(fragment)):
        while matched and fragment[index] != fragment[matched]:
            matched = prefix[matched - 1]
        if fragment[index] == fragment[matched]:
            matched += 1
        prefix[index] = matched

    output = []
    states = []
    inserted_separator = []
    matched = 0

    def push(character, inserted=False):
        nonlocal matched
        while matched and character != fragment[matched]:
            matched = prefix[matched - 1]
        if character == fragment[matched]:
            matched += 1
        output.append(character)
        states.append(matched)
        inserted_separator.append(inserted)
        if matched != len(fragment):
            return False
        del output[-len(fragment):]
        del states[-len(fragment):]
        del inserted_separator[-len(fragment):]
        matched = states[-1] if states else 0
        return True

    for character in value:
        if push(character):
            push("\n", inserted=True)
            push("\n", inserted=True)

    parts = []
    part = []
    index = 0
    while index < len(output):
        if inserted_separator[index]:
            parts.append("".join(part))
            part = []
            while index < len(output) and inserted_separator[index]:
                index += 1
            continue
        part.append(output[index])
        index += 1
    parts.append("".join(part))
    return join_removed_parts(parts)

def remove_fragment_to_fixed_point(value, fragment):
    cleaned = remove_fragment(value, fragment)
    if fragment not in cleaned:
        return cleaned
    return remove_created_matches(cleaned, fragment)

rules = []
for path in sorted(rules_dir.glob("*.md")):
    raw = read_raw(path)
    rules.append((path.stem, raw, parse_rule_source(raw)))
names = {name for name, _rule, _meta in rules}
known_block_names = names | {DOMAIN_INDEX_BLOCK_NAME}
core_rules = [(name, raw, meta) for name, raw, meta in rules if meta.tier == "core"]
domain_rules = [(name, meta) for name, _raw, meta in rules if meta.tier == "domain"]
has_conditional_rules = any(
    meta.tier == "domain" or meta.trigger != "always_on"
    for _name, _raw, meta in rules
)

if not rules:
    raise SystemExit(0)

target_specs = (
    (home / ".claude" / "CLAUDE.md", True),
    (home / ".codex" / "AGENTS.md", False),
    (home / ".gemini" / "GEMINI.md", True),
)
if target_selection == "antigravity":
    target_specs = (target_specs[-1],)
target_inputs = {}
missing_targets = set()
gemini_target = home / ".gemini" / "GEMINI.md"
gemini_modules = antigravity_rule_files(home)
source_issues = [
    issue
    for name, rule, _meta in rules
    for issue in (source_marker_issues(name, rule) + rule_metadata_issues(name, rule))
]
structural_error = bool(source_issues)
for module in gemini_modules:
    content = read_raw(module)
    module_names = names | {match.group(2) for match in MARKER_RE.finditer(content)}
    structural_error = structural_error or bool(
        parse_managed_blocks(content, module_names).issues
    )
for target, _include_priority in target_specs:
    if target.is_symlink() or (target.exists() and not target.is_file()):
        raise SystemExit(
            f"ERROR: refusing to replace non-file rule target {target}; "
            "no files changed."
        )
    if not target.is_file():
        target_inputs[target] = ("", [])
        missing_targets.add(target)
        continue
    original = read_raw(target)
    parse_names = names if target == gemini_target else known_block_names
    parsed = parse_managed_blocks(original, parse_names)
    structural_error = structural_error or bool(parsed.issues)
    # Blocks for rules that were removed from the Hub are still managed
    # output; drop them when they are well formed and do not overlap.
    blocks = list(parsed.blocks)
    stale_names = {match.group(2) for match in MARKER_RE.finditer(original)} - parse_names
    if stale_names:
        stale = parse_managed_blocks(original, stale_names)
        overlaps = any(
            old.start < new.end and new.start < old.end
            for old in stale.blocks
            for new in parsed.blocks
        )
        if stale.issues or overlaps:
            print(
                f"[rules] WARN: left unmatched stale markers in {target}",
                file=sys.stderr,
            )
        else:
            blocks = sorted(blocks + stale.blocks, key=lambda block: block.start)
    target_inputs[target] = (original, blocks)

if structural_error:
    print(
        "ERROR: rule synchronization structural preflight failed; "
        "no files changed.",
        file=sys.stderr,
    )
    raise SystemExit(1)

legacy_candidates = set()
for _name, rule, meta in rules:
    for text_variant in (rule, meta.body):
        for candidate in (
            text_variant,
            text_variant.replace("\r\n", "\n").replace("\r", "\n"),
        ):
            candidate = candidate.strip(" \t\r\n")
            if candidate:
                legacy_candidates.add(candidate)
legacy_candidates = sorted(
    legacy_candidates,
    key=lambda value: (-len(value.encode("utf-8")), value),
)

domain_index_block = (
    build_domain_index_block(domain_rules, rules_dir, home)
    if domain_rules
    else None
)

outputs = []
private_dirs = []
desired_gemini_modules = set()
for target, include_priority in target_specs:
    original, managed_blocks = target_inputs[target]
    text = original
    for managed in reversed(managed_blocks):
        text = join_without_fragment(
            text[:managed.start],
            text[managed.end:],
        )
    for candidate in legacy_candidates:
        text = remove_fragment_to_fixed_point(text, candidate)
    if include_priority and "math-router-rule" in names:
        text = remove_fragment_to_fixed_point(text, MATH_PRIORITY)
    text = trim_trailing_separator(text)
    if target == gemini_target:
        blocks = [
            build_managed_block(name, rule, include_priority)
            for name, rule, _meta in rules
        ]
    else:
        blocks = [
            build_managed_block(name, rule, include_priority)
            for name, rule, _meta in core_rules
        ]
        if domain_index_block is not None:
            blocks.append(domain_index_block)
    aggregate = text + (preferred_newline(text) * 2 if text else "")
    aggregate += "\n\n".join(blocks) + "\n"
    if target == gemini_target and (
        gemini_modules
        or has_conditional_rules
        or len(aggregate.encode("utf-8")) > ANTIGRAVITY_RULE_BYTE_LIMIT
    ):
        unmanaged = text + preferred_newline(text) if text else ""
        if managed_blocks:
            prefix = original[:managed_blocks[0].start]
            if trim_trailing_separator(prefix) == text:
                unmanaged = prefix
        elif trim_trailing_separator(original) == text:
            unmanaged = original
        if len(unmanaged.encode("utf-8")) > ANTIGRAVITY_RULE_BYTE_LIMIT:
            raise SystemExit(
                "ERROR: unmanaged GEMINI.md content exceeds Antigravity's "
                "24000-byte limit; no files changed."
            )
        for (name, _rule, meta), block in zip(rules, blocks):
            module = home / ".gemini" / "config" / "rules" / f"agent-sync-{name}.md"
            if (module.exists() or module.is_symlink()) and module not in gemini_modules:
                raise SystemExit(
                    f"ERROR: refusing to overwrite non-managed rule {module}; "
                    "no files changed."
                )
            header = build_antigravity_rule_header(meta)
            body = header + block + "\n"
            if len(body.encode("utf-8")) > ANTIGRAVITY_RULE_BYTE_LIMIT:
                raise SystemExit(
                    f"ERROR: rule {name} exceeds Antigravity's 24000-byte "
                    "limit as a complete block; no files changed."
                )
            desired_gemini_modules.add(module)
            outputs.append((module, body))
        if target not in missing_targets and unmanaged != original:
            original_bytes = original.encode("utf-8")
            digest = hashlib.sha256(original_bytes).hexdigest()[:16]
            backup = (
                home / ".gemini" / ".agent-sync-backups"
                / f"GEMINI.md.before-modular-{digest}.bak"
            )
            if backup.exists() or backup.is_symlink():
                try:
                    valid_backup = (
                        not backup.is_symlink()
                        and backup.is_file()
                        and backup.read_bytes() == original_bytes
                    )
                except OSError:
                    valid_backup = False
                if not valid_backup:
                    raise SystemExit(
                        f"ERROR: invalid recovery backup at {backup}; "
                        "no files changed."
                    )
            else:
                private_dirs.append(backup.parent)
                outputs.append((backup, original))
        if target not in missing_targets:
            outputs.append((target, unmanaged))
    else:
        outputs.append((target, aggregate))

copilot_dir = home / COPILOT_RULES_DIR
copilot_names = {}

def validate_original(target, original):
    if original is None:
        return
    if target in missing_targets:
        raise SystemExit(
            f"ERROR: rule target appeared during synchronization: {target}; "
            "no files changed."
        )
    name = copilot_names.get(target)
    if name is not None and not is_generated_copilot_rule(name, original):
        raise SystemExit(
            f"ERROR: refusing to overwrite non-managed rule {target}; "
            "no files changed."
        )

for name, rule, _meta in rules if target_selection == "all" else ():
    target = copilot_dir / f"{name}{COPILOT_RULE_SUFFIX}"
    copilot_names[target] = name
    if target.is_file() and not target.is_symlink():
        validate_original(target, target.read_bytes())
    outputs.append((target, build_copilot_rule(name, rule)))

# Retire old always-on contents in the same transaction as the new outputs.
# If the later unlink is denied, only an inactive, empty generated file remains.
stale_gemini_modules = [
    path for path in gemini_modules if path not in desired_gemini_modules
]
outputs.extend(
    (path, ANTIGRAVITY_RETIRED_RULE_HEADER)
    for path in stale_gemini_modules
)

# Backups hold the user's full original files; create their directory private
# only after every check above has passed.
for directory in private_dirs:
    if not directory.exists():
        directory.mkdir(mode=0o700, parents=True)

try:
    publish_outputs(
        ((target, text.encode("utf-8")) for target, text in outputs),
        validate_original=validate_original,
    )
except OutputTransactionError as error:
    if error.recovered:
        detail = "no files changed."
    else:
        detail = "manual recovery required."
    print(
        "ERROR: rule synchronization output transaction failed; " + detail,
        file=sys.stderr,
    )
    raise SystemExit(1)

for target, _text in outputs:
    print(f"  ✓ injected → {target}")
for stale in stale_gemini_modules:
    try:
        if unlink_if_retired_antigravity_rule(stale):
            print(f"  − removed stale → {stale}")
    except OSError:
        print(f"[rules] WARN: retained inactive retired rule: {stale}", file=sys.stderr)
# Copilot gets one generated file per rule; remove the ones whose rule left
# the Hub. Only files carrying our generated header are touched.
if target_selection == "all" and copilot_dir.is_dir():
    for stale in sorted(copilot_dir.glob(f"*{COPILOT_RULE_SUFFIX}")):
        name = stale.name[: -len(COPILOT_RULE_SUFFIX)]
        if name in names or stale.is_symlink() or not stale.is_file():
            continue
        if is_generated_copilot_rule(name, stale.read_bytes()):
            stale.unlink()
            print(f"  − removed stale → {stale}")
PY
