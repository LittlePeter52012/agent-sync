#!/bin/bash
# verify-all.sh — structural verification for hub + tool coverage
# Runtime health is intentionally owned by explicit Doctor callers.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
# shellcheck source=lib.sh
source "$SCRIPT_DIR/lib.sh"
PY="${PYTHON:-python3}"
FAIL=0
FAIL_PREFIX=""

check() {
    local label="$1"; shift
    if "$@"; then
        echo "  ✅ $label"
    else
        echo "  ❌ $label"
        FAIL=$((FAIL + 1))
    fi
}

echo "━━━ agent-sync verify ━━━"
echo "  Hub: $HUB_ROOT"
echo ""

TARGETS_FILE=$(mktemp)
SKILLS_FILE=$(mktemp)
trap 'rm -f "$TARGETS_FILE" "$SKILLS_FILE"' EXIT
skill_target_specs > "$TARGETS_FILE"
read_skill_list > "$SKILLS_FILE"

if "$PY" - "$HUB_ROOT" "$SCRIPT_DIR" "$TARGETS_FILE" "$SKILLS_FILE" <<'PY'
import os
import sys
from pathlib import Path

hub = Path(sys.argv[1])
sys.path.insert(0, sys.argv[2])
target_file = Path(sys.argv[3])
skills_file = Path(sys.argv[4])

from capability_resolver import host_policy_status, resolve_target_policy
from config_inventory import (
    SATISFIED_MCP_STATES,
    _source_specs,
    collect_inventory,
    read_canonical_shared_mcp,
    resolve_mcp_coverage,
)
from host_policy import host_policy_path

home = Path.home()
skills = [line for line in skills_file.read_text(encoding="utf-8").splitlines() if line]
listed = set(skills)
skill_targets = []
for line in target_file.read_text(encoding="utf-8").splitlines():
    target, label, base = line.split("|", 2)
    skill_targets.append((target, label, Path(base)))

resolutions = {}

def resolution(target):
    if target not in resolutions:
        resolutions[target] = resolve_target_policy(target, home, hub)
    return resolutions[target]

def hub_managed(destination, source):
    return (
        destination.is_symlink()
        and os.path.realpath(destination) == os.path.realpath(source)
    )

failures = 0
print("[host policy]")
override_count, host_issue = host_policy_status(home, hub)
if host_issue:
    print(f"  ❌ {host_issue}")
    failures += 1
elif override_count:
    print(f"  ✅ {override_count} override(s) in {host_policy_path(home)}")
else:
    print("  ✅ none")

print("\n[skills]")
if not skills:
    print("  (no shared Skills listed)")
else:
    for skill in skills:
        source = hub / "skills" / skill
        source_ok = (source / "SKILL.md").is_file()
        print(f"  {'✅' if source_ok else '❌'} {skill} @ hub")
        failures += not source_ok
        for target, label, base in skill_targets:
            managed = hub_managed(base / skill, source)
            capability = skill.casefold()
            suppressed = capability in resolution(target).suppressed_skills
            if suppressed:
                ok = not managed
                suffix = " (duplicate Hub link)" if not ok else ""
                owner = resolution(target).skill_owners.get(capability)
                kind = "excluded" if owner == "excluded" else "plugin/policy-owned"
                print(
                    f"  {'✅' if ok else '❌'} {skill} "
                    f"{kind} @ {label}{suffix}"
                )
            else:
                ok = managed
                print(f"  {'✅' if ok else '❌'} {skill} Hub-managed @ {base}")
            failures += not ok
for _target, _label, base in skill_targets:
    for destination in sorted(base.glob("*")):
        name = destination.name
        if name in listed or name.startswith("."):
            continue
        if hub_managed(destination, hub / "skills" / name):
            print(f"  ❌ {name} stale Hub link @ {base}")
            failures += 1

print("\n[mcp]")
shared, issue = read_canonical_shared_mcp(hub)
if issue:
    print("  ❌ Canonical shared MCP configuration is invalid or unreadable.")
    failures += 1
