<p align="right">
  <strong>English</strong> · <a href="README.zh-CN.md">简体中文</a>
</p>

<p align="center">
  <sub><strong><a href="https://agenttools.cc/">Local-First Agent Toolkit</a></strong> · <a href="templates/hub">Agent Hub (template)</a> · <strong>agent-sync</strong> · <a href="https://github.com/LittlePeter52012/agent-watchdog">agent-watchdog</a> · <a href="https://github.com/LittlePeter52012/skill-router">skill-router</a></sub>
</p>

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/readme/agent-sync-hero-dark.svg">
  <source media="(prefers-color-scheme: light)" srcset="assets/readme/agent-sync-hero-light.svg">
  <img alt="agent-sync connects one private Hub to multiple AI coding agents" src="assets/readme/agent-sync-hero-light.svg">
</picture>

<p align="center">
  <strong>One private Hub for Skills, MCP servers, rules, and capability ownership across your AI coding agents.</strong>
</p>

<p align="center">
  <a href="https://github.com/LittlePeter52012/agent-sync/actions/workflows/test.yml"><img alt="Tests" src="https://img.shields.io/github/actions/workflow/status/LittlePeter52012/agent-sync/test.yml?style=flat-square&label=tests"></a>
  <a href="https://github.com/LittlePeter52012/agent-sync/releases/latest"><img alt="Latest release" src="https://img.shields.io/github/v/release/LittlePeter52012/agent-sync?style=flat-square&color=4f46e5"></a>
  <a href="LICENSE"><img alt="Apache-2.0 License" src="https://img.shields.io/badge/license-Apache--2.0-22c55e?style=flat-square"></a>
  <img alt="Python 3.10+ stdlib only" src="https://img.shields.io/badge/python-3.10%2B%20stdlib%20only-0891b2?style=flat-square">
  <img alt="macOS and Linux" src="https://img.shields.io/badge/platform-macOS%20%C2%B7%20Linux-64748b?style=flat-square">
  <img alt="Local-first" src="https://img.shields.io/badge/design-local--first-0f766e?style=flat-square">
</p>

<p align="center">
  <a href="#why-agent-sync">Why</a> ·
  <a href="#60-second-quick-start">Quick start</a> ·
  <a href="#supported-tools">Supported tools</a> ·
  <a href="#how-it-works">How it works</a> ·
  <a href="#safety-by-design">Safety</a> ·
  <a href="#command-reference">Commands</a> ·
  <a href="ROADMAP.md">Roadmap</a> ·
  <a href="CHANGELOG.md">Changelog</a>
</p>

---

## Why agent-sync

Configure an MCP server or Skill in Claude Code, switch to Codex or Cursor, and you have to wire it up all over again. Copy config files blindly and things break even faster:

- **Scattered formats:** every agent stores Skills, MCP servers, and rules in its own path and schema.
- **Duplicate tools:** a native product plugin and your shared config can expose the same capability twice.
- **Boundary leaks:** shared definitions, machine-local paths, and API credentials should never live in the same place.

`agent-sync` turns those scattered files into one auditable, local-first control plane. This public repository ships only the synchronizer (Bash + Python 3.10+ standard library, **zero third-party dependencies**). Your desired shared state stays in your own private Hub, while product plugins and local credentials stay with their products.

## What makes it different

| Area | How `agent-sync` handles it |
|---|---|
| **Skills** | Symlinks an explicit Hub allowlist to every supported agent without polluting native plugin folders |
| **MCP servers** | Merges shared definitions while preserving tool-only servers and existing local secrets |
| **Rules** | Injects managed instruction blocks in place while keeping your unrelated instructions intact |
| **Capability ownership** | Picks one effective provider per capability and target so plugins and Hub never collide |
| **Safe promotion** | Ranks existing local configs, previews exact diffs with `--dry-run`, and promotes only on explicit confirmation |
| **Drift & health** | Explains and repairs configuration drift via `status`, `verify`, `doctor`, and `fix --dry-run` |

> [!NOTE]
> `agent-sync` is a **configuration control plane**, not a second plugin manager. Native extensions remain owned by Claude Code, Codex, Cursor, Gemini, VS Code, or their original product.

## 60-second quick start

**Requirements:** macOS or Linux, Bash, Git, and Python 3.10+. No `pip install` needed — only the Python standard library.

### 1. Install the CLI and initialize a private Hub

```bash
git clone https://github.com/LittlePeter52012/agent-sync.git ~/.local/share/agent-sync
mkdir -p ~/.local/bin
ln -sf ~/.local/share/agent-sync/bin/agent-sync ~/.local/bin/agent-sync
export PATH="$HOME/.local/bin:$PATH"   # add to your shell profile if needed

agent-sync init
```

