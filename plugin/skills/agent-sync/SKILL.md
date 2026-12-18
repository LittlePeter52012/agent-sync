---
name: agent-sync
description: Sync and audit Skills, MCP servers, and rules across AI coding agents (Claude Code, Codex, Cursor, Gemini, Antigravity, OpenCode, Copilot, Hermes) from one private Hub via the agent-sync CLI. Use when checking cross-tool drift, tracing capability ownership, or syncing agent configs safely.
---

# agent-sync

`agent-sync` is a local-first CLI that distributes one private Hub (Skills, shared MCP definitions, rules, and capability ownership) into each AI coding tool's native config. This Skill drives the CLI safely — read-only checks run freely, and any write requires explicit confirmation.

## Before anything

1. Check the CLI exists: `command -v agent-sync`. If it is missing, point the
   user to https://github.com/LittlePeter52012/agent-sync#60-second-quick-start and stop.
2. The Hub defaults to `~/.config/agent-hub` (override with `AGENT_HUB_ROOT`).

## Read-only commands (run freely)

| Question | Command |
|---|---|
| Is everything in place? | `agent-sync verify` |
| Which tool is missing what? | `agent-sync status` |
| Why is one MCP server owned by X? | `agent-sync trace mcp <name>` |
| Full local health report | `agent-sync doctor --runtime` |
| What existing config could be promoted? | `agent-sync sources` |
| Are MCP pins outdated? | `agent-sync deps check` |
| Is anything private about to leak? | `agent-sync audit` |

Summarise the result for the user: what is in sync, what drifted, and the one
command that would fix it.

## Commands that change files (ask first)

`agent-sync all`, `sync`, `skills`, `mcp`, `rules`, `fix`, `deps pin --apply`,
`push`, `deploy HOST --apply` write other tools' configuration, push the Hub,
or touch another machine. Before running one:

- Say exactly which command and what it will change.
- Prefer a preview when the command has one (`skills --dry-run`,
  `fix --dry-run`, `deps pin ... --dry-run`, `deploy HOST` without `--apply`).
- Run it only after the user agrees in their own words.

Never pass credentials on the command line or print them. If output contains
something that looks like a secret, do not repeat it.