else:
    for target, label, _path, _bucket in _source_specs(home):
        coverage = resolve_mcp_coverage(
            target,
            home,
            hub,
            shared=shared,
            resolution=resolution(target),
        )
        count = sum(
            record["state"] in SATISFIED_MCP_STATES
            for record in coverage.values()
        )
        total = len(coverage)
        ok = count == total
        print(f"  {'✅' if ok else '❌'} {label} shared MCP {count}/{total}")
        for name, record in coverage.items():
            if record["state"] not in SATISFIED_MCP_STATES:
                print(f"      - {name}: {record['state']}")
            elif record["state"] == "disabled-on-host":
                print(f"      · {name}: disabled-on-host — {record.get('reason', '')}")
        failures += not ok

    # Check for live MCPs still present despite being listed in retired-servers.json
    shared_lower = {str(name).lower() for name in shared}
    retired_hits = []
    for inv in collect_inventory(home, hub, shared=shared):
        still_retired = [
            name for name in inv.get("retired", [])
            if name.lower() not in shared_lower
        ]
        if still_retired:
            retired_hits.append((inv["label"], still_retired))
    if retired_hits:
        for label, names in retired_hits:
            print(
                f"  ⚠️  {label} has live retired MCP(s): {', '.join(names)}"
            )
    elif (hub / "mcp" / "retired-servers.json").is_file():
        print("  ✅ 0 live retired MCPs across targets")

# Exit statuses are one byte. A multiple of 256 would otherwise exit zero.
raise SystemExit(min(failures, 255))
PY
then
    :
else
    rc=$?
    FAIL=$((FAIL + rc))
    [ "$rc" -ne 255 ] || FAIL_PREFIX="至少 "
fi

echo ""
echo "[hermes]"
if [ -f "${HERMES_HOME:-$HOME/.hermes}/config.yaml" ]; then
    check "Hermes registers its Hub Skill directory" "$PY" "$SCRIPT_DIR/sync_hermes.py" --check
else
    echo "  (Hermes not configured — skip)"
fi