`init` creates a clean, empty private Hub at `~/.config/agent-hub` without activating any example Skills, MCP servers, rules, or hooks from this repository.

### 2. Import from an already-configured Agent (or start from scratch)

**If one Agent is already configured the way you want:**

```bash
agent-sync sources
# Replace TOOL with the recommended source shown above (e.g. claude, codex, cursor)
agent-sync sync --from TOOL --dry-run
agent-sync sync --from TOOL
agent-sync verify --strict --scope managed
```

Example read-only preview from `agent-sync sources`:

```text
Agent Sync MCP Sources
──────────────────────────────────────────────────────────────────────────────
Source                   Ready   MCP   Shared  Local  Findings
Claude                   yes     3     0       3      —

Recommended preview: agent-sync sync --from claude --dry-run
Promotion is always explicit; agent-sync never promotes by timestamp alone.
```

**If you are starting from scratch:**

```bash
# Edit ~/.config/agent-hub/{manifest.yaml,skills/,mcp/shared-servers.json,rules/}
agent-sync all
agent-sync verify --strict --scope managed
```

> [!TIP]
> `sources` is strictly read-only. `sync --from` previews MCP additions, updates, and removals before writing anything. `agent-sync sync` distributes the current Hub to all targets; `agent-sync all` runs a full Skills + MCP + Rules sync with a managed verification gate; `agent-sync doctor --runtime` gives a broader local health report.

### Optional: let Claude Code drive it

This repository is also a Claude Code plugin marketplace. The bundled Skill runs read-only checks automatically and asks before any command that modifies files:

```text
/plugin marketplace add LittlePeter52012/agent-sync
/plugin install agent-sync@agent-sync
```

## Supported tools

| Tool / Surface | Skills | Shared MCP | Managed rules | Scope notes |
|---|:---:|:---:|:---:|---|
| **Claude Code** | ✓ | ✓ | ✓ | Uses the official user-scoped MCP CLI |
| **Codex / ChatGPT** | ✓ | ✓ | ✓ | Preserves product plugins and tool-only MCP |
| **Cursor** | ✓ | ✓ | — | Reviewed product plugins can own matching capabilities |
| **VS Code / Copilot** | ✓ | ✓ | ✓ | Includes existing VS Code Profiles |
| **Gemini CLI** | ✓ | ✓ | ✓ | Uses the official `~/.agents/skills` alias |
| **Gemini global** | ✓ | ✓ | ✓ | Separate global configuration surface |
| **Antigravity App** | ✓ | ✓ | shared | Independent App surface |
| **Antigravity CLI (`agy`)** | ✓ | ✓ | shared | Preferred Antigravity automation interface |
| **Antigravity IDE** | ✓ | ✓ | shared | Independent IDE configuration and extension state |
| **OpenCode** | ✓ | ✓ | — | OpenCode-only orchestration stays product-owned |
| **Hermes** | ✓ | — | — | Registers `~/.hermes/hub-skills` via native `skills.external_dirs` |
| **Multica** | allowlist | — | allowlist | Optional, explicit control-plane adapter only |

*“shared” means the Gemini / Antigravity family consumes one managed global rule surface instead of duplicating rule files.*

## How it works

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/readme/agent-sync-arch-dark.svg">
  <source media="(prefers-color-scheme: light)" srcset="assets/readme/agent-sync-arch-light.svg">
  <img alt="agent-sync four-stage workflow: Discover and preview, Private Hub, Per-Target Merge, and Health verification with drift recovery loop" src="assets/readme/agent-sync-arch-light.svg">
</picture>

The Hub holds your desired shared state. Per-target adapters translate that state into each product's native format, preserve target-owned entries, and verify the result.

## Safety by design

| Guarantee | Behavior |
|---|---|
| **Public tool, private state** | This repository contains generic code and examples only; personal Skills, MCP definitions, rules, and retired names live in your private Hub. |
| **Credentials stay local** | Hub definitions use `${ENV_VAR}` placeholders; existing target credentials are preserved in place without ever being printed. |
| **One owner per capability** | A reviewed product plugin suppresses the matching Hub bundle on that target so tools are never duplicated. |
| **One mutation interface** | Each operation uses one interface; never mutate the same object through a CLI and an MCP concurrently. |
| **Execution vs. destination** | Local launch does not imply offline execution — execution location and cloud API destination are reported separately. |
| **Fail closed** | Ambiguous owners, malformed policy, unsafe public/private boundaries, or unresolved placeholders stop before writing. |

## Common workflows

```bash
agent-sync status                              # concise coverage overview
agent-sync ownership                           # explain effective capability providers
agent-sync verify                              # structural verification
agent-sync verify --strict --scope managed     # Hub-managed runtime gate
agent-sync fix --dry-run                       # preview bounded deterministic repairs
agent-sync audit                               # check tokens, PII, and repo visibility
```

