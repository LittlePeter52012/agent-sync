<p align="right">
  English · <a href="README.zh-CN.md">简体中文</a>
</p>

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/readme/agent-sync-hero-dark.svg">
  <source media="(prefers-color-scheme: light)" srcset="assets/readme/agent-sync-hero-light.svg">
  <img alt="agent-sync connects one private Hub to multiple AI agents" src="assets/readme/agent-sync-hero-light.svg">
</picture>

<p align="center">
  <strong>One private Hub for Skills, MCP servers, rules, and capability ownership across your AI agents.</strong>
</p>

<p align="center">
  <a href="https://github.com/LittlePeter52012/agent-sync/actions/workflows/test.yml"><img alt="Tests" src="https://github.com/LittlePeter52012/agent-sync/actions/workflows/test.yml/badge.svg"></a>
  <a href="https://github.com/LittlePeter52012/agent-sync/releases/latest"><img alt="Latest release" src="https://img.shields.io/github/v/release/LittlePeter52012/agent-sync?style=flat-square&color=4f46e5"></a>
  <a href="LICENSE"><img alt="AGPL-3.0-only License" src="https://img.shields.io/badge/license-AGPL--3.0--only-22c55e?style=flat-square"></a>
  <img alt="Python 3.10+" src="https://img.shields.io/badge/python-3.10%2B-0891b2?style=flat-square">
  <img alt="macOS and Linux" src="https://img.shields.io/badge/platform-macOS%20%C2%B7%20Linux-64748b?style=flat-square">
  <img alt="Local-first" src="https://img.shields.io/badge/design-local--first-0f766e?style=flat-square">
</p>

<p align="center">
  <a href="#why-agent-sync">Why</a> ·
  <a href="#60-second-quick-start">Quick start</a> ·
  <a href="#supported-tools">Supported tools</a> ·
  <a href="#how-it-works">How it works</a> ·
  <a href="#safety-by-design">Safety</a> ·
  <a href="#command-reference">Commands</a>
</p>

## Why agent-sync

Using several AI coding agents creates a configuration problem before it creates
an intelligence problem:

- every product stores Skills, MCP servers, and instructions in different places;
- a product plugin and a shared Hub can expose the same capability twice;
- shared definitions, machine-local paths, and credentials need different owners.

`agent-sync` turns those scattered configurations into one auditable system. The
public repository contains only the synchronizer. Your desired shared state lives
in a separate private Hub, while product-owned plugins and local credentials stay
with their products.

## What makes it different

| Capability | What agent-sync does |
|---|---|
| Skills | Symlinks an explicit Hub allowlist to supported agents |
| MCP | Merges shared servers without replacing tool-only servers or local secrets |
| Rules | Injects managed blocks while preserving unrelated instructions |
| Ownership | Selects one effective provider per capability and target |
| Promotion | Ranks existing configs, previews a source, and promotes only after an explicit command |
| Health | Explains drift through `status`, `verify`, `doctor`, and `fix --dry-run` |

This is a control plane, not a second plugin manager. Native extensions remain
owned by Cursor, Codex, Claude, Gemini, VS Code, or their original product.

## 60-second quick start

Requirements: macOS or Linux, Bash, Git, and Python 3.10 or later. No Python
packages to install; the synchronizer uses only the standard library.

```bash
git clone https://github.com/LittlePeter52012/agent-sync.git ~/.local/share/agent-sync
mkdir -p ~/.local/bin
ln -sf ~/.local/share/agent-sync/bin/agent-sync ~/.local/bin/agent-sync
export PATH="$HOME/.local/bin:$PATH"   # if ~/.local/bin is not on PATH yet

agent-sync init
```

**Optional — let Claude Code drive it.** The repository is also a Claude Code
plugin marketplace. The plugin adds a Skill that runs the read-only checks for
you and asks before anything that writes:

```text
/plugin marketplace add LittlePeter52012/agent-sync
/plugin install agent-sync@agent-sync
```

The public `agent-sync` repository is the synchronizer. `init` creates a
separate, empty private Agent Hub at `~/.config/agent-hub`; it does not activate
the demonstration Skills, MCP servers, rules, or hooks from this repository.

**If one Agent is already configured the way you want:**

```bash
agent-sync sources
# Replace TOOL with the recommended source shown above.
agent-sync sync --from TOOL --dry-run
agent-sync sync --from TOOL
agent-sync verify --strict --scope managed
```

**If you are starting from scratch:**

```bash
# Edit manifest.yaml, skills/, mcp/shared-servers.json, and optional rules/.
agent-sync all
agent-sync verify --strict --scope managed
```

`sources` is read-only. `sync --from` previews the MCP changes before promotion;
it never chooses a source from modification time alone. `all` distributes the
current Hub state and runs managed verification, without discovering or
approving package updates. `agent-sync sync` remains the direct Hub-to-targets
command; use `agent-sync doctor --runtime` for a broader local health report.

