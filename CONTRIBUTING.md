# Contributing to `agent-sync`

Thanks for helping improve `agent-sync`. This project is a zero-dependency, local-first CLI (Bash + Python 3.10+ standard library) that keeps Skills, shared MCP definitions, and managed rules synchronized across AI coding agents while keeping private state in a separate Hub.

## Boundaries first

- **Public tool, private Hub:** Never include personal Skills, live Hub files, credentials, API tokens, machine-specific absolute paths, or product auth state in code, fixtures, screenshots, or commit messages.
- **Zero third-party runtime dependencies:** Keep all runtime scripts within Bash, Git, and the Python 3.10+ standard library.
- **Fail closed and preserve user state:** New target adapters or sync behaviors must preview cleanly (`--dry-run` where supported), leave unrelated user config and product-owned plugins untouched, and stop before writing on invalid policy or ambiguous ownership.

## Development setup

```bash
git clone https://github.com/LittlePeter52012/agent-sync.git
cd agent-sync
```

Run the isolated unit test suite without touching your live `$HOME` or Hub:

```bash
TMPH="$(mktemp -d)"
mkdir -p "$TMPH/hub"
HOME="$TMPH" AGENT_HUB_ROOT="$TMPH/hub" python3 -m unittest discover -s tests
rm -rf "$TMPH"
```

Run syntax checks and the privacy boundary audit:

```bash
for file in bin/agent-sync scripts/*.sh; do
  bash -n "$file"
done
python3 -m py_compile scripts/*.py
bash scripts/privacy-audit.sh
```

## Pull request checklist

- Keep changes focused on one bug fix, target adapter improvement, or documentation update.
- Add or update regression tests under `tests/` for behavioral changes.
- Update `CHANGELOG.md` under `## Unreleased` when user-visible behavior changes.
- Keep `README.md` and `README.zh-CN.md` aligned when changing CLI commands or flags (enforced by `tests/test_readme.py`).
- Verify unit tests, syntax checks, and `scripts/privacy-audit.sh` pass cleanly before opening a PR.

## Reporting issues & security

- Bug reports and feature requests: use the GitHub issue templates under `.github/ISSUE_TEMPLATE/`.
- Security vulnerabilities: see [SECURITY.md](SECURITY.md) for private reporting instructions.