## Command reference

| Category | Command | Purpose |
|---|---|---|
| **Setup & Sync** | `agent-sync init` | Create an empty private Hub starter (examples stay opt-in) |
| | `agent-sync sources [--json]` | Rank local MCP source candidates (read-only) |
| | `agent-sync sync [--from TOOL] [--dry-run\|--yes]` | Distribute Hub state, or explicitly promote one MCP source first |
| | `agent-sync skills [--force]` | Link allowlisted Skills to supported tools |
| | `agent-sync mcp` | Merge shared MCP while keeping target-owned servers and secrets |
| | `agent-sync rules` | Reconcile managed instruction blocks |
| | `agent-sync all [--force]` | Full Skills + MCP + Rules sync and managed runtime gate |
| **Inspect & Audit** | `agent-sync list` / `status` | Show coverage and current state |
| | `agent-sync ownership [CAPABILITY] [--target TARGET] [--json]` | Explain the effective provider per capability and target |
| | `agent-sync trace mcp NAME` | Show secret-free MCP ownership and file locations |
| | `agent-sync verify [--strict] [--scope all\|managed]` | Verify structure and optional runtime health |
| | `agent-sync doctor [--runtime] [--strict] [--scope all\|managed]` | Diagnose configuration, ownership, and runtime health |
| | `agent-sync audit` | Scan for tokens, private paths, and repo visibility issues |
| **Repair & Maintain** | `agent-sync fix [--dry-run]` | Preview or apply bounded deterministic repairs |
| | `agent-sync test [--live]` | Run Python, syntax, privacy, and Bash suites (`--live` also runs a real `agent-sync all`) |
| | `agent-sync update [--check] [--hub] [--sync]` | Update the tool and optionally the Hub and targets |
| | `agent-sync pull` / `push [-m MSG]` | Pull or privacy-check and push the private Hub |

## Advanced topics

<details>
<summary><strong>Gemini and Antigravity surfaces</strong></summary>

Gemini CLI, Gemini global, Antigravity App, Antigravity CLI, and Antigravity IDE are separate configuration consumers. The standalone Antigravity CLI is `agy`; an executable named `antigravity` may only launch the desktop app. Skills remain Hub-backed links, MCP merges preserve local servers and credentials, and shared rules default to `~/.gemini/GEMINI.md`.

To repair only Antigravity's global rules, run `agent-sync rules --target antigravity`; it does not write Claude, Codex, or Copilot targets. Plain `agent-sync rules` still updates every rule target. When the generated `~/.gemini/GEMINI.md` would exceed Antigravity's 24,000-byte per-file limit, the synchronizer keeps user-owned content there and moves each complete managed rule to `~/.gemini/config/rules/agent-sync-*.md` with `trigger: always_on`. The original file is first backed up under `~/.gemini/.agent-sync-backups/`. Later runs remove only generated modules that carry the agent-sync header. A single rule that is too large as a complete block, or a same-named file owned by the user, stops the run without truncating or overwriting anything.

</details>

<details>
<summary><strong>Plugins and capability ownership</strong></summary>

Target selection can be `auto`, `hub`, `plugin:<id>`, `target:<provider>`, or `disabled`. `auto` accepts only reviewed identities with current enablement evidence. Missing explicit owners, conflicting reviewed providers, malformed policy, and uncertain product state are reported instead of silently duplicating a capability. `agent-sync` never installs, removes, or authenticates product plugins.

</details>

<details>
<summary><strong>Host-local policy</strong></summary>

Some decisions belong to one machine rather than the shared Hub. `~/.config/agent-sync/host-policy.json` can disable a Hub capability for chosen targets on that host only — for example when the Hub selects a product plugin the host does not have and the Hub MCP fallback is unwanted there. The file lives outside the Hub and the tool checkout, so it is never distributed and `agent-sync deploy` neither ships nor replaces it. See [`examples/host-policy.json`](examples/host-policy.json):

```json
{
  "schema_version": 1,
  "capability_ownership": {
    "capabilities": {
      "<capability>": {
        "targets": {
          "<target>": { "selection": "disabled", "reason": "<why>" }
        }
      }
    }
  }
}
```

Only `"selection": "disabled"` is supported, `reason` is required, and every capability must exist in the Hub policy. Such targets resolve to `disabled-on-host` with the reason, which `sync`, `verify`, and `doctor` treat as satisfied. An invalid file stops `agent-sync sync` before anything changes.

</details>

<details>
<summary><strong>Multica and remote SSH deployment</strong></summary>

`agent-sync multica` is read-only by default; `--apply` changes only allowlisted Multica Skills, assignments, and Squad fields from the private Hub. Ordinary `sync`, `all`, and `fix` never invoke it.