echo ""
echo "[rules]"
if [ -d "$HUB_ROOT/rules" ] && ls "$HUB_ROOT/rules"/*.md >/dev/null 2>&1; then
    if "$PY" - "$HUB_ROOT" "$SCRIPT_DIR" <<'PY'
import sys
from pathlib import Path

hub = Path(sys.argv[1])
sys.path.insert(0, sys.argv[2])
from rule_blocks import (
    CORE_RULES_BYTE_BUDGET_WARN,
    DOMAIN_INDEX_BLOCK_NAME,
    antigravity_module_header_matches,
    antigravity_rule_files,
    build_domain_index_block,
    build_managed_block,
    copilot_rule_matches,
    estimate_tokens,
    parse_rule_source,
    parse_rule_target,
    rule_metadata_issues,
    source_marker_issues,
)

home = Path.home()
targets = (
    ("Claude", home / ".claude" / "CLAUDE.md"),
    ("Codex", home / ".codex" / "AGENTS.md"),
    ("Gemini", home / ".gemini" / "GEMINI.md"),
)
failures = 0
rules = sorted((hub / "rules").glob("*.md"))
names = {rule.stem for rule in rules}
known_inline_names = names | {DOMAIN_INDEX_BLOCK_NAME}
rule_data = []
invalid_sources = set()
for rule in rules:
    with rule.open("r", encoding="utf-8", newline="") as handle:
        content = handle.read()
    meta = parse_rule_source(content)
    rule_data.append((rule, content, meta))
    if source_marker_issues(rule.stem, content) or rule_metadata_issues(rule.stem, content):
        invalid_sources.add(rule.stem)
        failures += 1
        print(f"  ❌ structural rule error in source {rule.name}")

domain_rules = [
    (rule.stem, meta)
    for rule, _content, meta in rule_data
    if rule.stem not in invalid_sources and meta.tier == "domain"
]
expected_domain_index = (
    build_domain_index_block(domain_rules, hub / "rules", home)
    if domain_rules
    else None
)
gemini_modular = bool(antigravity_rule_files(home)) or any(
    meta.tier == "domain" or meta.trigger != "always_on"
    for _rule, _content, meta in rule_data
)

for label, target in targets:
    parse_names = names if label == "Gemini" else known_inline_names
    parsed = parse_rule_target(target, parse_names)
    if parsed is not None and parsed.issues:
        failures += 1
        print(f"  ❌ structural rule error in {label} target")
        continue
    if label == "Gemini":
        for rule, content, meta in rule_data:
            if rule.stem in invalid_sources:
                continue
            ok = False
            if parsed is not None:
                matching = [
                    block
                    for block in parsed.blocks
                    if block.name == rule.stem
                ]
                expected = build_managed_block(
                    rule.stem,
                    content,
                    include_priority=True,
                )
                ok = len(matching) == 1 and matching[0].text == expected
                if ok and gemini_modular:
                    ok = antigravity_module_header_matches(home, rule.stem, content)
            print(
                f"  {'✅' if ok else '❌'} {label} managed rule {rule.name} ({meta.trigger})"
            )
            failures += not ok
    else:
        for rule, content, meta in rule_data:
            if rule.stem in invalid_sources:
                continue
            ok = False
            if parsed is not None:
                matching = [
                    block
                    for block in parsed.blocks
                    if block.name == rule.stem
                ]
                if meta.tier == "domain":
                    ok = len(matching) == 0
                else:
                    expected = build_managed_block(
                        rule.stem,
                        content,
                        include_priority=label != "Codex",
                    )
                    ok = len(matching) == 1 and matching[0].text == expected
            suffix = " (indexed)" if meta.tier == "domain" else ""
            print(
                f"  {'✅' if ok else '❌'} {label} managed rule {rule.name}{suffix}"
            )
            failures += not ok
        if parsed is not None:
            index_matches = [
                block
                for block in parsed.blocks
                if block.name == DOMAIN_INDEX_BLOCK_NAME
            ]
            if expected_domain_index is not None:
                idx_ok = (
                    len(index_matches) == 1
                    and index_matches[0].text == expected_domain_index
                )
                print(
                    f"  {'✅' if idx_ok else '❌'} {label} domain rules index ({len(domain_rules)} rules)"
                )
                failures += not idx_ok
            elif index_matches:
                print(f"  ❌ {label} unexpected domain rules index")
                failures += 1
for rule, content, _meta in rule_data:
    if rule.stem in invalid_sources:
        continue
    ok = copilot_rule_matches(home, rule.stem, content)
    print(f"  {'✅' if ok else '❌'} Copilot managed rule {rule.name}")
    failures += not ok

core_bodies = [
    meta.body
    for rule, _content, meta in rule_data
    if rule.stem not in invalid_sources and meta.tier == "core"
]
domain_bodies = [
    meta.body
    for rule, _content, meta in rule_data
    if rule.stem not in invalid_sources and meta.tier == "domain"
]
core_text = "\n\n".join(core_bodies)
domain_text = "\n\n".join(domain_bodies)
core_bytes = len(core_text.encode("utf-8"))
core_tokens = estimate_tokens(core_text)
index_bytes = (
    len(expected_domain_index.encode("utf-8"))
    if expected_domain_index is not None
    else 0
)
index_tokens = (
    estimate_tokens(expected_domain_index)
    if expected_domain_index is not None
    else 0
)
domain_bytes = len(domain_text.encode("utf-8"))
domain_tokens = estimate_tokens(domain_text)
print("\n[context budget]")
print(
    f"  core always-on: {len(core_bodies)} rule(s), {core_bytes} B (~{core_tokens} est. tok)"
)
if domain_bodies:
    print(
        f"  domain on-demand: {len(domain_bodies)} rule(s), {domain_bytes} B (~{domain_tokens} est. tok, offloaded); "
        f"index {index_bytes} B (~{index_tokens} est. tok)"
    )
if core_bytes > CORE_RULES_BYTE_BUDGET_WARN:
    print(
        f"  ⚠️  always-on core rules exceed {CORE_RULES_BYTE_BUDGET_WARN} B budget "
        f"({core_bytes} B / ~{core_tokens} est. tok)"
    )
else:
    print(
        f"  ✅ always-on core rules within {CORE_RULES_BYTE_BUDGET_WARN} B budget "
        f"({core_bytes} B / ~{core_tokens} est. tok)"
    )
raise SystemExit(min(failures, 255))
PY
    then
        :
    else
        rc=$?
        FAIL=$((FAIL + rc))
        [ "$rc" -ne 255 ] || FAIL_PREFIX="至少 "
    fi
else
    echo "  (no rules — skip)"
fi

echo ""
if [ "$FAIL" -eq 0 ]; then
    echo "全部通过 ✅"
else
    echo "${FAIL_PREFIX}$FAIL 项失败 ❌"
    exit 1
fi
