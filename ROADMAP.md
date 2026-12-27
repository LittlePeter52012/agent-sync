# Roadmap

`agent-sync` is the configuration control plane of the [Local-First Agent Toolkit](https://agenttools.cc/) (`Agent Hub`, `agent-sync`, [`agent-watchdog`](https://github.com/LittlePeter52012/agent-watchdog), and optional [`skill-router`](https://github.com/LittlePeter52012/skill-router)).

This roadmap outlines active maintenance priorities and planned milestones. Items are scoped around keeping multi-agent configuration portable, auditable, and strictly local-first.

## Current baseline (`v1.16.0`)

- Single-source private Hub (`agent-sync init`) distributing Skills, shared MCP server definitions, and managed instruction blocks across Claude Code, Codex, Cursor, VS Code / Copilot, Gemini CLI, Antigravity (App / CLI / IDE), OpenCode, and Hermes.
- Semantic capability ownership (`agent-sync ownership`) and host-local overrides (`~/.config/agent-sync/host-policy.json`) so native plugins and shared Hub configs never collide.
- Guarded MCP dependency maintenance (`deps check`, `deps pin --dry-run/--apply`, `deps smoke`) with zero implicit upgrades.
- Fail-closed privacy boundary checks (`agent-sync audit`) and isolated cross-platform CI across Ubuntu and macOS (Python 3.10–3.14).

## Near-term priorities

- **Codex & multi-agent adapter resilience:** Keep pace with upstream config schema and plugin marketplace changes in Codex, Claude Code, Cursor, Gemini CLI, and OpenCode, with regression fixtures for every edge case (such as case-variant MCP names and endpoint moves).
- **Safer promotion & drift diagnostics:** Expand deterministic `agent-sync fix --dry-run` repairs and clearer machine-readable JSON output for `status`, `verify`, and `doctor --runtime` so CI and maintainer scripts can consume them directly.
- **Maintainer automation & release hygiene:** Add automated PR/issue triage checklists, stricter pre-release checks, and reproducible release verification across Linux and macOS.

## Medium-term exploration

- **Ecosystem companion contract:** Keep `agent-sync` cleanly composable with other local-first developer tools in the [Local-First Agent Toolkit](https://agenttools.cc/) (such as supervision hooks in `agent-watchdog`, fast local indexing in `skill-router`, and future standalone workspace utilities) through standard files and read-only interfaces rather than tight coupling.
- **Declarative adapter plugins:** Explore a lightweight, schema-validated adapter descriptor format so community contributors can add new coding agents without duplicating merge and verification boilerplate.
- **Optional packaged distribution:** Evaluate Homebrew formula and standalone release checksums alongside the existing Git-clone workflow.

## Feedback & contributions

Have a new coding agent target, config edge case, or capability-ownership scenario? Open an issue or check [CONTRIBUTING.md](CONTRIBUTING.md).
