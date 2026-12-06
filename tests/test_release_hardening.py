"""Regression tests for the pre-release hardening fixes."""
import importlib.util
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
CLI = REPO / "bin" / "agent-sync"
sys.path.insert(0, str(REPO / "scripts"))


def load(name: str):
    spec = importlib.util.spec_from_file_location(name.replace("-", "_"), REPO / "scripts" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class ReleaseHardeningTests(unittest.TestCase):
    def run_cli(self, *args: str, home: Path, hub: Path):
        env = {**os.environ, "HOME": str(home), "AGENT_HUB_ROOT": str(hub), "AGENT_SYNC_AUTO_UPDATE": "0"}
        return subprocess.run(["bash", str(CLI), *args], capture_output=True, text=True, env=env, timeout=60)

    def test_help_prints_no_shell_errors(self):
        with tempfile.TemporaryDirectory() as tmp:
            result = self.run_cli("--help", home=Path(tmp), hub=Path(tmp) / "hub")
        self.assertNotIn("command not found", result.stderr)

    def test_unsupported_preview_flags_stop_before_any_write(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            hub = home / "hub"
            hub.mkdir()
            (hub / "manifest.yaml").write_text("skills: []\n")
            before = sorted(p.relative_to(home) for p in home.rglob("*"))
            for args in (("all", "--dry-run"), ("mcp", "--dry-run")):
                with self.subTest(args=args):
                    result = self.run_cli(*args, home=home, hub=hub)
                    self.assertEqual(result.returncode, 2)
                    self.assertIn("nothing changed", result.stderr)
            self.assertEqual(sorted(p.relative_to(home) for p in home.rglob("*")), before)

    def test_empty_sync_source_stops_before_distribution(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            hub = home / "hub"
            skill = hub / "skills" / "example"
            skill.mkdir(parents=True)
            (skill / "SKILL.md").write_text("# Example\n", encoding="utf-8")
            (hub / "manifest.yaml").write_text("skills:\n  - example\n", encoding="utf-8")
            before = sorted(p.relative_to(home) for p in home.rglob("*"))

            result = self.run_cli("sync", "--from", "", home=home, hub=hub)

            self.assertNotEqual(result.returncode, 0)
            self.assertIn("--from requires a tool name", result.stderr)
            self.assertEqual(sorted(p.relative_to(home) for p in home.rglob("*")), before)

    def test_headers_do_not_follow_a_changed_endpoint(self):
        merge = load("merge-mcp")
        template = {"type": "http", "url": "https://new.example.invalid/mcp"}
        existing = {"type": "http", "url": "https://old.example.invalid/mcp",
                    "headers": {"Authorization": "Bearer placeholder-old"}}
        out = merge.to_cursor_shape(template, existing, {})
        self.assertNotIn("headers", out)
        same = merge.to_cursor_shape({"type": "http", "url": "https://old.example.invalid/v2"}, existing, {})
        self.assertEqual(same.get("headers"), existing["headers"])

    def test_codex_headers_do_not_follow_a_changed_endpoint(self):
        codex = load("merge-mcp-codex")
        existing = {"url": "https://old.example.invalid/mcp", "http_headers": {"Authorization": "Bearer placeholder-old"}}
        text = codex.render_server("demo", {"type": "http", "url": "https://new.example.invalid/mcp"}, existing)
        self.assertNotIn("placeholder-old", text)

    def test_codex_placeholder_is_not_refilled_from_a_moved_endpoint(self):
        codex = load("merge-mcp-codex")
        existing = {"url": "https://old.example.invalid/mcp", "http_headers": {"Authorization": "Bearer placeholder-old"}}
        template = {"type": "http", "url": "https://new.example.invalid/mcp",
                    "headers": {"Authorization": "${DEMO_TOKEN}"}}
        text = codex.render_server("demo", template, existing)
        self.assertNotIn("placeholder-old", text)

    def test_default_port_counts_as_same_origin(self):
        merge = load("merge-mcp")
        self.assertTrue(merge.same_origin("https://h.example.invalid/a", "https://h.example.invalid:443/b"))
        self.assertFalse(merge.same_origin("https://h.example.invalid/a", "http://h.example.invalid/a"))


if __name__ == "__main__":
    unittest.main()