## Supported tools

| Surface | Skills | Shared MCP | Managed rules | Scope notes |
|---|:---:|:---:|:---:|---|
| Codex / ChatGPT | ✓ | ✓ | ✓ | Preserves product plugins and tool-only MCP |
| Claude Code | ✓ | ✓ | ✓ | Uses the official user-scoped MCP CLI |
| Cursor | ✓ | ✓ | — | Product plugins can own reviewed capabilities |
| Gemini CLI | ✓ | ✓ | ✓ | Uses the official `~/.agents/skills` alias |
| Gemini global | ✓ | ✓ | ✓ | Separate global configuration surface |
| Antigravity App | ✓ | ✓ | shared | Independent App surface |
| Antigravity CLI (`agy`) | ✓ | ✓ | shared | Preferred Antigravity automation interface |
| Antigravity IDE | ✓ | ✓ | shared | Independent IDE configuration and extension state |
| OpenCode | ✓ | ✓ | — | OpenCode-only orchestration stays product-owned |
| VS Code / Copilot | ✓ | ✓ | ✓ | Includes existing VS Code Profiles |
| Hermes | ✓ | — | — | Own `~/.hermes/hub-skills` target registered through native `skills.external_dirs` in the default config and detected profiles |
| Multica | allowlist | — | allowlist | Optional, explicit control-plane adapter only |

“Shared” means the Gemini/Antigravity family consumes the single managed global
rule surface rather than receiving duplicate rule files.

## How it works

```mermaid
flowchart LR
    S["Local Agent source"] -->|"sources + explicit dry-run"| P["Promotion preview"]
    P --> H[("Private Hub<br/>Skills · MCP · Rules · Ownership")]
    H --> M["Per-target merge"]
    M --> A["Codex · Cursor · Claude · Gemini<br/>Antigravity · OpenCode · Copilot · Hermes"]
    A --> V{"verify / doctor"}
    V -->|"healthy"| R["Ready"]
    V -->|"drift"| F["fix --dry-run → fix"]
    F --> M
```

The Hub is the desired shared state. Target adapters translate that state to
each product's format, preserve target-owned values, and verify the result.

## Safety by design

- **Public tool, private state.** This repository contains generic code and
  examples; personal Skills, MCP definitions, rules, and retired names belong
  in the private Hub.
- **Credentials stay local.** Hub definitions use `${ENV_VAR}` placeholders.
  Existing target credentials can be preserved without being printed.
- **One owner per capability.** A reviewed product plugin can suppress the
  matching Hub bundle for that target, preventing duplicate tools.
- **One mutation interface.** Do not update the same object through a CLI and an
  MCP at the same time.
- **Local execution is not an offline guarantee.** A locally launched CLI or MCP
  may still send data to its configured cloud API; execution location and data
  destination are reported separately.
- **Fail closed.** Ambiguous owners, malformed policy, unsafe public/private
  boundaries, and unresolved placeholders stop the operation.

## Common workflows

```bash
agent-sync status                              # concise coverage overview
agent-sync ownership                          # explain capability providers
agent-sync verify                             # structural verification
agent-sync verify --strict --scope managed    # Hub-managed runtime gate
agent-sync fix --dry-run                       # preview deterministic repairs
agent-sync audit                              # tokens, PII, and repo visibility
```

## Command reference

| Command | Purpose |
|---|---|
| `agent-sync init` | Create an empty private Hub starter; examples stay opt-in |
| `agent-sync sources [--json]` | Rank local MCP source candidates without writing |
| `agent-sync sync [--from TOOL] [--dry-run\|--yes]` | Distribute Hub state or explicitly promote one MCP source first |
| `agent-sync skills [--force]` | Link allowlisted Skills to supported tools |
| `agent-sync mcp` | Merge shared MCP while keeping target-owned servers and secrets |
| `agent-sync rules` | Reconcile managed instruction blocks |
| `agent-sync ownership [CAPABILITY] [--target TARGET] [--json]` | Explain the effective provider |
| `agent-sync trace mcp NAME` | Show secret-free MCP ownership and locations |
| `agent-sync list` / `status` | Show coverage and current state |
| `agent-sync verify [--strict] [--scope all\|managed]` | Verify structure and optional runtime health |
| `agent-sync doctor [--runtime] [--strict] [--scope all\|managed]` | Diagnose configuration, ownership, and runtime health |
| `agent-sync fix [--dry-run]` | Preview or apply bounded deterministic repairs |
| `agent-sync all [--force]` | Full Skills + MCP + Rules sync and managed runtime gate |
| `agent-sync test [--live]` | Run Python, syntax, privacy, and Bash evaluation suites; `--live` also runs a real second `agent-sync all` |
| `agent-sync update [--check] [--hub] [--sync]` | Update the tool and optionally the Hub and targets |
| `agent-sync pull` / `push [-m MSG]` | Pull or privacy-check and push the private Hub |

