import importlib.util
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

try:
    import tomllib  # noqa: F401
    HAS_TOMLLIB = True
except ModuleNotFoundError:  # pragma: no cover - Python 3.11+ is expected
    HAS_TOMLLIB = False


REPO = Path(__file__).resolve().parents[1]
MODULE_PATH = REPO / "scripts" / "config_inventory.py"
ENTRYPOINT = REPO / "bin" / "agent-sync"


def load_inventory_module():
    spec = importlib.util.spec_from_file_location("config_inventory", MODULE_PATH)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


class ConfigInventoryTests(unittest.TestCase):
    def setUp(self):
        self.tempdir = tempfile.TemporaryDirectory()
        root = Path(self.tempdir.name)
        self.home = root / "home"
        self.hub = root / "hub"
        (self.hub / "mcp").mkdir(parents=True)
        (self.hub / "manifest.yaml").write_text("skills: []\n", encoding="utf-8")
        (self.hub / "mcp" / "shared-servers.json").write_text(
            json.dumps({"mcpServers": {"shared": {"command": "/bin/sh"}}}),
            encoding="utf-8",
        )
        (self.hub / "mcp" / "retired-servers.json").write_text(
            json.dumps({"retiredServers": ["retired-server"]}),
            encoding="utf-8",
        )

    def tearDown(self):
        self.tempdir.cleanup()

    def test_canonical_shared_reader_sanitizes_unreadable_metadata(self):
        module = load_inventory_module()
        with mock.patch.object(
            module.Path,
            "exists",
            side_effect=PermissionError("PRIVATE-SHARED-PATH"),
        ):
            try:
                shared, issue = module.read_canonical_shared_mcp(self.hub)
            except OSError:
                self.fail("canonical shared reader propagated a metadata error")

        self.assertEqual(shared, {})
        self.assertEqual(issue, "unreadable")

    def test_rank_sources_prefers_healthy_source_over_newer_broken_source(self):
        cursor = self.home / ".cursor"
        cursor.mkdir(parents=True)
        cursor_config = cursor / "mcp.json"
        cursor_config.write_text(
            json.dumps({"mcpServers": {"shared": {"command": "/bin/sh"}}}),
            encoding="utf-8",
        )
        claude_config = self.home / ".claude.json"
        claude_config.write_text(
            json.dumps(
                {
                    "mcpServers": {
                        "shared": {"command": "/bin/sh"},
                        "broken": {"command": "definitely-missing-agent-sync-command"},
                    }
                }
            ),
            encoding="utf-8",
        )
        os.utime(cursor_config, (100, 100))
        os.utime(claude_config, (200, 200))

        module = load_inventory_module()
        ranked = module.rank_sources(module.collect_inventory(self.home, self.hub))

        self.assertEqual(ranked[0]["tool"], "cursor")
        self.assertTrue(ranked[0]["ready"])
        claude = next(record for record in ranked if record["tool"] == "claude")
        self.assertFalse(claude["ready"])
        self.assertEqual(claude["missing_commands"], ["broken"])

    def test_rank_sources_prefers_lower_hub_drift_over_newer_tool_only_entries(self):
        cursor = self.home / ".cursor"
        cursor.mkdir(parents=True)
        cursor_config = cursor / "mcp.json"
        cursor_config.write_text(
            json.dumps({"mcpServers": {"shared": {"command": "/bin/sh"}}}),
            encoding="utf-8",
        )
        claude_config = self.home / ".claude.json"
        claude_config.write_text(
            json.dumps(
                {
                    "mcpServers": {
                        "shared": {"command": "/bin/sh"},
                        "tool-only": {"command": "/bin/sh"},
                    }
                }
            ),
            encoding="utf-8",
        )
        os.utime(cursor_config, (100, 100))
        os.utime(claude_config, (200, 200))

        module = load_inventory_module()
        ranked = module.rank_sources(module.collect_inventory(self.home, self.hub))

        self.assertEqual(ranked[0]["tool"], "cursor")
        self.assertEqual(ranked[0]["tool_only_count"], 0)

    def test_rank_sources_prefers_top_level_source_over_profile_replica(self):
        cursor = self.home / ".cursor"
        cursor.mkdir(parents=True)
        cursor_config = cursor / "mcp.json"
        cursor_config.write_text(
            json.dumps({"mcpServers": {"shared": {"command": "/bin/sh"}}}),
            encoding="utf-8",
        )
        profile = (
            self.home
            / "Library"
            / "Application Support"
            / "Code"
            / "User"
            / "profiles"
            / "paper"
        )
        profile.mkdir(parents=True)
        profile_config = profile / "mcp.json"
        profile_config.write_text(
            json.dumps({"servers": {"shared": {"command": "/bin/sh"}}}),
            encoding="utf-8",
        )
        os.utime(cursor_config, (100, 100))
        os.utime(profile_config, (200, 200))

        module = load_inventory_module()
        ranked = module.rank_sources(module.collect_inventory(self.home, self.hub))

        self.assertEqual(ranked[0]["tool"], "cursor")

    def test_inventory_marks_retired_residue_unready(self):
        opencode = self.home / ".config" / "opencode"
        opencode.mkdir(parents=True)
        (opencode / "opencode.json").write_text(
            json.dumps(
                {
                    "mcp": {
                        "shared": {"type": "local", "command": ["/bin/sh"]},
                        "retired-server": {
                            "type": "remote",
                            "url": "https://example.invalid/mcp",
                        },
                    }
                }
            ),
            encoding="utf-8",
        )

        module = load_inventory_module()
        record = next(
            item
            for item in module.collect_inventory(self.home, self.hub)
            if item["tool"] == "opencode"
        )

        self.assertEqual(record["retired"], ["retired-server"])
        self.assertFalse(record["ready"])

    def test_inventory_covers_gemini_cli_and_each_antigravity_surface(self):
        sources = {
            "gemini": (".gemini/settings.json", "mcpServers"),
            "gemini-global": (
                ".gemini/config/mcp_config.json",
                "mcpServers",
            ),
            "antigravity-app": (
                ".gemini/antigravity/mcp_config.json",
                "mcpServers",
            ),
            "antigravity-cli": (
                ".gemini/antigravity-cli/mcp_config.json",
                "mcpServers",
            ),
            "antigravity-ide": (
                ".gemini/antigravity-ide/mcp_config.json",
                "mcpServers",
            ),
        }
        for relative, bucket in sources.values():
            path = self.home / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(
                json.dumps({bucket: {"shared": {"command": "/bin/sh"}}}),
                encoding="utf-8",
            )

        module = load_inventory_module()
        records = {
            item["tool"]: item
            for item in module.collect_inventory(self.home, self.hub)
        }

        for tool in sources:
            self.assertIn(tool, records)
            self.assertEqual(records[tool]["shared_count"], 1)

    def test_inventory_flags_case_insensitive_duplicate_server_names(self):
        settings = self.home / ".gemini" / "settings.json"
        settings.parent.mkdir(parents=True)
        settings.write_text(
            json.dumps(
                {
                    "mcpServers": {
                        "shared": {"command": "/bin/sh"},
                        "SHARED": {"command": "/bin/sh"},
                    }
                }
            ),
            encoding="utf-8",
        )

        module = load_inventory_module()
        record = next(
            item
            for item in module.collect_inventory(self.home, self.hub)
            if item["tool"] == "gemini"
        )

        self.assertEqual(record["duplicate_names"], [["SHARED", "shared"]])
        self.assertFalse(record["ready"])

    def test_inventory_marks_non_object_json_invalid(self):
        cursor = self.home / ".cursor"
        cursor.mkdir(parents=True)
        (cursor / "mcp.json").write_text("[]\n", encoding="utf-8")

        module = load_inventory_module()
        record = next(
            item
            for item in module.collect_inventory(self.home, self.hub)
            if item["tool"] == "cursor"
        )

        self.assertTrue(record["parse_error"])
        self.assertFalse(record["ready"])

    def test_trace_reports_locations_without_configuration_values(self):
        cursor = self.home / ".cursor"
        cursor.mkdir(parents=True)
        secret = "TOKEN_SHOULD_NOT_APPEAR"
        (cursor / "mcp.json").write_text(
            json.dumps(
                {
                    "mcpServers": {
                        "shared": {
                            "command": "/bin/sh",
                            "env": {"TOKEN": secret},
                        }
                    }
                }
            ),
            encoding="utf-8",
        )

        module = load_inventory_module()
        trace = module.trace_mcp("shared", self.home, self.hub)
        rendered = json.dumps(trace)

        self.assertEqual(trace["hub_status"], "shared")
        self.assertEqual(trace["locations"], ["cursor"])
        self.assertNotIn(secret, rendered)

    def test_inventory_ignores_disabled_codex_mcp(self):
        codex = self.home / ".codex"
        codex.mkdir(parents=True)
        (codex / "config.toml").write_text(
            '[mcp_servers.disabled]\n'
            'command = "definitely-missing-agent-sync-command"\n'
            "enabled = false\n"
            '[mcp_servers.enabled]\n'
            'command = "/bin/sh"\n'
            "enabled = true\n",
            encoding="utf-8",
        )

        module = load_inventory_module()
        record = next(
            item
            for item in module.collect_inventory(self.home, self.hub)
            if item["tool"] == "codex"
        )

        self.assertEqual(record["mcp_names"], ["enabled"])
        self.assertEqual(record["missing_commands"], [])
        self.assertTrue(record["ready"])

    def test_effective_coverage_distinguishes_disabled_drifted_and_plugin_owned(self):
        (self.hub / "policies").mkdir()
        (self.hub / "policies" / "tool-scopes.json").write_text(
            "{}\n",
            encoding="utf-8",
        )
        (self.hub / "mcp" / "shared-servers.json").write_text(
            json.dumps(
                {
                    "mcpServers": {
                        "disabled": {
                            "type": "http",
                            "url": "https://example.com/disabled",
                        },
                        "drifted": {
                            "type": "http",
                            "url": "https://example.com/right",
                        },
                        "plugin-owned": {
                            "type": "http",
                            "url": "https://example.com/plugin",
                        },
                        "missing": {"command": "/bin/sh"},
                    }
                }
            ),
            encoding="utf-8",
        )
        cursor = self.home / ".cursor"
        cursor.mkdir(parents=True)
        (cursor / "mcp.json").write_text(
            json.dumps(
                {
                    "mcpServers": {
                        "disabled": {
                            "type": "http",
                            "url": "https://example.com/disabled",
                            "disabled": True,
                        },
                        "drifted": {
                            "type": "http",
                            "url": "https://example.com/wrong",
                        },
                    }
                }
            ),
            encoding="utf-8",
        )
        plugin = self.home / ".cursor/plugins/local/example"
        plugin.mkdir(parents=True)
        (plugin / ".mcp.json").write_text(
            json.dumps(
                {
                    "mcpServers": {
                        "alias": {
                            "type": "http",
                            "url": "https://example.com/plugin/",
                        }
                    }
                }
            ),
            encoding="utf-8",
        )
        policies = self.hub / "policies"
        policies.mkdir(exist_ok=True)
        (policies / "tool-scopes.json").write_text(
            json.dumps(
                {
                    "capability_ownership": {
                        "capabilities": {
                            "example": {
                                "hub": {
                                    "skills": [],
                                    "mcp": ["plugin-owned"],
                                },
                                "targets": {
                                    "cursor": {
                                        "official_plugins": ["example"],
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

        module = load_inventory_module()
        coverage = module.resolve_mcp_coverage("cursor", self.home, self.hub)

        self.assertEqual(coverage["disabled"]["state"], "disabled")
        self.assertEqual(coverage["drifted"]["state"], "drifted")
        self.assertEqual(coverage["plugin-owned"]["state"], "plugin-owned")
        self.assertEqual(coverage["missing"]["state"], "missing")

        trace = module.trace_mcp("plugin-owned", self.home, self.hub)
        self.assertEqual(trace["ownership"]["cursor"], "plugin-owned")

    def test_same_name_different_transport_plugin_does_not_cover_shared_mcp(self):
        plugin = self.home / ".cursor/plugins/local/conflict"
        plugin.mkdir(parents=True)
        (plugin / ".mcp.json").write_text(
            json.dumps(
                {"mcpServers": {"shared": {"command": "/bin/echo"}}}
            ),
            encoding="utf-8",
        )

        module = load_inventory_module()
        coverage = module.resolve_mcp_coverage("cursor", self.home, self.hub)

        self.assertEqual(coverage["shared"]["state"], "missing")
        self.assertEqual(coverage["shared"]["owner"], "hub-managed")

    def test_explicit_missing_plugin_is_not_reported_as_plugin_owned(self):
        (self.hub / "policies").mkdir()
        (self.hub / "policies" / "tool-scopes.json").write_text(
            json.dumps(
                {
                    "capability_ownership": {
                        "capabilities": {
                            "example": {
                                "hub": {"skills": [], "mcp": ["shared"]},
                                "targets": {
                                    "cursor": {
                                        "official_plugins": ["official"],
                                        "selection": "plugin:official",
                                    }
                                },
                            }
                        }
                    }
                }
            ),
            encoding="utf-8",
        )

        module = load_inventory_module()
        coverage = module.resolve_mcp_coverage("cursor", self.home, self.hub)

        self.assertEqual(coverage["shared"]["state"], "owner-missing")
        self.assertEqual(coverage["shared"]["owner"], "plugin:official")

    def test_explicit_hub_conflict_is_consistent_in_mcp_coverage(self):
        (self.hub / "policies").mkdir()
        (self.hub / "policies" / "tool-scopes.json").write_text(
            json.dumps(
                {
                    "capability_ownership": {
                        "capabilities": {
                            "example": {
                                "hub": {"skills": [], "mcp": ["shared"]},
                                "targets": {
                                    "cursor": {
                                        "official_plugins": ["official"],
                                        "selection": "hub",
                                    }
                                },
                            }
                        }
                    }
                }
            ),
            encoding="utf-8",
        )
        plugin = self.home / ".cursor" / "plugins" / "local" / "official"
        plugin.mkdir(parents=True)
        cursor = self.home / ".cursor"
        (cursor / "mcp.json").write_text(
            json.dumps({"mcpServers": {"shared": {"command": "/bin/sh"}}}),
            encoding="utf-8",
        )

        module = load_inventory_module()
        coverage = module.resolve_mcp_coverage("cursor", self.home, self.hub)

        self.assertEqual(
            coverage["shared"],
            {"state": "ownership-conflict", "owner": "hub"},
        )

    def test_explicit_disabled_capability_is_not_reported_missing(self):
        (self.hub / "policies").mkdir()
        (self.hub / "policies" / "tool-scopes.json").write_text(
            json.dumps(
                {
                    "capability_ownership": {
                        "capabilities": {
                            "example": {
                                "hub": {"skills": [], "mcp": ["shared"]},
                                "targets": {
                                    "cursor": {"selection": "disabled"}
                                },
                            }
                        }
                    }
                }
            ),
            encoding="utf-8",
        )

        module = load_inventory_module()
        coverage = module.resolve_mcp_coverage("cursor", self.home, self.hub)

        self.assertEqual(
            coverage["shared"]["state"],
            "disabled-by-policy",
        )
        self.assertEqual(coverage["shared"]["owner"], "disabled")

    def test_sources_and_trace_entrypoints_emit_safe_json(self):
        cursor = self.home / ".cursor"
        cursor.mkdir(parents=True)
        (cursor / "mcp.json").write_text(
            json.dumps({"mcpServers": {"shared": {"command": "/bin/sh"}}}),
            encoding="utf-8",
        )
        env = os.environ | {
            "HOME": str(self.home),
            "AGENT_HUB_ROOT": str(self.hub),
            "AGENT_SYNC_HOME": str(REPO),
        }

        sources = subprocess.run(
            [str(ENTRYPOINT), "sources", "--json"],
            cwd=REPO,
            env=env,
            text=True,
            capture_output=True,
            check=True,
        )
        trace = subprocess.run(
            [str(ENTRYPOINT), "trace", "mcp", "shared", "--json"],
            cwd=REPO,
            env=env,
            text=True,
            capture_output=True,
            check=True,
        )

        self.assertEqual(json.loads(sources.stdout)["recommended"], "cursor")
        self.assertEqual(json.loads(trace.stdout)["hub_status"], "shared")

    @unittest.skipUnless(HAS_TOMLLIB, "requires tomllib (Python 3.11+)")
    def test_codex_reader_handles_quoted_tables_and_multiline_values(self):
        module = load_inventory_module()
        self.home.mkdir(parents=True, exist_ok=True)
        config = self.home / "config.toml"
        config.write_text(
            '[mcp_servers."quoted.name"]\n'
            'command = "tool"\n'
            "args = [\n"
            '  "--one",\n'
            '  "--two",\n'
            "]\n"
            "[mcp_servers.plain]\n"
            'url = "https://example.test/mcp"\n'
            "[mcp_servers.plain.http_headers]\n"
            'X-Key = "value"\n',
            encoding="utf-8",
        )

        servers, invalid = module._read_codex(config)

        self.assertFalse(invalid)
        self.assertEqual(sorted(servers), ["plain", "quoted.name"])
        self.assertEqual(servers["quoted.name"]["args"], ["--one", "--two"])
        self.assertEqual(servers["plain"]["url"], "https://example.test/mcp")
        self.assertEqual(servers["plain"]["http_headers"], {"X-Key": "value"})
        self.assertEqual(module._command(servers["quoted.name"]), "tool")

    @unittest.skipUnless(HAS_TOMLLIB, "requires tomllib (Python 3.11+)")
    def test_codex_reader_reports_invalid_toml(self):
        module = load_inventory_module()
        self.home.mkdir(parents=True, exist_ok=True)
        config = self.home / "config.toml"
        config.write_text("[mcp_servers.broken\ncommand = \n", encoding="utf-8")

        servers, invalid = module._read_codex(config)

        self.assertEqual(servers, {})
        self.assertTrue(invalid)

    @unittest.skipUnless(HAS_TOMLLIB, "requires tomllib (Python 3.11+)")
    def test_non_string_type_does_not_break_inventory(self):
        module = load_inventory_module()
        codex = self.home / ".codex"
        codex.mkdir(parents=True)
        (codex / "config.toml").write_text(
            "[mcp_servers.ok]\n"
            'command = "/bin/sh"\n'
            "[mcp_servers.odd]\n"
            'command = "/bin/sh"\n'
            'type = { kind = "stdio" }\n',
            encoding="utf-8",
        )

        record = next(
            item
            for item in module.collect_inventory(self.home, self.hub)
            if item["tool"] == "codex"
        )

        self.assertIn("ok", record["mcp_names"])

    @unittest.skipUnless(HAS_TOMLLIB, "requires tomllib (Python 3.11+)")
    def test_codex_reader_reports_toml_beyond_parser_limits(self):
        module = load_inventory_module()
        self.home.mkdir(parents=True, exist_ok=True)
        config = self.home / "config.toml"
        config.write_text('[mcp_servers.ok]\ncommand = "/bin/sh"\n', encoding="utf-8")
        for error in (ValueError("digit limit"), RecursionError("too deep")):
            with mock.patch.object(module.tomllib, "loads", side_effect=error):
                servers, invalid = module._read_codex(config)

            self.assertEqual(servers, {})
            self.assertTrue(invalid)

    def test_codex_reader_falls_back_without_tomllib(self):
        module = load_inventory_module()
        self.home.mkdir(parents=True, exist_ok=True)
        config = self.home / "config.toml"
        config.write_text(
            "[mcp_servers.plain]\n"
            'command = "tool"\n'
            'args = ["--one"]\n'
            "enabled = false\n",
            encoding="utf-8",
        )

        with mock.patch.object(module, "tomllib", None):
            servers, invalid = module._read_codex(config)

        self.assertFalse(invalid)
        self.assertEqual(servers["plain"]["args"], ["--one"])
        self.assertIs(servers["plain"]["enabled"], False)

    def test_absolute_command_must_be_executable_file(self):
        module = load_inventory_module()
        directory = self.home / "bin-dir"
        directory.mkdir(parents=True)
        plain = self.home / "plain.txt"
        plain.write_text("x", encoding="utf-8")
        plain.chmod(0o644)
        tool = self.home / "tool"
        tool.write_text("#!/bin/sh\n", encoding="utf-8")
        tool.chmod(0o755)

        self.assertFalse(module._command_available(str(directory)))
        self.assertFalse(module._command_available(str(plain)))
        self.assertTrue(module._command_available(str(tool)))
        self.assertFalse(module._command_available("~agent-sync-no-such-user/bin/tool"))
        self.assertFalse(module._command_available("~bad\x00user/bin/tool"))
        self.assertFalse(module._command_available("/tmp/" + "a" * 1100))


if __name__ == "__main__":
    unittest.main()