`agent-sync deploy HOST` performs a read-only SSH preflight. The explicit `--apply` form streams committed tool and Hub archives, preserves a remote backup, and runs synchronization without copying product credentials.

</details>

<details>
<summary><strong>Reviewed MCP dependency maintenance</strong></summary>

```bash
agent-sync deps check --json
# Review primary release notes and compatibility.
agent-sync deps pin SERVER VERSION --dry-run
agent-sync deps pin SERVER VERSION --apply
agent-sync deps smoke SERVER --target cursor
agent-sync test
agent-sync sync
```

`all` reads only the cached advisory. It never discovers, approves, or pins an upgrade on its own.

</details>

## Private Hub layout

```text
~/.config/agent-hub/
├── manifest.yaml              # explicit Skill allowlist, optional per-target exclusions
├── skills/<name>/SKILL.md     # your shared Skills
├── mcp/
│   ├── shared-servers.json    # shared MCP definitions using ${ENV_VAR} placeholders
│   └── retired-servers.json   # deprecated server names to prune cleanly
├── policies/tool-scopes.json  # capability ownership rules
├── multica/desired-state.json # optional explicit Multica control-plane config
└── rules/*.md                 # managed global instructions
```

**Environment variables:**
- `AGENT_HUB_ROOT` — private Hub path (default: `~/.config/agent-hub`)
- `AGENT_SYNC_HOME` — tool installation path (normally auto-detected)

## Related projects

> **Configure once. Work across agents. Stay in control.**  
> Create your private **Agent Hub** with `agent-sync init`, share your setup across coding agents with **`agent-sync`**, and pair [`agent-watchdog`](https://github.com/LittlePeter52012/agent-watchdog) (CLI wake cues + bundled review rule) so a second AI audits deliverables, returns missed items to re-check, and closes on pass or escalates after 2 tries per issue. Optional companion: [`skill-router`](https://github.com/LittlePeter52012/skill-router) routes synced local Skills in `<50ms`.

<p align="center">
  <img alt="Local-First Agent Toolkit: Private Agent Hub, agent-sync, agent-watchdog, and optional skill-router" src="assets/readme/toolkit-series-en.png" width="100%">
</p>

| Component | Visibility | Role in the series |
|---|---|---|
| [Agent Hub](templates/hub) (`~/.config/agent-hub`) | **Private** (on your machine) | **Define:** your Skill allowlist, shared MCP definitions, rules, and ownership policy initialized via `agent-sync init` |
| **`agent-sync`** (this repo) | Open Source | **Sync:** distributes Skills, MCP servers, and rules from your private Hub to 8+ coding agents |
| [agent-watchdog](https://github.com/LittlePeter52012/agent-watchdog) | Open Source | **Watch:** CLI wakes a second AI on finish, disconnect, or stall; the supervisor audits requirements per rule, returns gaps to re-check, and closes on pass or escalates after 2 tries per issue |
| [skill-router](https://github.com/LittlePeter52012/skill-router) (`skrt`) | Open Source · Optional | **Discover:** indexes synced Skill directories and routes 300+ local Skills in `<50ms` |

`agent-sync` never stores Hub content, so keep your Hub in a private repository. `skrt` needs no Hub access — it reads the synced Skill directories (such as `~/.agents/skills`) directly after `agent-sync` links them. `agent-watchdog` works standalone and can also have its Skill and rule presets distributed across agents via `agent-sync`.

## Contributing & security

Keep public changes generic and reproducible. See [CONTRIBUTING.md](CONTRIBUTING.md) for development setup and PR checks, and [ROADMAP.md](ROADMAP.md) for current maintenance priorities. Run `agent-sync test` and `agent-sync audit` before opening a PR or publishing. Never commit personal Hub content, credentials, machine-specific absolute paths, or product authentication state. Security reporting instructions are in [SECURITY.md](SECURITY.md).

## License

`agent-sync` is licensed under the [Apache License, Version 2.0](LICENSE) (`Apache-2.0`), with informational attribution in [NOTICE](NOTICE).
Copyright © 2026 LittlePeter52012.

Under Section 4 of the Apache License 2.0, redistributions (with or without modifications) must include a copy of [LICENSE](LICENSE), prominent notices on any modified files, and applicable copyright/attribution notices in source form; distributed derivative works must include a readable copy of applicable attribution notices from [NOTICE](NOTICE) in a `NOTICE` file, accompanying source/documentation, or a third-party notices display (private use or modification alone does not trigger redistribution notice obligations, and `NOTICE` does not add terms to the License). This license does not grant trademark rights (Section 6).

Running `agent-sync` as a standalone tool leaves the licensing of independent projects unchanged. Versions previously released under MIT (including `v1.15.0`) or `AGPL-3.0-only` remain available under each tag's original `LICENSE`.