<details>
<summary><strong>Gemini and Antigravity surfaces</strong></summary>

Gemini CLI, Gemini global, Antigravity App, Antigravity CLI, and Antigravity IDE
are separate configuration consumers. The standalone Antigravity CLI is `agy`;
an executable named `antigravity` may only launch the desktop app. Skills remain
Hub-backed links, MCP merges preserve local servers and credentials, and shared
rules default to `~/.gemini/GEMINI.md`.

To repair only Antigravity's global rules, run
`agent-sync rules --target antigravity`; it does not write Claude, Codex, or
Copilot targets. Plain `agent-sync rules` still updates every rule target. When
the generated `~/.gemini/GEMINI.md` would exceed Antigravity's 24,000-byte
per-file limit, the synchronizer keeps the user-owned content there and moves
each complete managed rule to `~/.gemini/config/rules/agent-sync-*.md` with
`trigger: always_on`. The original file is first saved under
`~/.gemini/.agent-sync-backups/`. Later runs remove only generated modules that
carry the agent-sync header. A single rule that is too large as a complete
block, or a same-named file owned by the user, stops the run without
truncating or overwriting anything.

</details>

<details>
<summary><strong>Plugins and capability ownership</strong></summary>

Target selection can be `auto`, `hub`, `plugin:&lt;id&gt;`,
`target:&lt;provider&gt;`, or `disabled`. `auto` accepts only reviewed identities
with current enablement evidence. Missing explicit owners, conflicting reviewed
providers, malformed policy, and uncertain product state are reported instead
of silently duplicating a capability. Agent Sync never installs, removes, or
authenticates product plugins.

</details>

<details>
<summary><strong>Multica and remote deployment</strong></summary>

`agent-sync multica` is read-only by default; `--apply` changes only allowlisted
Multica Skills, assignments, and Squad fields from the private Hub. Ordinary
`sync`, `all`, and `fix` never invoke it.

`agent-sync deploy HOST` performs a read-only SSH preflight. The explicit
`--apply` form streams committed tool and Hub archives, preserves a remote
backup, and runs synchronization without copying product credentials.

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

`all` reads only the cached advisory. It never discovers, approves, or pins an
upgrade on its own.

</details>

## Private Hub layout

```text
~/.config/agent-hub/
  manifest.yaml              # explicit Skill allowlist, optional per-target exclusions
  skills/<name>/SKILL.md
  mcp/shared-servers.json    # shared definitions with ${ENV} placeholders
  mcp/retired-servers.json
  policies/tool-scopes.json
  multica/desired-state.json
  rules/*.md
```

Environment variables:

- `AGENT_HUB_ROOT` — private Hub path, default `~/.config/agent-hub`
- `AGENT_SYNC_HOME` — tool installation path, normally auto-detected

## Host-local policy

Some decisions belong to one machine, not to the Hub. `~/.config/agent-sync/host-policy.json`
can disable a Hub capability for chosen targets on that host only, for example when the Hub
selects a product plugin the host does not have and the Hub MCP fallback is unwanted there.
The file lives outside the Hub and the tool checkout, so it is never distributed and
`agent-sync deploy` neither ships nor replaces it. See
[`examples/host-policy.json`](examples/host-policy.json):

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

Only `"selection": "disabled"` is supported, `reason` is required, and every capability must
exist in the Hub policy. Such targets resolve to `disabled-on-host` with the reason, which
sync, verify and Doctor treat as satisfied. An invalid file stops `agent-sync sync` before
anything changes.

## Related projects

| Repository | Visibility | Role |
|---|---|---|
| `agent-sync` (this repository) | Public | Synchronizer: reads a Hub and writes each agent's Skills, MCP servers, and rules |
| Your Hub, e.g. `~/.config/agent-hub` | Private | Desired state: Skill allowlist, shared MCP definitions, rules, ownership policy |
| [skill-router](https://github.com/LittlePeter52012/skill-router) (`skrt`) | Public | Optional: indexes the agents' Skill directories and returns the best matches for a request |

agent-sync never stores Hub content, so keep your Hub in a private repository.
skrt needs no Hub access: it reads the Skill directories, such as
`~/.agents/skills`, after agent-sync has linked the Hub's Skills there.

## Contributing

Keep public changes generic and reproducible. Run `agent-sync test` and
`agent-sync audit` before publishing. Never commit personal Hub content,
credentials, machine-specific absolute paths, or product authentication state.

## License

`agent-sync` is licensed under the [GNU Affero General Public License, version 3](LICENSE) (`AGPL-3.0-only`).
Copyright © 2026 LittlePeter52012.

If you distribute a modified or derivative version, you must license the covered work under AGPLv3 and provide its corresponding source code as required by the license. If users interact with your modified version over a network, you must also offer those users its corresponding source code at no charge.

Running `agent-sync` as a standalone tool leaves the licensing of independent projects unchanged. Versions previously released under MIT remain available under their original terms.
