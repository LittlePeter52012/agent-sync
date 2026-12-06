import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Optional

try:
    import tomllib
except ModuleNotFoundError:
    tomllib = None


REPO = Path(__file__).resolve().parents[1]
PROMOTE = REPO / "scripts" / "promote-mcp.py"
PRUNE = REPO / "scripts" / "prune-retired-mcp.py"
MERGE = REPO / "scripts" / "merge-mcp.py"
MERGE_CODEX = REPO / "scripts" / "merge-mcp-codex.py"
SYNC_CLAUDE = REPO / "scripts" / "sync-mcp-claude.py"
SYNC_MCP = REPO / "scripts" / "sync-mcp.sh"
ENTRYPOINT = REPO / "bin" / "agent-sync"
VERIFY = REPO / "scripts" / "verify-all.sh"


class PromoteMcpTests(unittest.TestCase):
    def setUp(self):
        self.tempdir = tempfile.TemporaryDirectory()
        root = Path(self.tempdir.name)
        self.home = root / "home"
        self.hub = root / "hub"
        (self.hub / "mcp").mkdir(parents=True)
        (self.hub / "manifest.yaml").write_text("version: 1\nskills: []\n", encoding="utf-8")
        self.canonical = self.hub / "mcp" / "shared-servers.json"
        self.canonical.write_text(
            json.dumps(
                {
                    "mcpServers": {
                        "shared": {
                            "command": "old-command",
                            "args": ["--old"],
                            "env": {"TOKEN": "${TOKEN}"},
                        },
                        "retire-me": {"command": "retired-command"},
                    }
                },
                indent=2,
            )
            + "\n",
            encoding="utf-8",
        )

    def tearDown(self):
        self.tempdir.cleanup()

    def write_vscode_profile(self, profile_id: str, servers: dict) -> Path:
        profile = (
            self.home
            / "Library"
            / "Application Support"
            / "Code"
            / "User"
            / "profiles"
            / profile_id
        )
        profile.mkdir(parents=True)
        path = profile / "mcp.json"
        path.write_text(json.dumps({"servers": servers}, indent=2) + "\n", encoding="utf-8")
        return path

    def write_cursor_plugin(self, servers: dict) -> Path:
        plugin = self.home / ".cursor" / "plugins" / "local" / "memory"
        plugin.mkdir(parents=True)
        path = plugin / "mcp.json"
        path.write_text(
            json.dumps({"mcpServers": servers}, indent=2) + "\n",
            encoding="utf-8",
        )
        return path

    def write_cursor_capability_policy(
        self,
        mcp: list[str],
        *,
        selection: str = "auto",
    ) -> None:
        policies = self.hub / "policies"
        policies.mkdir(exist_ok=True)
        (policies / "tool-scopes.json").write_text(
            json.dumps(
                {
                    "capability_ownership": {
                        "capabilities": {
                            "memory": {
                                "hub": {"skills": [], "mcp": mcp},
                                "targets": {
                                    "cursor": {
                                        "official_plugins": ["memory"],
                                        "selection": selection,
                                    }
                                },
                            }
                        }
                    }
                }
            ),
            encoding="utf-8",
        )

    def run_promote(self, *args: str) -> subprocess.CompletedProcess[str]:
        env = os.environ | {"HOME": str(self.home), "AGENT_HUB_ROOT": str(self.hub)}
        return subprocess.run(
            ["python3", str(PROMOTE), "--source", "vscode", "--hub", str(self.hub), *args],
            cwd=REPO,
            env=env,
            text=True,
            capture_output=True,
        )

    def run_promote_source(
        self, source: str, *args: str
    ) -> subprocess.CompletedProcess[str]:
        env = os.environ | {"HOME": str(self.home), "AGENT_HUB_ROOT": str(self.hub)}
        return subprocess.run(
            [
                "python3",
                str(PROMOTE),
                "--source",
                source,
                "--hub",
                str(self.hub),
                *args,
            ],
            cwd=REPO,
            env=env,
            text=True,
            capture_output=True,
        )

    def run_agent_sync(
        self,
        *args: str,
        hub: Optional[Path] = None,
        extra_env: Optional[dict[str, str]] = None,
    ) -> subprocess.CompletedProcess[str]:
        selected_hub = hub or self.hub
        fake_claude = Path(self.tempdir.name) / "cli-claude"
        fake_claude.write_text(
            "#!/usr/bin/env python3\n"
            "import json, os, sys\n"
            "from pathlib import Path\n"
            "path = Path(os.environ['HOME']) / '.claude.json'\n"
            "data = json.loads(path.read_text()) if path.exists() else {'mcpServers': {}}\n"
            "servers = data.setdefault('mcpServers', {})\n"
            "args = sys.argv[1:]\n"
            "if args[:2] == ['mcp', 'list']:\n"
            "    [print(name + ': configured') for name in servers]\n"
            "elif args[:2] == ['mcp', 'remove']:\n"
            "    servers.pop(args[-1], None)\n"
            "elif args[:2] == ['mcp', 'add']:\n"
            "    if '--transport' in args:\n"
            "        index = args.index('--transport')\n"
            "        name = args[index + 2]\n"
            "        servers[name] = {'type': 'http', 'url': args[index + 3]}\n"
            "    else:\n"
            "        name = args[args.index('--scope') + 2]\n"
            "        separator = args.index('--')\n"
            "        servers[name] = {\n"
            "            'command': args[separator + 1],\n"
            "            'args': args[separator + 2:],\n"
            "        }\n"
            "        env = {}\n"
            "        for position, value in enumerate(args):\n"
            "            if value == '--env':\n"
            "                key, item = args[position + 1].split('=', 1)\n"
            "                env[key] = item\n"
            "        if env:\n"
            "            servers[name]['env'] = env\n"
            "path.write_text(json.dumps(data))\n",
            encoding="utf-8",
        )
        fake_claude.chmod(0o755)
        claude_config = self.home / ".claude.json"
        if not claude_config.exists():
            claude_config.parent.mkdir(parents=True, exist_ok=True)
            claude_config.write_text('{"mcpServers": {}}\n', encoding="utf-8")
        env = os.environ | {
            "HOME": str(self.home),
            "AGENT_HUB_ROOT": str(selected_hub),
            "CLAUDE_BIN": str(fake_claude),
            "TOKEN": "local-test-token",
        }
        if extra_env:
            env.update(extra_env)
        return subprocess.run(
            [str(ENTRYPOINT), *args],
            cwd=REPO,
            env=env,
            text=True,
            capture_output=True,
        )

    def test_vscode_dry_run_reports_changes_without_writing(self):
        self.write_vscode_profile(
            "paper",
            {
                "shared": {
                    "command": "new-command",
                    "args": ["--new"],
                    "env": {"TOKEN": "SECRET_MUST_NOT_LEAK"},
                },
                "new-server": {"command": "new-server-command"},
            },
        )
        before = self.canonical.read_bytes()

        result = self.run_promote("--dry-run")

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.canonical.read_bytes(), before)
        self.assertIn("new-server", result.stdout)
        self.assertIn("retire-me", result.stdout)
        self.assertNotIn("SECRET_MUST_NOT_LEAK", result.stdout + result.stderr)
        self.assertFalse((self.hub / "mcp" / "retired-servers.json").exists())
        self.assertFalse((self.hub / ".sync-backups").exists())

    def test_vscode_profile_ambiguity_requires_explicit_id(self):
        self.write_vscode_profile("paper", {"shared": {"command": "paper-command"}})
        self.write_vscode_profile("coding", {"shared": {"command": "coding-command"}})
        before = self.canonical.read_bytes()

        result = self.run_promote("--yes")

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("vscode:paper", result.stderr)
        self.assertIn("vscode:coding", result.stderr)
        self.assertEqual(self.canonical.read_bytes(), before)

    def test_empty_source_cannot_replace_hub(self):
        self.write_vscode_profile("paper", {})
        before = self.canonical.read_bytes()

        result = self.run_promote("--yes")

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("empty", result.stderr.lower())
        self.assertEqual(self.canonical.read_bytes(), before)

    def test_promotion_sanitizes_secrets_preserves_placeholders_and_tracks_retired(self):
        self.write_vscode_profile(
            "paper",
            {
                "shared": {
                    "command": "new-command",
                    "args": ["--new"],
                    "env": {"TOKEN": "SECRET_MUST_NOT_LEAK"},
                },
                "new-server": {
                    "type": "http",
                    "url": "https://example.invalid/mcp",
                    "headers": {"Authorization": "SECRET_MUST_NOT_LEAK"},
                },
            },
        )

        result = self.run_promote("--yes")

        self.assertEqual(result.returncode, 0, result.stderr)
        canonical_text = self.canonical.read_text(encoding="utf-8")
        canonical = json.loads(canonical_text)["mcpServers"]
        self.assertEqual(canonical["shared"]["command"], "new-command")
        self.assertEqual(canonical["shared"]["env"]["TOKEN"], "${TOKEN}")
        self.assertEqual(
            canonical["new-server"]["headers"]["Authorization"],
            "${AGENT_SYNC_NEW_SERVER_AUTHORIZATION}",
        )
        self.assertNotIn("SECRET_MUST_NOT_LEAK", canonical_text + result.stdout + result.stderr)
        retired = json.loads((self.hub / "mcp" / "retired-servers.json").read_text())
        self.assertEqual(retired, {"retiredServers": ["retire-me"]})
        backups = list((self.hub / ".sync-backups").glob("*/mcp/shared-servers.json"))
        self.assertEqual(len(backups), 1)

    def test_promotion_updates_case_without_retiring_the_active_server(self):
        self.write_vscode_profile(
            "paper",
            {"Shared": {"command": "old-command", "args": ["--old"],
                        "env": {"TOKEN": "${SOURCE_TOKEN}"}}},
        )
        retired = self.hub / "mcp" / "retired-servers.json"
        retired.write_text(json.dumps({"retiredServers": ["SHARED", "old-shared"]}))

        result = self.run_promote("--yes")

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("修改: Shared", result.stdout)
        self.assertIn("删除: retire-me\n", result.stdout)
        servers = json.loads(self.canonical.read_text())["mcpServers"]
        self.assertEqual(servers["Shared"]["env"], {"TOKEN": "${TOKEN}"})
        self.assertEqual(json.loads(retired.read_text())["retiredServers"],
                         ["old-shared", "retire-me"])

    def test_prune_removes_only_retired_names_from_json_and_codex(self):
        retired = self.hub / "mcp" / "retired-servers.json"
        retired.write_text(json.dumps({"retiredServers": ["old-shared"]}), encoding="utf-8")
        cursor = self.home / ".cursor" / "mcp.json"
        cursor.parent.mkdir(parents=True)
        cursor.write_text(
            json.dumps(
                {
                    "mcpServers": {
                        "old-shared": {"command": "old"},
                        "tool-only": {"command": "keep"},
                    }
                }
            ),
            encoding="utf-8",
        )
        codex = self.home / ".codex" / "config.toml"
        codex.parent.mkdir(parents=True)
        codex.write_text(
            '[mcp_servers.old-shared] # retired\ncommand = "old"\n\n'
            '[mcp_servers.old-shared.env] # retired settings\nTOKEN = "secret"\n\n'
            '[features] # keep this table\nweb_search = true\n\n'
            '[mcp_servers.tool-only]\ncommand = "keep"\n',
            encoding="utf-8",
        )

        for target in (cursor, codex):
            result = subprocess.run(
                ["python3", str(PRUNE), str(retired), str(target)],
                text=True,
                capture_output=True,
            )
            self.assertEqual(result.returncode, 0, result.stderr)

        cursor_servers = json.loads(cursor.read_text())["mcpServers"]
        self.assertNotIn("old-shared", cursor_servers)
        self.assertIn("tool-only", cursor_servers)
        codex_text = codex.read_text()
        self.assertNotIn("mcp_servers.old-shared", codex_text)
        self.assertIn("mcp_servers.tool-only", codex_text)
        self.assertIn("[features]", codex_text)
        self.assertIn("web_search = true", codex_text)
        self.assertNotIn("secret", codex_text)

    def test_json_merge_updates_shared_structure_but_preserves_local_secret(self):
        canonical = self.hub / "mcp" / "merge-source.json"
        canonical.write_text(
            json.dumps(
                {
                    "mcpServers": {
                        "shared": {
                            "command": "new-command",
                            "args": ["--new"],
                            "env": {"TOKEN": "${TOKEN}"},
                        }
                    }
                }
            ),
            encoding="utf-8",
        )
        target = self.home / ".cursor" / "mcp.json"
        target.parent.mkdir(parents=True)
        target.write_text(
            json.dumps(
                {
                    "mcpServers": {
                        "shared": {
                            "command": "old-command",
                            "args": ["--old"],
                            "env": {"TOKEN": "local-secret"},
                        },
                        "tool-only": {"command": "keep"},
                    }
                }
            ),
            encoding="utf-8",
        )

        result = subprocess.run(
            ["python3", str(MERGE), str(canonical), str(target)],
            env=os.environ | {"HOME": str(self.home)},
            text=True,
            capture_output=True,
        )

        self.assertEqual(result.returncode, 0, result.stderr)
        servers = json.loads(target.read_text())["mcpServers"]
        self.assertEqual(servers["shared"]["command"], "new-command")
        self.assertEqual(servers["shared"]["args"], ["--new"])
        self.assertEqual(servers["shared"]["env"]["TOKEN"], "local-secret")
        self.assertEqual(servers["tool-only"]["command"], "keep")

    def test_json_merge_replaces_stale_absolute_command_when_command_changes(self):
        canonical = self.hub / "mcp" / "merge-source.json"
        canonical.write_text(
            json.dumps(
                {
                    "mcpServers": {
                        "shared": {
                            "command": "new-command",
                            "args": [],
                            "env": {"TOKEN": "${TOKEN}"},
                        }
                    }
                }
            ),
            encoding="utf-8",
        )
        target = self.home / ".config" / "opencode" / "opencode.json"
        target.parent.mkdir(parents=True)
        target.write_text(
            json.dumps(
                {
                    "plugin": [],
                    "model": "test",
                    "mcp": {
                        "shared": {
                            "type": "local",
                            "command": ["/usr/local/bin/old-command", "--old"],
                            "environment": {"TOKEN": "local-secret"},
                        }
                    },
                }
            ),
            encoding="utf-8",
        )

        result = subprocess.run(
            ["python3", str(MERGE), str(canonical), str(target)],
            env=os.environ | {"HOME": str(self.home)},
            text=True,
            capture_output=True,
        )

        self.assertEqual(result.returncode, 0, result.stderr)
        shared = json.loads(target.read_text())["mcp"]["shared"]
        self.assertEqual(shared["command"], ["new-command"])
        self.assertEqual(shared["environment"]["TOKEN"], "local-secret")

    def test_json_merge_preserves_absolute_path_when_command_identity_matches(self):
        canonical = self.hub / "mcp" / "merge-source.json"
        canonical.write_text(
            json.dumps(
                {
                    "mcpServers": {
                        "shared": {
                            "command": "same-command",
                            "args": ["--new"],
                        }
                    }
                }
            ),
            encoding="utf-8",
        )
        target = self.home / ".cursor" / "mcp.json"
        target.parent.mkdir(parents=True)
        target.write_text(
            json.dumps(
                {
                    "mcpServers": {
                        "shared": {
                            "command": "/usr/local/bin/same-command",
                            "args": ["--old"],
                        }
                    }
                }
            ),
            encoding="utf-8",
        )

        result = subprocess.run(
            ["python3", str(MERGE), str(canonical), str(target)],
            env=os.environ | {"HOME": str(self.home)},
            text=True,
            capture_output=True,
        )

        self.assertEqual(result.returncode, 0, result.stderr)
        shared = json.loads(target.read_text())["mcpServers"]["shared"]
        self.assertEqual(shared["command"], "/usr/local/bin/same-command")
        self.assertEqual(shared["args"], ["--new"])

    def test_codex_merge_replaces_shared_block_and_preserves_env_and_tool_only(self):
        canonical = self.hub / "mcp" / "merge-codex.json"
        canonical.write_text(
            json.dumps(
                {
                    "mcpServers": {
                        "shared": {
                            "command": "new-command",
                            "args": ["--new"],
                            "env": {"TOKEN": "${TOKEN}"},
                        }
                    }
                }
            ),
            encoding="utf-8",
        )
        target = self.home / ".codex" / "config.toml"
        target.parent.mkdir(parents=True)
        target.write_text(
            '[mcp_servers.shared]\ncommand = "old-command"\nargs = ["--old"]\n\n'
            '[mcp_servers.shared.env]\nTOKEN = "local-secret"\n\n'
            '[features]\nweb_search = true\n\n'
            '[mcp_servers.tool-only]\ncommand = "keep"\n',
            encoding="utf-8",
        )

        result = subprocess.run(
            ["python3", str(MERGE_CODEX), str(canonical), str(target)],
            env=os.environ | {"HOME": str(self.home)},
            text=True,
            capture_output=True,
        )

        self.assertEqual(result.returncode, 0, result.stderr)
        text = target.read_text()
        self.assertIn('command = "new-command"', text)
        self.assertIn('args = ["--new"]', text)
        self.assertIn('TOKEN = "local-secret"', text)
        self.assertIn("[mcp_servers.tool-only]", text)
        self.assertIn("[features]", text)
        self.assertIn("web_search = true", text)
        self.assertNotIn("old-command", text)

    def test_codex_merge_recognizes_commented_table_boundaries(self):
        target = self.hub / "config.toml"
        target.write_text(
            '[mcp_servers.shared] # managed server\ncommand = "old"\n'
            'startup_timeout_sec = 120\n\n'
            '[[unmanaged]] # keep this array table\nlabel = "keep"\n\n'
            '[mcp_servers.shared.env] # local values\nTOKEN = "fixture-token"\n\n'
            '[features] # keep this table\nhooks = true\n',
            encoding="utf-8",
        )

        result = subprocess.run(
            [sys.executable, str(MERGE_CODEX), str(self.canonical), str(target)],
            text=True,
            capture_output=True,
        )

        self.assertEqual(result.returncode, 0, result.stderr)
        output = target.read_text()
        self.assertEqual(output.count("[mcp_servers.shared]"), 1)
        self.assertEqual(output.count("[mcp_servers.shared.env]"), 1)
        self.assertIn('[[unmanaged]] # keep this array table\nlabel = "keep"', output)
        self.assertIn('[features] # keep this table\nhooks = true', output)
        self.assertIn('TOKEN = "fixture-token"', output)
        if tomllib:
            parsed = tomllib.loads(output)
            self.assertEqual(parsed["unmanaged"], [{"label": "keep"}])
            self.assertEqual(parsed["mcp_servers"]["shared"]["startup_timeout_sec"], 120)

    @unittest.skipUnless(tomllib, "TOML validation requires Python 3.11+")
    def test_codex_merge_does_not_replace_target_with_invalid_toml(self):
        target = self.hub / "config.toml"
        original = b'[features]\nhooks =\n'
        target.write_bytes(original)

        result = subprocess.run(
            [sys.executable, str(MERGE_CODEX), str(self.canonical), str(target)],
            text=True,
            capture_output=True,
        )

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("invalid TOML", result.stderr)
        self.assertEqual(target.read_bytes(), original)

    def test_codex_merge_replaces_stale_absolute_command_when_command_changes(self):
        canonical = self.hub / "mcp" / "merge-codex.json"
        canonical.write_text(
            json.dumps(
                {
                    "mcpServers": {
                        "shared": {
                            "command": "new-command",
                            "args": [],
                        }
                    }
                }
            ),
            encoding="utf-8",
        )
        target = self.home / ".codex" / "config.toml"
        target.parent.mkdir(parents=True)
        target.write_text(
            '[mcp_servers.shared]\n'
            'command = "/usr/local/bin/old-command"\n'
            'args = ["--old"]\n',
            encoding="utf-8",
        )

        result = subprocess.run(
            ["python3", str(MERGE_CODEX), str(canonical), str(target)],
            env=os.environ | {"HOME": str(self.home)},
            text=True,
            capture_output=True,
        )

        self.assertEqual(result.returncode, 0, result.stderr)
        text = target.read_text()
        self.assertIn('command = "new-command"', text)
        self.assertIn("args = []", text)
        self.assertNotIn("old-command", text)

    def test_claude_sync_replaces_existing_shared_server(self):
        canonical = self.hub / "mcp" / "merge-claude.json"
        canonical.write_text(
            json.dumps({"mcpServers": {"shared": {"command": "new-command"}}}),
            encoding="utf-8",
        )
        log = Path(self.tempdir.name) / "claude.log"
        fake_claude = Path(self.tempdir.name) / "claude"
        fake_claude.write_text(
            "#!/bin/sh\n"
            'if [ "$1 $2" = "mcp list" ]; then echo "shared: existing"; exit 0; fi\n'
            f'printf "%s\\n" "$*" >> "{log}"\n',
            encoding="utf-8",
        )
        fake_claude.chmod(0o755)
        # The user-scope entry is the snapshot restored if the new add fails.
        self.home.mkdir(parents=True, exist_ok=True)
        (self.home / ".claude.json").write_text(
            json.dumps({"mcpServers": {"shared": {"command": "old-command"}}}),
            encoding="utf-8",
        )

        result = subprocess.run(
            ["python3", str(SYNC_CLAUDE), str(canonical)],
            env=os.environ | {"HOME": str(self.home), "CLAUDE_BIN": str(fake_claude)},
            text=True,
            capture_output=True,
        )

        self.assertEqual(result.returncode, 0, result.stderr)
        calls = log.read_text()
        self.assertIn("mcp remove --scope user shared", calls)
        self.assertIn("mcp add --scope user shared -- new-command", calls)

    def test_claude_sync_replaces_case_variant_using_configured_name(self):
        canonical = self.hub / "mcp" / "merge-claude.json"
        canonical.write_text(
            json.dumps({"mcpServers": {"mineru": {"command": "new-command"}}}),
            encoding="utf-8",
        )
        log = Path(self.tempdir.name) / "claude.log"
        fake_claude = Path(self.tempdir.name) / "claude"
        fake_claude.write_text(
            "#!/bin/sh\n"
            'if [ "$1 $2" = "mcp list" ]; then echo "MinerU: existing"; exit 0; fi\n'
            f'printf "%s\\n" "$*" >> "{log}"\n',
            encoding="utf-8",
        )
        fake_claude.chmod(0o755)
        # The user-scope entry is the snapshot restored if the new add fails.
        self.home.mkdir(parents=True, exist_ok=True)
        (self.home / ".claude.json").write_text(
            json.dumps({"mcpServers": {"MinerU": {"command": "old-command"}}}),
            encoding="utf-8",
        )

        result = subprocess.run(
            ["python3", str(SYNC_CLAUDE), str(canonical)],
            env=os.environ | {"HOME": str(self.home), "CLAUDE_BIN": str(fake_claude)},
            text=True,
            capture_output=True,
        )

        self.assertEqual(result.returncode, 0, result.stderr)
        calls = log.read_text()
        self.assertIn("mcp remove --scope user MinerU", calls)
        self.assertIn("mcp add --scope user mineru -- new-command", calls)

    def test_sync_mcp_prunes_retired_names_before_distribution(self):
        (self.hub / "mcp" / "retired-servers.json").write_text(
            json.dumps({"retiredServers": ["old-shared"]}), encoding="utf-8"
        )
        cursor = self.home / ".cursor" / "mcp.json"
        cursor.parent.mkdir(parents=True)
        cursor.write_text(
            json.dumps(
                {
                    "mcpServers": {
                        "old-shared": {"command": "old"},
                        "tool-only": {"command": "keep"},
                    }
                }
            ),
            encoding="utf-8",
        )
        fake_claude = Path(self.tempdir.name) / "claude"
        fake_claude.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        fake_claude.chmod(0o755)

        result = subprocess.run(
            ["bash", str(SYNC_MCP)],
            env=os.environ
            | {
                "HOME": str(self.home),
                "AGENT_HUB_ROOT": str(self.hub),
                "CLAUDE_BIN": str(fake_claude),
            },
            text=True,
            capture_output=True,
        )

        self.assertEqual(result.returncode, 0, result.stderr)
        servers = json.loads(cursor.read_text())["mcpServers"]
        self.assertNotIn("old-shared", servers)
        self.assertIn("tool-only", servers)
        self.assertIn("shared", servers)

    def test_sync_mcp_preserves_active_servers_with_retired_case_variants(self):
        retired = self.hub / "mcp" / "retired-servers.json"
        retired.write_text(json.dumps({"retiredServers": ["SHARED", "old-shared"]}))
        cursor = self.home / ".cursor" / "mcp.json"
        codex = self.home / ".codex" / "config.toml"
        claude = self.home / ".claude.json"
        local_config = {
            "command": "old-command",
            "args": ["--old"],
            "env": {"TOKEN": "fixture-token"},
            "cwd": "/fixture-local",
        }
        for target in (cursor, claude):
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(json.dumps({"mcpServers": {
                "shared": local_config, "old-shared": {"command": "old"},
            }}))
        codex.parent.mkdir()
        codex.write_text(
            '[mcp_servers.shared]\ncommand = "old-command"\n'
            'startup_timeout_sec = 120\n[mcp_servers.shared.env]\n'
            'TOKEN = "codex-fixture-token"\n\n'
            '[mcp_servers.old-shared]\ncommand = "old"\n',
        )

        for _ in range(2):
            result = self.run_agent_sync("mcp")
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            for target in (cursor, claude):
                with self.subTest(target=target.name):
                    servers = json.loads(target.read_text())["mcpServers"]
                    self.assertEqual(servers["shared"]["cwd"], "/fixture-local")
                    self.assertNotIn("old-shared", servers)
            self.assertIn("startup_timeout_sec = 120", codex.read_text())
            self.assertIn('TOKEN = "codex-fixture-token"', codex.read_text())
            self.assertNotIn("[mcp_servers.old-shared]", codex.read_text())

    def test_post_sync_doctor_reports_explicit_hub_plugin_conflict(self):
        self.canonical.write_text(
            json.dumps(
                {"mcpServers": {"shared": {"command": "/bin/sh"}}},
                indent=2,
            )
            + "\n",
            encoding="utf-8",
        )
        self.write_cursor_plugin(
            {
                "shared": {
                    "type": "http",
                    "url": (
                        "https://plugin.example/mcp?token="
                        "SECRET_MUST_NOT_LEAK"
                    ),
                }
            }
        )
        self.write_cursor_capability_policy(["shared"], selection="hub")
        isolated_path = "/usr/bin:/bin:/usr/sbin:/sbin"

        synced = self.run_agent_sync(
            "mcp",
            extra_env={"PATH": isolated_path},
        )

        self.assertEqual(synced.returncode, 0, synced.stdout + synced.stderr)
        cursor = json.loads(
            (self.home / ".cursor" / "mcp.json").read_text(encoding="utf-8")
        )["mcpServers"]
        self.assertEqual(cursor["shared"]["command"], "/bin/sh")

        doctor = self.run_agent_sync(
            "doctor",
            "--json",
            extra_env={"PATH": isolated_path},
        )
        self.assertEqual(doctor.returncode, 0, doctor.stderr)
        conflicts = [
            finding
            for finding in json.loads(doctor.stdout)["findings"]
            if "ownership-conflict" in finding["message"]
        ]
        self.assertEqual(
            conflicts,
            [
                {
                    "severity": "attention",
                    "message": (
                        "Cursor capability memory is ownership-conflict: Hub "
                        "explicitly selected while an equivalent official "
                        "plugin is active."
                    ),
                    "scope": "managed",
                    "owner": "hub",
                }
            ],
        )
        self.assertNotIn(
            "SECRET_MUST_NOT_LEAK",
            doctor.stdout + doctor.stderr,
        )

    def test_sync_from_runs_promotion_then_full_distribution(self):
        self.write_vscode_profile(
            "paper", {"shared": {"command": "new-command", "args": ["--new"]}}
        )

        result = self.run_agent_sync("sync", "--from", "vscode", "--yes")

        self.assertEqual(result.returncode, 0, result.stderr)
        canonical = json.loads(self.canonical.read_text())["mcpServers"]
        self.assertEqual(canonical["shared"]["command"], "new-command")
        cursor = json.loads((self.home / ".cursor" / "mcp.json").read_text())["mcpServers"]
        self.assertEqual(cursor["shared"]["command"], "new-command")
        self.assertIn("Agent Sync Doctor", result.stdout)

    def test_sync_from_bootstraps_minimal_hub(self):
        self.write_vscode_profile("paper", {"shared": {"command": "working-command"}})
        fresh_hub = Path(self.tempdir.name) / "fresh-hub"

        result = self.run_agent_sync(
            "sync", "--from", "vscode", "--yes", hub=fresh_hub
        )

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue((fresh_hub / "manifest.yaml").exists())
        self.assertIn("skills: []", (fresh_hub / "manifest.yaml").read_text())
        self.assertFalse((fresh_hub / "skills" / "hello-sync").exists())
        servers = json.loads((fresh_hub / "mcp" / "shared-servers.json").read_text())
        self.assertIn("shared", servers["mcpServers"])

    def test_sync_dry_run_does_not_distribute_or_change_hub(self):
        self.write_vscode_profile("paper", {"new-server": {"command": "new-command"}})
        before = self.canonical.read_bytes()

        result = self.run_agent_sync("sync", "--from", "vscode", "--dry-run")

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.canonical.read_bytes(), before)
        self.assertFalse((self.home / ".cursor" / "mcp.json").exists())

    def test_unknown_sync_source_fails_without_writing(self):
        before = self.canonical.read_bytes()

        result = self.run_agent_sync("sync", "--from", "unknown", "--yes")

        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.canonical.read_bytes(), before)

    def test_codex_can_be_used_as_source_with_system_python(self):
        config = self.home / ".codex" / "config.toml"
        config.parent.mkdir(parents=True)
        config.write_text(
            '[mcp_servers.shared]\ncommand = "codex-command"\nargs = ["--codex"]\n\n'
            '[mcp_servers.shared.env]\nTOKEN = "local-secret"\n',
            encoding="utf-8",
        )

        result = self.run_promote_source("codex", "--yes")

        self.assertEqual(result.returncode, 0, result.stderr)
        shared = json.loads(self.canonical.read_text())["mcpServers"]["shared"]
        self.assertEqual(shared["command"], "codex-command")
        self.assertEqual(shared["args"], ["--codex"])
        self.assertEqual(shared["env"]["TOKEN"], "${TOKEN}")

    def test_disabled_json_source_mcp_is_not_promoted(self):
        antigravity = self.home / ".gemini" / "config"
        antigravity.mkdir(parents=True)
        (antigravity / "mcp_config.json").write_text(
            json.dumps(
                {
                    "mcpServers": {
                        "enabled": {"command": "enabled-command"},
                        "disabled": {
                            "command": "disabled-command",
                            "disabled": True,
                        },
                    }
                }
            ),
            encoding="utf-8",
        )

        result = self.run_promote_source("antigravity", "--yes")

        self.assertEqual(result.returncode, 0, result.stderr)
        servers = json.loads(self.canonical.read_text())["mcpServers"]
        self.assertIn("enabled", servers)
        self.assertNotIn("disabled", servers)

    def test_source_advisor_gemini_recommendation_promotes_settings_json(self):
        gemini = self.home / ".gemini"
        gemini.mkdir(parents=True)
        settings = gemini / "settings.json"
        settings.write_text(
            json.dumps(
                {
                    "mcpServers": {
                        "shared": {"command": "/bin/echo"},
                    }
                }
            ),
            encoding="utf-8",
        )
        legacy = gemini / "config" / "mcp_config.json"
        legacy.parent.mkdir()
        legacy.write_text(
            json.dumps(
                {
                    "mcpServers": {
                        "shared": {"command": "/bin/sh"},
                        "legacy-only": {"command": "/bin/sh"},
                    }
                }
            ),
            encoding="utf-8",
        )
        os.utime(legacy, (100, 100))
        os.utime(settings, (200, 200))
        env = os.environ | {
            "HOME": str(self.home),
            "AGENT_HUB_ROOT": str(self.hub),
        }

        advised = subprocess.run(
            [str(ENTRYPOINT), "sources", "--json"],
            cwd=REPO,
            env=env,
            text=True,
            capture_output=True,
            check=True,
        )
        source = json.loads(advised.stdout)["recommended"]
        result = self.run_promote_source(source, "--yes")

        self.assertEqual(source, "gemini")
        self.assertEqual(result.returncode, 0, result.stderr)
        shared = json.loads(self.canonical.read_text())["mcpServers"]["shared"]
        self.assertEqual(shared["command"], "/bin/echo")

    def test_merge_resolves_placeholder_from_gemini_cli_settings(self):
        self.canonical.write_text(
            json.dumps(
                {
                    "mcpServers": {
                        "shared": {
                            "command": "/bin/sh",
                            "env": {"TOKEN": "${TOKEN}"},
                        }
                    }
                }
            ),
            encoding="utf-8",
        )
        settings = self.home / ".gemini" / "settings.json"
        settings.parent.mkdir(parents=True)
        settings.write_text(
            json.dumps(
                {
                    "mcpServers": {
                        "shared": {
                            "command": "/bin/sh",
                            "env": {"TOKEN": "gemini-marker"},
                        }
                    }
                }
            ),
            encoding="utf-8",
        )
        target = self.home / ".cursor" / "mcp.json"
        env = os.environ | {"HOME": str(self.home)}

        result = subprocess.run(
            ["python3", str(MERGE), str(self.canonical), str(target)],
            cwd=REPO,
            env=env,
            text=True,
            capture_output=True,
        )

        self.assertEqual(result.returncode, 0, result.stderr)
        shared = json.loads(target.read_text())["mcpServers"]["shared"]
        self.assertEqual(shared["env"]["TOKEN"], "gemini-marker")

    def test_explicit_secret_policy_can_deny_cross_agent_donors(self):
        policy = self.hub / "policies"
        policy.mkdir()
        (policy / "tool-scopes.json").write_text(
            json.dumps(
                {
                    "secrets": {
                        "targets": {
                            "codex": {"allow_secret_donors": False}
                        }
                    }
                }
            ),
            encoding="utf-8",
        )
        donor = self.home / ".gemini" / "settings.json"
        donor.parent.mkdir(parents=True)
        donor.write_text(
            json.dumps(
                {
                    "mcpServers": {
                        "shared": {
                            "command": "old-command",
                            "env": {"TOKEN": "donor-marker"},
                        }
                    }
                }
            ),
            encoding="utf-8",
        )
        target = self.home / ".cursor" / "mcp.json"
        env = os.environ | {"HOME": str(self.home)}

        result = subprocess.run(
            [
                "python3",
                str(MERGE),
                str(self.canonical),
                str(target),
                "--hub",
                str(self.hub),
                "--target-key",
                "codex",
            ],
            cwd=REPO,
            env=env,
            text=True,
            capture_output=True,
        )

        self.assertEqual(result.returncode, 0, result.stderr)
        shared = json.loads(target.read_text())["mcpServers"]["shared"]
        self.assertNotIn("TOKEN", shared.get("env", {}))

    def test_merge_hardens_secret_bearing_target_permissions(self):
        target = self.home / ".cursor" / "mcp.json"
        target.parent.mkdir(parents=True)
        target.write_text(
            json.dumps(
                {
                    "mcpServers": {
                        "shared": {
                            "command": "old-command",
                            "env": {"TOKEN": "local-secret"},
                        }
                    }
                }
            ),
            encoding="utf-8",
        )
        target.chmod(0o644)

        result = subprocess.run(
            ["python3", str(MERGE), str(self.canonical), str(target)],
            cwd=REPO,
            env=os.environ | {"HOME": str(self.home)},
            text=True,
            capture_output=True,
        )

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(target.stat().st_mode & 0o777, 0o600)

    def test_disabled_codex_source_mcp_is_not_promoted(self):
        codex = self.home / ".codex"
        codex.mkdir(parents=True)
        (codex / "config.toml").write_text(
            '[mcp_servers.enabled]\n'
            'command = "enabled-command"\n'
            "enabled = true\n\n"
            '[mcp_servers.disabled]\n'
            'command = "disabled-command"\n'
            "enabled = false\n",
            encoding="utf-8",
        )

        result = self.run_promote_source("codex", "--yes")

        self.assertEqual(result.returncode, 0, result.stderr)
        servers = json.loads(self.canonical.read_text())["mcpServers"]
        self.assertIn("enabled", servers)
        self.assertNotIn("disabled", servers)

    def test_sync_uses_existing_hub_as_source_of_truth(self):
        result = self.run_agent_sync("sync")

        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        cursor = json.loads((self.home / ".cursor" / "mcp.json").read_text())["mcpServers"]
        self.assertIn("shared", cursor)
        self.assertIn("retire-me", cursor)

    def test_mcp_sync_rejects_invalid_capability_policy_before_writes(self):
        policies = self.hub / "policies"
        policies.mkdir()
        (policies / "tool-scopes.json").write_text(
            json.dumps(
                {
                    "capability_ownership": {
                        "capabilities": {
                            "invalid": {
                                "hub": {"skills": [], "mcp": ["not-in-hub"]},
                                "targets": {"cursor": {"selection": "auto"}},
                            }
                        }
                    }
                }
            ),
            encoding="utf-8",
        )
        gemini = self.home / ".gemini" / "settings.json"

        result = self.run_agent_sync("mcp")

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("unknown Hub MCP", result.stderr)
        self.assertFalse(gemini.exists())

    def test_mcp_sync_rejects_malformed_target_policy_before_writes(self):
        policies = self.hub / "policies"
        policies.mkdir()
        (policies / "tool-scopes.json").write_text(
            json.dumps(
                {
                    "capability_ownership": {
                        "capabilities": {
                            "shared": {
                                "hub": {"skills": [], "mcp": ["shared"]},
                                "targets": {"Cursor": []},
                            }
                        }
                    }
                }
            ),
            encoding="utf-8",
        )
        gemini = self.home / ".gemini" / "settings.json"

        result = self.run_agent_sync("mcp")

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("target policy is invalid", result.stderr)
        self.assertFalse(gemini.exists())

    def test_mcp_sync_rejects_duplicate_policy_keys_before_writes(self):
        policies = self.hub / "policies"
        policies.mkdir()
        (policies / "tool-scopes.json").write_text(
            """{
              "capability_ownership": {
                "capabilities": {
                  "shared": {
                    "hub": {"skills": [], "mcp": ["shared"]},
                    "targets": {"cursor": {}, "cursor": {}}
                  }
                }
              }
            }""",
            encoding="utf-8",
        )
        gemini = self.home / ".gemini" / "settings.json"

        result = self.run_agent_sync("mcp")

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("duplicate JSON keys", result.stderr)
        self.assertFalse(gemini.exists())

    def test_sync_uses_cursor_plugin_for_shared_mcp(self):
        self.write_cursor_plugin(
            {"shared": {"command": "old-command", "args": ["--old"]}}
        )
        self.write_cursor_capability_policy(["shared"])
        cursor_path = self.home / ".cursor" / "mcp.json"
        cursor_path.parent.mkdir(parents=True, exist_ok=True)
        cursor_path.write_text(
            json.dumps(
                {
                    "mcpServers": {
                        "cursor-native": {"command": "native-command"}
                    }
                }
            ),
            encoding="utf-8",
        )

        result = self.run_agent_sync("mcp")

        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        servers = json.loads(cursor_path.read_text())["mcpServers"]
        self.assertNotIn("shared", servers)
        self.assertIn("retire-me", servers)
        self.assertEqual(
            servers["cursor-native"],
            {"command": "native-command"},
        )

    def test_sync_recognizes_cursor_plugin_transport_under_an_alias(self):
        self.canonical.write_text(
            json.dumps(
                {
                    "mcpServers": {
                        "shared": {
                            "type": "http",
                            "url": "https://example.com/mcp/",
                        }
                    }
                }
            ),
            encoding="utf-8",
        )
        self.write_cursor_plugin(
            {
                "plugin-alias": {
                    "type": "http",
                    "url": "https://example.com/mcp?session=private",
                }
            }
        )
        self.write_cursor_capability_policy(["shared"])
        cursor_path = self.home / ".cursor" / "mcp.json"
        cursor_path.parent.mkdir(parents=True, exist_ok=True)
        cursor_path.write_text(
            json.dumps(
                {
                    "mcpServers": {
                        "shared": {
                            "type": "http",
                            "url": "https://example.com/mcp/",
                        },
                        "cursor-native": {"command": "native-command"},
                    }
                }
            ),
            encoding="utf-8",
        )

        result = self.run_agent_sync("mcp")

        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        servers = json.loads(cursor_path.read_text())["mcpServers"]
        self.assertNotIn("shared", servers)
        self.assertIn("cursor-native", servers)

    def test_sync_restores_shared_mcp_when_cursor_plugin_is_absent(self):
        result = self.run_agent_sync("mcp")

        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        servers = json.loads(
            (self.home / ".cursor" / "mcp.json").read_text()
        )["mcpServers"]
        self.assertIn("shared", servers)
        self.assertIn("retire-me", servers)

    def test_sync_removes_semantically_mapped_hub_mcp_for_cursor_plugin(self):
        self.canonical.write_text(
            json.dumps(
                {
                    "mcpServers": {
                        "cloudflare-local": {
                            "type": "http",
                            "url": "https://mcp.cloudflare.com/mcp",
                        }
                    }
                }
            ),
            encoding="utf-8",
        )
        (self.hub / "policies").mkdir()
        (self.hub / "policies" / "tool-scopes.json").write_text(
            json.dumps(
                {
                    "capability_ownership": {
                        "capabilities": {
                            "cloudflare": {
                                "hub": {
                                    "skills": [],
                                    "mcp": ["cloudflare-local"],
                                },
                                "targets": {
                                    "cursor": {
                                        "official_plugins": ["memory"],
                                        "selection": "auto",
                                    }
                                },
                            }
                        }
                    }
                }
            ),
            encoding="utf-8",
        )
        self.write_cursor_plugin(
            {
                "cloudflare-docs": {
                    "type": "http",
                    "url": "https://docs.mcp.cloudflare.com/mcp",
                }
            }
        )
        cursor_path = self.home / ".cursor" / "mcp.json"
        cursor_path.write_text(
            json.dumps(
                {
                    "mcpServers": {
                        "cloudflare-local": {
                            "type": "http",
                            "url": "https://mcp.cloudflare.com/mcp",
                        },
                        "cursor-native": {"command": "native-command"},
                    }
                }
            ),
            encoding="utf-8",
        )

        result = self.run_agent_sync("mcp")

        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        servers = json.loads(cursor_path.read_text())["mcpServers"]
        self.assertNotIn("cloudflare-local", servers)
        self.assertIn("cursor-native", servers)

    def test_sync_restores_semantically_mapped_hub_mcp_after_plugin_disappears(self):
        self.canonical.write_text(
            json.dumps(
                {
                    "mcpServers": {
                        "cloudflare-local": {
                            "type": "http",
                            "url": "https://mcp.cloudflare.com/mcp",
                        }
                    }
                }
            ),
            encoding="utf-8",
        )
        (self.hub / "policies").mkdir()
        (self.hub / "policies" / "tool-scopes.json").write_text(
            json.dumps(
                {
                    "capability_ownership": {
                        "capabilities": {
                            "cloudflare": {
                                "hub": {
                                    "skills": [],
                                    "mcp": ["cloudflare-local"],
                                },
                                "targets": {
                                    "cursor": {
                                        "official_plugins": ["memory"],
                                        "selection": "auto",
                                    }
                                },
                            }
                        }
                    }
                }
            ),
            encoding="utf-8",
        )
        plugin_manifest = self.write_cursor_plugin(
            {
                "cloudflare-docs": {
                    "type": "http",
                    "url": "https://docs.mcp.cloudflare.com/mcp",
                }
            }
        )

        first = self.run_agent_sync("mcp")
        self.assertEqual(first.returncode, 0, first.stdout + first.stderr)
        cursor_path = self.home / ".cursor" / "mcp.json"
        first_servers = json.loads(cursor_path.read_text())["mcpServers"]
        self.assertNotIn("cloudflare-local", first_servers)

        plugin_manifest.parent.rename(self.home / "disabled-memory-plugin")
        second = self.run_agent_sync("mcp")

        self.assertEqual(second.returncode, 0, second.stdout + second.stderr)
        second_servers = json.loads(cursor_path.read_text())["mcpServers"]
        self.assertIn("cloudflare-local", second_servers)

    def test_second_mcp_sync_keeps_semantically_matching_claude_config(self):
        first = self.run_agent_sync("mcp")
        self.assertEqual(first.returncode, 0, first.stdout + first.stderr)
        claude = self.home / ".claude.json"
        before = claude.read_bytes()

        second = self.run_agent_sync("mcp")

        self.assertEqual(second.returncode, 0, second.stdout + second.stderr)
        self.assertEqual(claude.read_bytes(), before)
        self.assertIn("unchanged=2", second.stdout)

    def test_verify_counts_cursor_plugin_shared_mcp(self):
        result = self.run_agent_sync("mcp")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        cursor_path = self.home / ".cursor" / "mcp.json"
        cursor = json.loads(cursor_path.read_text())
        cursor["mcpServers"].pop("shared")
        cursor["mcpServers"].pop("retire-me")
        cursor_path.write_text(json.dumps(cursor), encoding="utf-8")
        self.write_cursor_plugin(
            {
                "shared": {"command": "old-command", "args": ["--old"]},
                "retire-me": {"command": "retired-command"},
            }
        )
        self.write_cursor_capability_policy(["shared", "retire-me"])

        verify = subprocess.run(
            ["bash", str(VERIFY)],
            env=os.environ
            | {
                "HOME": str(self.home),
                "AGENT_HUB_ROOT": str(self.hub),
            },
            text=True,
            capture_output=True,
        )

        self.assertEqual(verify.returncode, 0, verify.stdout + verify.stderr)
        self.assertIn("Cursor shared MCP 2/2", verify.stdout)

    def test_verify_fails_when_target_file_exists_but_shared_name_is_missing(self):
        json_targets = [
            (self.home / ".gemini" / "config" / "mcp_config.json", "mcpServers", True),
            (self.home / ".cursor" / "mcp.json", "mcpServers", False),
            (self.home / ".claude.json", "mcpServers", True),
            (
                self.home
                / "Library"
                / "Application Support"
                / "Code"
                / "User"
                / "mcp.json",
                "servers",
                True,
            ),
            (self.home / ".config" / "opencode" / "opencode.json", "mcp", True),
        ]
        for path, key, complete in json_targets:
            path.parent.mkdir(parents=True, exist_ok=True)
            servers = {
                "shared": {"command": "shared-mcp"},
                "retire-me": {"command": "retired-command"},
            } if complete else {}
            path.write_text(json.dumps({key: servers}), encoding="utf-8")
        codex = self.home / ".codex" / "config.toml"
        codex.parent.mkdir(parents=True)
        codex.write_text(
            '[mcp_servers.shared]\ncommand = "shared-mcp"\n\n'
            '[mcp_servers.retire-me]\ncommand = "retired-command"\n',
            encoding="utf-8",
        )

        result = subprocess.run(
            ["bash", str(VERIFY)],
            env=os.environ | {"HOME": str(self.home), "AGENT_HUB_ROOT": str(self.hub)},
            text=True,
            capture_output=True,
        )

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Cursor shared MCP 0/2", result.stdout)

    def test_verify_rejects_disabled_and_wrong_transport_shared_mcp(self):
        result = self.run_agent_sync("mcp")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        cursor_path = self.home / ".cursor" / "mcp.json"
        cursor = json.loads(cursor_path.read_text())
        cursor["mcpServers"]["shared"]["disabled"] = True
        cursor["mcpServers"]["retire-me"]["command"] = "wrong-command"
        cursor_path.write_text(json.dumps(cursor), encoding="utf-8")

        verify = subprocess.run(
            ["bash", str(VERIFY)],
            env=os.environ
            | {
                "HOME": str(self.home),
                "AGENT_HUB_ROOT": str(self.hub),
            },
            text=True,
            capture_output=True,
        )

        self.assertNotEqual(verify.returncode, 0)
        self.assertIn("shared: disabled", verify.stdout)
        self.assertIn("retire-me: drifted", verify.stdout)


if __name__ == "__main__":
    unittest.main()
