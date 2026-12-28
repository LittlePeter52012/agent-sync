import hashlib
import json
import os
import shutil
import stat
import subprocess
import tempfile
import time
import unittest
from unittest import mock
from pathlib import Path

from scripts import rule_blocks


REPO = Path(__file__).resolve().parents[1]
ENTRYPOINT = REPO / "bin" / "agent-sync"
SYNC_RULES = REPO / "scripts" / "sync-rules.sh"
VERIFY_ALL = REPO / "scripts" / "verify-all.sh"
DOCTOR = REPO / "scripts" / "agent-doctor.py"
AGGREGATE_TARGETS = (
    ".claude/CLAUDE.md",
    ".codex/AGENTS.md",
    ".gemini/GEMINI.md",
)


class SyncRulesTests(unittest.TestCase):
    def setUp(self):
        self.tempdir = tempfile.TemporaryDirectory()
        self.root = Path(self.tempdir.name)
        self.home = self.root / "home"
        self.hub = self.root / "hub"
        self.rules = self.hub / "rules"
        self.rules.mkdir(parents=True)
        (self.hub / "manifest.yaml").write_text(
            "skills: []\n",
            encoding="utf-8",
        )
        (self.hub / "mcp").mkdir()
        (self.hub / "mcp" / "shared-servers.json").write_text(
            '{"mcpServers": {}}\n',
            encoding="utf-8",
        )
        self.rule_text = {
            "alpha": "[Alpha Rule]\nLine with two spaces  \n  Indented tail",
            "beta": "[Beta Rule]\n\nSecond body.\n\n",
        }
        for name, text in self.rule_text.items():
            (self.rules / f"{name}.md").write_text(text, encoding="utf-8")

    def tearDown(self):
        self.tempdir.cleanup()

    def initialize_aggregate_targets(self, content):
        for relative in AGGREGATE_TARGETS:
            target = self.home / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(content, encoding="utf-8")

    def initialize_aggregate_target_bytes(self, content):
        for relative in AGGREGATE_TARGETS:
            target = self.home / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(content)

    def run_sync(self, *args, check=True):
        return subprocess.run(
            ["bash", str(SYNC_RULES), *args],
            cwd=self.root,
            env=os.environ
            | {
                "HOME": str(self.home),
                "AGENT_HUB_ROOT": str(self.hub),
            },
            text=True,
            capture_output=True,
            check=check,
        )

    def aggregate_bytes(self):
        return {
            relative: (self.home / relative).read_bytes()
            for relative in AGGREGATE_TARGETS
        }

    def output_snapshot(self):
        paths = [self.home / relative for relative in AGGREGATE_TARGETS]
        paths.extend(
            sorted(
                (self.home / ".copilot" / "instructions").glob(
                    "*.instructions.md"
                )
            )
        )
        return {
            str(path): (path.read_bytes(), path.stat().st_mtime_ns)
            for path in paths
            if path.exists()
        }

    def tree_snapshot(self, root=None):
        root = root or self.home
        snapshot = {}
        if not root.exists():
            return snapshot
        for path in sorted(root.rglob("*")):
            relative = str(path.relative_to(root))
            metadata = path.lstat()
            mode = stat.S_IMODE(metadata.st_mode)
            if stat.S_ISREG(metadata.st_mode):
                snapshot[relative] = (
                    "file",
                    path.read_bytes(),
                    mode,
                    metadata.st_mtime_ns,
                )
            elif stat.S_ISDIR(metadata.st_mode):
                snapshot[relative] = ("directory", mode)
            elif stat.S_ISLNK(metadata.st_mode):
                snapshot[relative] = ("symlink", os.readlink(path), mode)
            else:
                snapshot[relative] = ("other", mode)
        return snapshot

    def test_aggregate_rules_are_byte_idempotent_for_empty_targets(self):
        self.initialize_aggregate_targets("")

        self.run_sync()
        first = self.aggregate_bytes()
        self.run_sync()

        self.assertEqual(self.aggregate_bytes(), first)

    def initialize_large_gemini_rules(self):
        for name in self.rule_text:
            self.rule_text[name] = f"[{name}]\n" + "规则" * 2300 + "\n"
            (self.rules / f"{name}.md").write_text(
                self.rule_text[name], encoding="utf-8"
            )
        preface = "User rules.\nKeep this local preference.\n\n"
        legacy = preface + "\n\n".join(
            rule_blocks.build_managed_block(name, content, True)
            for name, content in self.rule_text.items()
        ) + "\n"
        self.initialize_aggregate_targets(legacy)
        return preface, legacy.encode("utf-8")

    def verify_rules(self):
        env = os.environ | {
            "HOME": str(self.home),
            "AGENT_HUB_ROOT": str(self.hub),
        }
        verify = subprocess.run(
            ["bash", str(VERIFY_ALL)], cwd=self.root, env=env,
            text=True, capture_output=True,
        )
        doctor = subprocess.run(
            ["python3", str(DOCTOR), "--json"], cwd=self.root, env=env,
            text=True, capture_output=True, check=True,
        )
        messages = "\n".join(
            finding["message"]
            for finding in json.loads(doctor.stdout)["findings"]
        )
        return verify, messages

    def rule_output_bytes(self):
        paths = [self.home / relative for relative in AGGREGATE_TARGETS]
        for directory in (".copilot/instructions", ".gemini/config/rules", ".gemini/.agent-sync-backups"):
            paths.extend((self.home / directory).glob("*"))
        return {str(path): path.read_bytes() for path in paths if path.is_file()}

    def test_first_full_sync_creates_rule_targets_in_fresh_home(self):
        self.home.mkdir()
        hub = self.root / "fresh-hub"
        env = os.environ | {
            "HOME": str(self.home),
            "AGENT_HUB_ROOT": str(hub),
            "HERMES_HOME": str(self.root / "hermes"),
        }
        subprocess.run(
            [str(ENTRYPOINT), "init"], cwd=self.root, env=env,
            text=True, capture_output=True, check=True,
        )
        (hub / "rules" / "alpha.md").write_text("Use the shared rules.\n")

        synced = subprocess.run(
            [str(ENTRYPOINT), "sync"], cwd=self.root, env=env,
            text=True, capture_output=True,
        )

        self.assertEqual(synced.returncode, 0, synced.stdout + synced.stderr)
        for relative in AGGREGATE_TARGETS:
            self.assertIn("Use the shared rules.", (self.home / relative).read_text())
        copilot = self.home / ".copilot" / "instructions" / "alpha.instructions.md"
        self.assertIn("Use the shared rules.", copilot.read_text())

    def test_oversize_gemini_migrates_complete_blocks_with_recovery_backup(self):
        preface, original = self.initialize_large_gemini_rules()

        self.run_sync()

        gemini = self.home / ".gemini" / "GEMINI.md"
        self.assertEqual(gemini.read_bytes(), preface.encode("utf-8"))
        modules = rule_blocks.antigravity_rule_files(self.home)
        self.assertEqual(len(modules), len(self.rule_text))
        for module in modules:
            data = module.read_bytes()
            self.assertLessEqual(len(data), 24_000)
            self.assertTrue(data.startswith(b"---\ntrigger: always_on\n"))
            parsed = rule_blocks.parse_managed_blocks(
                data.decode("utf-8"), set(self.rule_text)
            )
            self.assertEqual(len(parsed.blocks), 1)
            self.assertFalse(parsed.issues)
            block = parsed.blocks[0]
            self.assertEqual(block.text, rule_blocks.build_managed_block(
                block.name, self.rule_text[block.name], True
            ))
        backups = list((self.home / ".gemini" / ".agent-sync-backups").glob("*.bak"))
        self.assertEqual([path.read_bytes() for path in backups], [original])
        for relative in AGGREGATE_TARGETS[:2]:
            text = (self.home / relative).read_text()
            self.assertEqual(text.encode("utf-8"), original)
        verify, messages = self.verify_rules()
        self.assertEqual(verify.returncode, 0, verify.stdout + verify.stderr)
        self.assertNotIn("synced rule", messages)
        self.assertNotIn("synced-rule", messages)
        first = self.rule_output_bytes()
        self.run_sync()
        self.assertEqual(self.rule_output_bytes(), first)

    def test_modular_gemini_removes_only_generated_retired_rules(self):
        self.initialize_large_gemini_rules()
        self.run_sync()
        directory = self.home / ".gemini" / "config" / "rules"
        manual = directory / "agent-sync-user.md"
        manual.write_text("---\ntrigger: always_on\n---\nUser rule.\n")
        (self.rules / "beta.md").unlink()

        self.run_sync()

        self.assertFalse((directory / "agent-sync-beta.md").exists())
        self.assertTrue((directory / "agent-sync-alpha.md").exists())
        self.assertEqual(manual.read_text(), "---\ntrigger: always_on\n---\nUser rule.\n")
        self.assertNotIn("agent-sync:begin:", (self.home / ".gemini/GEMINI.md").read_text())
        first = self.rule_output_bytes()
        self.run_sync()
        self.assertEqual(self.rule_output_bytes(), first)

    def test_antigravity_target_updates_only_gemini_and_rejects_unknown_targets(self):
        self.initialize_large_gemini_rules()
        copilot = self.home / ".copilot/instructions/user.instructions.md"
        copilot.parent.mkdir(parents=True)
        copilot.write_text("User Copilot instructions.\n")
        untouched = [self.home / relative for relative in AGGREGATE_TARGETS[:2]] + [copilot]
        before = {path: (path.read_bytes(), path.stat().st_mtime_ns) for path in untouched}
        env = os.environ | {"HOME": str(self.home), "AGENT_HUB_ROOT": str(self.hub)}
        result = subprocess.run(
            [str(REPO / "bin/agent-sync"), "rules", "--target", "antigravity"],
            env=env, cwd=self.root, text=True, capture_output=True,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(len(rule_blocks.antigravity_rule_files(self.home)), 2)
        self.assertEqual(
            {path: (path.read_bytes(), path.stat().st_mtime_ns) for path in untouched},
            before,
        )
        self.assertEqual(list(copilot.parent.iterdir()), [copilot])
        for args in (("--target", "unknown"), ("--target",), ("--target", "all"), ("--bad", "antigravity")):
            before = self.rule_output_bytes()
            result = self.run_sync(*args, check=False)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("Usage:", result.stderr)
            self.assertEqual(self.rule_output_bytes(), before)

    def test_modular_gemini_does_not_require_a_standalone_global_file(self):
        self.initialize_large_gemini_rules()
        self.run_sync()
        (self.home / ".gemini/GEMINI.md").unlink()

        verify, messages = self.verify_rules()
        self.assertEqual(verify.returncode, 0, verify.stdout + verify.stderr)
        self.assertNotIn("synced rule", messages)
        self.assertNotIn("GEMINI.md", messages)
        self.run_sync()
        self.assertEqual(len(rule_blocks.antigravity_rule_files(self.home)), 2)

    def test_modular_gemini_refuses_a_user_owned_filename_collision(self):
        self.initialize_large_gemini_rules()
        collision = self.home / ".gemini/config/rules/agent-sync-alpha.md"
        collision.parent.mkdir(parents=True)
        collision.write_text("---\ntrigger: always_on\n---\nUser rule.\n")
        before = self.rule_output_bytes()

        result = self.run_sync(check=False)

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("refusing to overwrite non-managed rule", result.stderr)
        self.assertEqual(self.rule_output_bytes(), before)

    def test_retiring_a_module_is_part_of_the_output_transaction(self):
        self.initialize_large_gemini_rules()
        self.run_sync()
        retired = self.home / ".gemini/config/rules/agent-sync-beta.md"
        retired.chmod(0o444)
        (self.rules / "beta.md").unlink()
        before = self.rule_output_bytes()

        result = self.run_sync(check=False)

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("output transaction failed", result.stderr)
        self.assertEqual(self.rule_output_bytes(), before)
        retired.chmod(0o644)

    def test_verify_and_doctor_reject_an_old_active_retired_module(self):
        self.initialize_large_gemini_rules()
        self.run_sync()
        retired = self.home / ".gemini/config/rules/agent-sync-beta.md"
        old_data = retired.read_bytes()
        (self.rules / "beta.md").unlink()
        self.run_sync()
        retired.write_bytes(old_data)

        verify, messages = self.verify_rules()

        self.assertNotEqual(verify.returncode, 0)
        self.assertIn("structural rule error in Gemini", verify.stdout)
        self.assertIn("Structural synced-rule error in GEMINI.md", messages)

    def test_verify_and_doctor_reject_a_current_block_in_a_manual_module(self):
        self.initialize_large_gemini_rules()
        self.run_sync()
        module = self.home / ".gemini/config/rules/agent-sync-alpha.md"
        data = module.read_text(encoding="utf-8")
        module.write_text(
            data.replace("trigger: always_on\n", "trigger: manual\n", 1),
            encoding="utf-8",
        )
        self.assertIn(module, rule_blocks.antigravity_rule_files(self.home))

        verify, messages = self.verify_rules()

        self.assertNotEqual(verify.returncode, 0)
        self.assertIn("structural rule error in Gemini", verify.stdout)
        self.assertIn("Structural synced-rule error in GEMINI.md", messages)
        self.run_sync()
        self.assertTrue(
            module.read_bytes().startswith(b"---\ntrigger: always_on\n")
        )
        verify, messages = self.verify_rules()
        self.assertEqual(verify.returncode, 0, verify.stdout + verify.stderr)
        self.assertNotIn("synced-rule", messages)
        self.assertNotIn("GEMINI.md", messages)

    def test_modular_gemini_sync_does_not_recreate_a_deleted_global_file(self):
        self.initialize_large_gemini_rules()
        self.run_sync()
        gemini = self.home / ".gemini/GEMINI.md"
        gemini.unlink()

        self.run_sync()

        self.assertFalse(gemini.exists())
        self.assertEqual(len(rule_blocks.antigravity_rule_files(self.home)), 2)
        verify, messages = self.verify_rules()
        self.assertEqual(verify.returncode, 0, verify.stdout + verify.stderr)
        self.assertNotIn("synced rule", messages)
        self.assertNotIn("GEMINI.md", messages)

    def test_retired_module_cleanup_does_not_unlink_restored_active_rule(self):
        self.initialize_large_gemini_rules()
        self.run_sync()
        module = self.home / ".gemini/config/rules/agent-sync-beta.md"
        active_bytes = module.read_bytes()
        self.assertFalse(rule_blocks.unlink_if_retired_antigravity_rule(module))
        self.assertTrue(module.exists())
        self.assertEqual(module.read_bytes(), active_bytes)

        symlink = self.home / ".gemini/config/rules/agent-sync-link.md"
        symlink.symlink_to(module)
        self.assertFalse(rule_blocks.unlink_if_retired_antigravity_rule(symlink))
        self.assertTrue(symlink.is_symlink())
        symlink.unlink()

        module.write_text(rule_blocks.ANTIGRAVITY_RETIRED_RULE_HEADER, encoding="utf-8")
        self.assertTrue(rule_blocks.unlink_if_retired_antigravity_rule(module))
        self.assertFalse(module.exists())

    def test_modular_gemini_backup_fails_closed_on_corrupt_or_symlink_and_protects_restored_file(self):
        _preface, original = self.initialize_large_gemini_rules()
        digest = hashlib.sha256(original).hexdigest()[:16]
        backup = (
            self.home
            / ".gemini"
            / ".agent-sync-backups"
            / f"GEMINI.md.before-modular-{digest}.bak"
        )
        backup.parent.mkdir(parents=True, exist_ok=True)
        backup.write_bytes(b"corrupted-partial-backup")
        before = self.tree_snapshot()

        corrupt_result = self.run_sync(check=False)
        self.assertNotEqual(corrupt_result.returncode, 0)
        self.assertIn("invalid recovery backup", corrupt_result.stderr)
        self.assertEqual(self.tree_snapshot(), before)

        backup.unlink()
        decoy = self.root / "decoy.bak"
        decoy.write_bytes(original)
        backup.symlink_to(decoy)
        before_symlink = self.tree_snapshot()

        symlink_result = self.run_sync(check=False)
        self.assertNotEqual(symlink_result.returncode, 0)
        self.assertIn("invalid recovery backup", symlink_result.stderr)
        self.assertEqual(self.tree_snapshot(), before_symlink)

        backup.unlink()
        self.run_sync()
        self.assertEqual(backup.read_bytes(), original)

        # Restoring a modified legacy GEMINI.md while modules already exist must also back up before stripping.
        restored = b"Restored user preface.\n\n" + original
        restored_digest = hashlib.sha256(restored).hexdigest()[:16]
        restored_backup = (
            self.home
            / ".gemini"
            / ".agent-sync-backups"
            / f"GEMINI.md.before-modular-{restored_digest}.bak"
        )
        (self.home / ".gemini/GEMINI.md").write_bytes(restored)
        self.run_sync()
        self.assertTrue(restored_backup.is_file())
        self.assertEqual(restored_backup.read_bytes(), restored)

    def test_verify_and_doctor_reject_unmarked_stray_body_in_generated_modules(self):
        self.initialize_large_gemini_rules()
        self.run_sync()
        alpha = self.home / ".gemini/config/rules/agent-sync-alpha.md"
        original_alpha = alpha.read_text(encoding="utf-8")

        # 1. always_on header with stray prose outside the managed block
        alpha.write_text(original_alpha + "Stray unmanaged instruction.\n", encoding="utf-8")
        verify, messages = self.verify_rules()
        self.assertNotEqual(verify.returncode, 0)
        self.assertIn("structural rule error in Gemini", verify.stdout)
        self.assertIn("Structural synced-rule error in GEMINI.md", messages)

        # 2. always_on header with no managed block at all (unmarked stray body)
        alpha.write_text(
            rule_blocks.ANTIGRAVITY_RULE_HEADER + "Only stray prose.\n",
            encoding="utf-8",
        )
        verify, messages = self.verify_rules()
        self.assertNotEqual(verify.returncode, 0)
        self.assertIn("structural rule error in Gemini", verify.stdout)
        self.assertIn("Structural synced-rule error in GEMINI.md", messages)

        # 3. retired manual header with stray unmarked prose (no block)
        alpha.write_text(original_alpha, encoding="utf-8")
        stray_retired = self.home / ".gemini/config/rules/agent-sync-old.md"
        stray_retired.write_text(
            rule_blocks.ANTIGRAVITY_RETIRED_RULE_HEADER + "Leftover prose.\n",
            encoding="utf-8",
        )
        verify, messages = self.verify_rules()
        self.assertNotEqual(verify.returncode, 0)
        self.assertIn("structural rule error in Gemini", verify.stdout)
        self.assertIn("Structural synced-rule error in GEMINI.md", messages)

    def test_antigravity_module_scan_handles_crlf_headers_and_unreadable_foreign_files(self):
        self.initialize_large_gemini_rules()
        self.run_sync()
        beta = self.home / ".gemini/config/rules/agent-sync-beta.md"
        beta.write_bytes(beta.read_bytes().replace(b"\n", b"\r\n"))
        self.assertIn(beta, rule_blocks.antigravity_rule_files(self.home))

        foreign = self.home / ".gemini/config/rules/agent-sync-notes.md"
        foreign.write_text("Private note.\n", encoding="utf-8")
        foreign.chmod(0o000)
        self.addCleanup(lambda: foreign.exists() and foreign.chmod(0o644))

        self.assertNotIn(foreign, rule_blocks.antigravity_rule_files(self.home))
        (self.rules / "beta.md").unlink()
        self.run_sync()
        self.assertFalse(beta.exists())
        verify, messages = self.verify_rules()
        self.assertEqual(verify.returncode, 0, verify.stdout + verify.stderr)
        self.assertNotIn("GEMINI.md", messages)

    def test_modular_gemini_enforces_the_utf8_byte_limit_without_splitting_blocks(self):
        self.initialize_large_gemini_rules()
        header = rule_blocks.ANTIGRAVITY_RULE_HEADER
        overhead = len((header + rule_blocks.build_managed_block("alpha", "A", True) + "\n").encode()) - 1
        source = "A" * (24_000 - overhead)
        (self.rules / "alpha.md").write_text(source)
        self.run_sync()
        module = self.home / ".gemini/config/rules/agent-sync-alpha.md"
        self.assertEqual(len(module.read_bytes()), 24_000)
        before = self.tree_snapshot()
        (self.rules / "alpha.md").write_text(source + "雪")

        result = self.run_sync(check=False)

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("as a complete block", result.stderr)
        self.assertEqual(self.tree_snapshot(), before)

    def test_verify_and_doctor_detect_modular_drift_duplicates_and_missing_rules(self):
        self.initialize_large_gemini_rules()
        self.run_sync()
        module = self.home / ".gemini/config/rules/agent-sync-alpha.md"
        original = module.read_text()
        module.write_text(original.replace(self.rule_text["alpha"], "Drifted body.\n", 1))
        verify, messages = self.verify_rules()
        self.assertNotEqual(verify.returncode, 0)
        self.assertIn("Drifted synced rule in GEMINI.md: alpha.md", messages)
        module.write_text(original)
        gemini = self.home / ".gemini/GEMINI.md"
        gemini.write_text(rule_blocks.build_managed_block("alpha", self.rule_text["alpha"], True))
        verify, messages = self.verify_rules()
        self.assertNotEqual(verify.returncode, 0)
        self.assertIn("Missing or duplicate synced rule in GEMINI.md: alpha.md", messages)
        gemini.write_text("User rules.\n")
        module.unlink()
        verify, messages = self.verify_rules()
        self.assertNotEqual(verify.returncode, 0)
        self.assertIn("Missing or duplicate synced rule in GEMINI.md: alpha.md", messages)

    def test_aggregate_rules_preserve_prose_and_canonicalize_legacy_separators(self):
        alpha = self.rule_text["alpha"]
        beta = self.rule_text["beta"].strip()
        legacy = (
            "  User preface.  \n\n\n"
            f"{alpha}\n\n"
            "<!-- agent-sync:begin:alpha -->\n"
            "stale alpha copy\n"
            "<!-- agent-sync:end:alpha -->\n\n\n"
            "User closing.\n\n\n"
            f"{beta}\n"
        )
        self.initialize_aggregate_targets(legacy)

        self.run_sync()
        first = self.aggregate_bytes()
        self.run_sync()

        self.assertEqual(self.aggregate_bytes(), first)
        expected = (
            "  User preface.  \n\n"
            "User closing.\n\n"
            "<!-- agent-sync:begin:alpha -->\n"
            "[Alpha Rule]\n"
            "Line with two spaces  \n"
            "  Indented tail\n"
            "<!-- agent-sync:end:alpha -->\n\n"
            "<!-- agent-sync:begin:beta -->\n"
            "[Beta Rule]\n\n"
            "Second body.\n\n"
            "<!-- agent-sync:end:beta -->\n"
        ).encode("utf-8")
        for relative, data in first.items():
            with self.subTest(target=relative):
                text = data.decode("utf-8")
                self.assertEqual(data, expected)
                for name, rule in self.rule_text.items():
                    self.assertEqual(
                        text.count(f"<!-- agent-sync:begin:{name} -->"),
                        1,
                    )
                    self.assertEqual(
                        text.count(f"<!-- agent-sync:end:{name} -->"),
                        1,
                    )
                    self.assertIn(rule.encode("utf-8"), data)

    def test_copilot_rule_files_remain_stable_and_preserve_source_text(self):
        self.initialize_aggregate_targets("")

        self.run_sync()
        copilot = self.home / ".copilot" / "instructions"
        first = {
            path.name: path.read_bytes()
            for path in sorted(copilot.glob("*.instructions.md"))
        }
        self.run_sync()
        second = {
            path.name: path.read_bytes()
            for path in sorted(copilot.glob("*.instructions.md"))
        }

        self.assertEqual(second, first)
        self.assertEqual(
            set(first),
            {"alpha.instructions.md", "beta.instructions.md"},
        )
        self.assertEqual(
            first,
            {
                "alpha.instructions.md": (
                    "---\n"
                    'name: "alpha"\n'
                    "description: Agent rule synced by agent-sync from personal hub.\n"
                    'applyTo: "**"\n'
                    "---\n\n"
                    "[Alpha Rule]\n"
                    "Line with two spaces  \n"
                    "  Indented tail\n"
                ).encode("utf-8"),
                "beta.instructions.md": (
                    "---\n"
                    'name: "beta"\n'
                    "description: Agent rule synced by agent-sync from personal hub.\n"
                    'applyTo: "**"\n'
                    "---\n\n"
                    "[Beta Rule]\n\n"
                    "Second body.\n\n"
                ).encode("utf-8"),
            },
        )
        for name, rule in self.rule_text.items():
            with self.subTest(rule=name):
                self.assertIn(rule.encode("utf-8"), first[f"{name}.instructions.md"])

    def test_copilot_user_owned_filename_collision_stops_all_rule_writes(self):
        self.initialize_aggregate_targets("Local instructions\n")
        collision = self.home / ".copilot" / "instructions" / "alpha.instructions.md"
        collision.parent.mkdir(parents=True)
        collision.write_text("---\napplyTo: '**'\n---\nLocal Copilot instructions.\n")
        before = self.tree_snapshot()

        result = self.run_sync(check=False)

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("refusing to overwrite non-managed rule", result.stderr)
        self.assertEqual(self.tree_snapshot(), before)

    def test_copilot_updates_and_retires_legacy_generated_files(self):
        self.initialize_aggregate_targets("")
        self.run_sync()
        copilot = self.home / ".copilot" / "instructions"
        for name in self.rule_text:
            target = copilot / f"{name}.instructions.md"
            legacy = target.read_bytes().replace(
                f'name: "{name}"'.encode(), f"name: {name}".encode()
            )
            target.write_bytes(legacy)
        (self.rules / "beta.md").unlink()
        (self.rules / "alpha.md").write_text("Updated instructions.\n")

        self.run_sync()

        alpha = (copilot / "alpha.instructions.md").read_bytes()
        self.assertIn(b'name: "alpha"\n', alpha)
        self.assertTrue(alpha.endswith(b"Updated instructions.\n"))
        self.assertFalse((copilot / "beta.instructions.md").exists())

    def test_verify_and_doctor_reject_missing_or_drifted_copilot_rule(self):
        self.initialize_aggregate_targets("")
        self.run_sync()
        alpha = self.home / ".copilot" / "instructions" / "alpha.instructions.md"
        original = alpha.read_bytes()

        for modified in (None, original + b"Stray instructions.\n"):
            with self.subTest(modified=modified):
                if modified is None:
                    alpha.unlink()
                else:
                    alpha.write_bytes(modified)

                verify, messages = self.verify_rules()

                self.assertNotEqual(verify.returncode, 0)
                self.assertIn("❌ Copilot managed rule alpha.md", verify.stdout)
                self.assertIn("Missing or drifted synced rule in Copilot: alpha.md", messages)

        self.run_sync()
        verify, messages = self.verify_rules()
        self.assertEqual(verify.returncode, 0, verify.stdout + verify.stderr)
        self.assertNotIn("synced rule in Copilot", messages)

    def test_verify_reports_failure_with_256_missing_rule_outputs(self):
        for number in range(62):
            (self.rules / f"extra-{number}.md").write_text(f"Rule {number}.\n")

        verify, _messages = self.verify_rules()

        self.assertEqual(verify.returncode, 1)
        self.assertEqual(verify.stdout.count("managed rule"), 256)
        self.assertIn("至少 255 项失败", verify.stdout)

    def test_batch_sync_preserves_overlapping_bodies_and_foreign_markers(self):
        alpha = (
            "[Alpha]\n"
            "Before overlap\n"
            "[Beta]\nShared body\n"
            "After overlap\n"
            "<!-- agent-sync:begin:beta -->\n"
            "literal foreign marker body\n"
            "<!-- agent-sync:end:beta -->\n"
            "<!-- agent-sync:begin:unknown -->\n"
            "literal unknown marker body\n"
            "<!-- agent-sync:end:unknown -->\n"
        )
        beta = "[Beta]\nShared body"
        (self.rules / "alpha.md").write_text(alpha, encoding="utf-8")
        (self.rules / "beta.md").write_text(beta, encoding="utf-8")
        self.initialize_aggregate_targets("")

        self.run_sync()
        first = self.aggregate_bytes()
        self.run_sync()

        self.assertEqual(self.aggregate_bytes(), first)
        for relative, data in first.items():
            with self.subTest(target=relative):
                self.assertIn(alpha.encode("utf-8"), data)
                self.assertIn(beta.encode("utf-8"), data)
                logical = rule_blocks.parse_managed_blocks(
                    data.decode("utf-8"),
                    {"alpha", "beta"},
                ).blocks
                self.assertEqual(
                    [block.name for block in logical],
                    ["alpha", "beta"],
                )
                self.assertEqual(
                    rule_blocks.parse_managed_blocks(
                        data.decode("utf-8"),
                        {"alpha", "beta"},
                    ).issues,
                    [],
                )
                self.assertEqual(
                    data.count(
                        b"<!-- agent-sync:begin:alpha -->\n[Alpha]\n"
                    ),
                    1,
                )
                self.assertEqual(
                    data.count(
                        b"<!-- agent-sync:begin:beta -->\n[Beta]\n"
                    ),
                    1,
                )

        env = os.environ | {
            "HOME": str(self.home),
            "AGENT_HUB_ROOT": str(self.hub),
        }
        verify = subprocess.run(
            ["bash", str(VERIFY_ALL)],
            cwd=self.root,
            env=env,
            text=True,
            capture_output=True,
        )
        self.assertEqual(verify.returncode, 0, verify.stdout + verify.stderr)
        doctor = subprocess.run(
            ["python3", str(DOCTOR), "--json"],
            cwd=self.root,
            env=env,
            text=True,
            capture_output=True,
            check=True,
        )
        messages = "\n".join(
            finding["message"]
            for finding in json.loads(doctor.stdout)["findings"]
        )
        self.assertNotIn("synced rule", messages)

    def test_crlf_and_mixed_newlines_are_preserved_byte_for_byte(self):
        rule_bytes = {
            "alpha": b"[Alpha]\r\nCRLF body\r\n",
            "beta": b"[Beta]\nMixed body\r\nNo EOL",
        }
        for name, data in rule_bytes.items():
            (self.rules / f"{name}.md").write_bytes(data)
        unmanaged = b"Unmanaged\r\nMarkdown break  \r\n\r\n"
        self.initialize_aggregate_target_bytes(unmanaged)

        self.run_sync()
        first = self.aggregate_bytes()
        copilot = self.home / ".copilot" / "instructions"
        first_copilot = {
            name: (copilot / f"{name}.instructions.md").read_bytes()
            for name in rule_bytes
        }
        self.run_sync()

        self.assertEqual(self.aggregate_bytes(), first)
        self.assertEqual(
            {
                name: (copilot / f"{name}.instructions.md").read_bytes()
                for name in rule_bytes
            },
            first_copilot,
        )
        for relative, data in first.items():
            with self.subTest(target=relative):
                self.assertTrue(data.startswith(unmanaged))
                for rule in rule_bytes.values():
                    self.assertIn(rule, data)
        for name, rule in rule_bytes.items():
            with self.subTest(copilot=name):
                self.assertIn(rule, first_copilot[name])

    def test_copilot_name_is_a_json_compatible_quoted_yaml_scalar(self):
        name = 'bad: name # "quoted" 雪'
        rule = "[Special Filename Rule]\nBody.\n"
        (self.rules / "alpha.md").unlink()
        (self.rules / "beta.md").unlink()
        (self.rules / f"{name}.md").write_text(rule, encoding="utf-8")
        self.initialize_aggregate_targets("")

        self.run_sync()

        target = (
            self.home
            / ".copilot"
            / "instructions"
            / f"{name}.instructions.md"
        )
        frontmatter = target.read_text(encoding="utf-8").split("---", 2)[1]
        fields = dict(
            line.split(": ", 1)
            for line in frontmatter.strip().splitlines()
        )
        self.assertEqual(json.loads(fields["name"]), name)
        self.assertEqual(
            fields,
            {
                "name": json.dumps(name, ensure_ascii=False),
                "description": "Agent rule synced by agent-sync from personal hub.",
                "applyTo": '"**"',
            },
        )

    def test_structural_preflight_fails_closed_without_any_output_write(self):
        self.initialize_aggregate_targets("")
        self.run_sync()
        valid_alpha = (self.rules / "alpha.md").read_text(encoding="utf-8")
        invalid_source = (
            "[Alpha]\n"
            "<!-- agent-sync:begin:alpha -->\n"
            "ambiguous own marker\n"
            "<!-- agent-sync:end:alpha -->\n"
        )
        (self.rules / "alpha.md").write_text(invalid_source, encoding="utf-8")
        before = self.output_snapshot()

        result = self.run_sync(check=False)

        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(
            result.stderr,
            "ERROR: rule synchronization structural preflight failed; "
            "no files changed.\n",
        )
        self.assertEqual(self.output_snapshot(), before)
        source_issues = rule_blocks.source_marker_issues(
            "alpha",
            invalid_source,
        )
        self.assertEqual(
            {issue.kind for issue in source_issues},
            {"source-own-marker"},
        )

        env = os.environ | {
            "HOME": str(self.home),
            "AGENT_HUB_ROOT": str(self.hub),
        }
        verify = subprocess.run(
            ["bash", str(VERIFY_ALL)],
            cwd=self.root,
            env=env,
            text=True,
            capture_output=True,
        )
        self.assertNotEqual(verify.returncode, 0)
        self.assertIn("structural rule error", verify.stdout)
        doctor = subprocess.run(
            ["python3", str(DOCTOR), "--json"],
            cwd=self.root,
            env=env,
            text=True,
            capture_output=True,
            check=True,
        )
        messages = "\n".join(
            finding["message"]
            for finding in json.loads(doctor.stdout)["findings"]
        )
        self.assertIn("Structural synced-rule error", messages)

        (self.rules / "alpha.md").write_text(valid_alpha, encoding="utf-8")
        malformed = {
            "ambiguous-begin": (
                "HEAD\n"
                "<!-- agent-sync:begin:alpha -->\n"
                "<!-- agent-sync:begin:alpha -->\n"
                "<!-- agent-sync:end:alpha -->\n"
            ),
            "unclosed-begin": (
                "HEAD\n<!-- agent-sync:begin:alpha -->\nTAIL\n"
            ),
            "stray-end": "HEAD\n<!-- agent-sync:end:alpha -->\nTAIL\n",
        }
        codex = self.home / ".codex" / "AGENTS.md"
        expected_issue = {
            "ambiguous-begin": "ambiguous-begin",
            "unclosed-begin": "unclosed-begin",
            "stray-end": "stray-end",
        }
        for case, text in malformed.items():
            with self.subTest(case=case):
                codex.write_text(text, encoding="utf-8")
                parsed = rule_blocks.parse_managed_blocks(
                    text,
                    {"alpha", "beta"},
                )
                self.assertEqual(
                    {issue.kind for issue in parsed.issues},
                    {expected_issue[case]},
                )
                before = self.output_snapshot()
                result = self.run_sync(check=False)
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(self.output_snapshot(), before)
                verify = subprocess.run(
                    ["bash", str(VERIFY_ALL)],
                    cwd=self.root,
                    env=env,
                    text=True,
                    capture_output=True,
                )
                self.assertNotEqual(verify.returncode, 0)
                self.assertIn("structural rule error", verify.stdout)
                doctor = subprocess.run(
                    ["python3", str(DOCTOR), "--json"],
                    cwd=self.root,
                    env=env,
                    text=True,
                    capture_output=True,
                    check=True,
                )
                messages = "\n".join(
                    finding["message"]
                    for finding in json.loads(doctor.stdout)["findings"]
                )
                self.assertIn(
                    "Structural synced-rule error in AGENTS.md",
                    messages,
                )

    def test_verify_and_doctor_require_exact_managed_block_content(self):
        self.initialize_aggregate_targets("")
        self.run_sync()
        codex = self.home / ".codex" / "AGENTS.md"
        text = codex.read_text(encoding="utf-8")
        source = self.rule_text["alpha"]
        codex.write_text(
            text.replace(source, f"EXTRA BEFORE\n{source}\nEXTRA AFTER", 1),
            encoding="utf-8",
        )
        env = os.environ | {
            "HOME": str(self.home),
            "AGENT_HUB_ROOT": str(self.hub),
        }

        verify = subprocess.run(
            ["bash", str(VERIFY_ALL)],
            cwd=self.root,
            env=env,
            text=True,
            capture_output=True,
        )
        doctor = subprocess.run(
            ["python3", str(DOCTOR), "--json"],
            cwd=self.root,
            env=env,
            text=True,
            capture_output=True,
            check=True,
        )

        self.assertNotEqual(verify.returncode, 0)
        messages = "\n".join(
            finding["message"]
            for finding in json.loads(doctor.stdout)["findings"]
        )
        self.assertIn("Drifted synced rule in AGENTS.md", messages)

    def test_legacy_cleanup_is_longest_first_and_removes_lf_history(self):
        rule_data = {
            "alpha": b"INNER",
            "beta": b"PREFIX\nINNER\nSUFFIX",
            "delta": b"MIX\r\nA\nB\rC",
            "gamma": b"CRLF\r\nBODY",
        }
        for path in self.rules.glob("*.md"):
            path.unlink()
        for name, data in rule_data.items():
            (self.rules / f"{name}.md").write_bytes(data)
        legacy = (
            b"KEEP\n\n"
            b"PREFIX\nINNER\nSUFFIX\n\n"
            b"MIX\r\nA\nB\rC\n\n"
            b"MIX\nA\nB\nC\n\n"
            b"CRLF\r\nBODY\n\n"
            b"CRLF\nBODY\n"
        )
        self.initialize_aggregate_target_bytes(legacy)

        self.run_sync()
        first = self.aggregate_bytes()
        self.run_sync()

        self.assertEqual(self.aggregate_bytes(), first)
        for relative, data in first.items():
            with self.subTest(target=relative):
                parsed = rule_blocks.parse_managed_blocks(
                    data.decode("utf-8"),
                    set(rule_data),
                )
                unmanaged = data[: parsed.blocks[0].start]
                self.assertEqual(unmanaged, b"KEEP\n\n")
                self.assertEqual(
                    [block.name for block in parsed.blocks],
                    sorted(rule_data),
                )

    def test_empty_rules_are_noop_and_absent_math_keeps_priority_prose(self):
        for path in self.rules.glob("*.md"):
            path.unlink()
        self.initialize_aggregate_target_bytes(b"USER\r\n\r\n")
        copilot = self.home / ".copilot" / "instructions"
        copilot.mkdir(parents=True)
        (copilot / "user.instructions.md").write_bytes(b"USER COPILOT\r\n")
        before = self.output_snapshot()

        self.run_sync()

        self.assertEqual(self.output_snapshot(), before)

        (self.rules / "alpha.md").write_text("[Alpha]\n", encoding="utf-8")
        priority = (
            "> **路由优先级**：数学论文相关请求优先走下方 "
            "[Math Router Rule]，不要先用通用 skill router。"
        )
        self.initialize_aggregate_targets(f"USER\n\n{priority}\n")
        self.run_sync()
        first = self.aggregate_bytes()
        self.run_sync()
        self.assertEqual(self.aggregate_bytes(), first)
        for data in first.values():
            self.assertIn(priority.encode("utf-8"), data)

    def test_lone_cr_sources_and_separators_are_byte_idempotent(self):
        for path in self.rules.glob("*.md"):
            path.unlink()
        rule = b"[Alpha]\rLone CR body\r"
        (self.rules / "alpha.md").write_bytes(rule)
        unmanaged = b"USER\rTEXT\r\r"
        self.initialize_aggregate_target_bytes(unmanaged)

        self.run_sync()
        first = self.aggregate_bytes()
        copilot = (
            self.home
            / ".copilot"
            / "instructions"
            / "alpha.instructions.md"
        )
        first_copilot = copilot.read_bytes()
        self.run_sync()

        self.assertEqual(self.aggregate_bytes(), first)
        self.assertEqual(copilot.read_bytes(), first_copilot)
        self.assertIn(rule, first_copilot)
        for data in first.values():
            self.assertTrue(data.startswith(unmanaged))
            self.assertIn(rule, data)

    def test_transaction_rejects_unwritable_second_aggregate_without_changes(self):
        self.initialize_aggregate_targets("")
        self.run_sync()
        (self.rules / "alpha.md").write_text(
            "[Alpha Rule]\nChanged body.\n",
            encoding="utf-8",
        )
        codex = self.home / ".codex" / "AGENTS.md"
        codex.chmod(0o444)
        before = self.tree_snapshot()

        try:
            result = self.run_sync(check=False)
            after = self.tree_snapshot()
        finally:
            codex.chmod(0o644)

        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(
            result.stderr,
            "ERROR: rule synchronization output transaction failed; "
            "no files changed.\n",
        )
        self.assertEqual(after, before)

    def test_transaction_rejects_late_copilot_path_conflict_without_changes(self):
        self.initialize_aggregate_targets("")
        self.run_sync()
        (self.rules / "alpha.md").write_text(
            "[Alpha Rule]\nChanged body.\n",
            encoding="utf-8",
        )
        beta = (
            self.home
            / ".copilot"
            / "instructions"
            / "beta.instructions.md"
        )
        beta.unlink()
        beta.mkdir()
        before = self.tree_snapshot()

        result = self.run_sync(check=False)

        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(
            result.stderr,
            "ERROR: rule synchronization output transaction failed; "
            "no files changed.\n",
        )
        self.assertEqual(self.tree_snapshot(), before)

    def test_transaction_rolls_back_an_injected_late_replace_failure(self):
        from scripts import rule_transaction

        transaction_root = self.root / "transaction"
        transaction_root.mkdir()
        first = transaction_root / "first.md"
        second = transaction_root / "second.md"
        created = transaction_root / "created.md"
        first.write_bytes(b"first original\n")
        second.write_bytes(b"second original\n")
        first.chmod(0o640)
        second.chmod(0o600)
        before = self.tree_snapshot(transaction_root)
        replacements = 0

        def fail_third_replace(source, destination):
            nonlocal replacements
            replacements += 1
            if replacements == 3:
                raise OSError("injected late replace failure")
            os.replace(source, destination)

        with self.assertRaises(rule_transaction.OutputTransactionError):
            rule_transaction.publish_outputs(
                (
                    (first, b"first replacement\n"),
                    (created, b"new file\n"),
                    (second, b"second replacement\n"),
                ),
                replace=fail_third_replace,
            )

        self.assertEqual(self.tree_snapshot(transaction_root), before)

    def test_legacy_cleanup_reaches_fixed_point_after_boundary_join(self):
        for path in self.rules.glob("*.md"):
            path.unlink()
        rule = "A\n\nA"
        (self.rules / "legacy.md").write_text(rule, encoding="utf-8")
        self.initialize_aggregate_targets("AA\n\nAA")

        self.run_sync()
        first = self.aggregate_bytes()
        self.run_sync()

        self.assertEqual(self.aggregate_bytes(), first)
        for relative, data in first.items():
            with self.subTest(target=relative):
                parsed = rule_blocks.parse_managed_blocks(
                    data.decode("utf-8"),
                    {"legacy"},
                )
                self.assertEqual(len(parsed.blocks), 1)
                self.assertEqual(data[: parsed.blocks[0].start], b"")
                self.assertEqual(data.count(rule.encode("utf-8")), 1)

    def test_short_legacy_rules_accept_separator_length_growth(self):
        cases = (
            ("one-char-delete", "A", "AA", b""),
            ("one-char-growth", "C", "ACA", b"A\n\nA\n\n"),
            ("two-char-equal", "CC", "ACCA", b"A\n\nA\n\n"),
        )
        for label, rule, unmanaged, expected_prefix in cases:
            with self.subTest(label=label):
                for path in self.rules.glob("*.md"):
                    path.unlink()
                (self.rules / "legacy.md").write_text(
                    rule,
                    encoding="utf-8",
                )
                self.initialize_aggregate_targets(unmanaged)

                first_result = self.run_sync(check=False)
                first = self.aggregate_bytes()
                second_result = self.run_sync(check=False)

                self.assertEqual(first_result.returncode, 0, first_result.stderr)
                self.assertEqual(second_result.returncode, 0, second_result.stderr)
                self.assertNotIn("Traceback", first_result.stderr)
                self.assertEqual(self.aggregate_bytes(), first)
                for data in first.values():
                    parsed = rule_blocks.parse_managed_blocks(
                        data.decode("utf-8"),
                        {"legacy"},
                    )
                    self.assertEqual(data[: parsed.blocks[0].start], expected_prefix)
                    self.assertEqual(data.count(rule.encode("utf-8")), 1)

    def test_nested_32kb_legacy_overlap_reduces_in_linear_time(self):
        for path in self.rules.glob("*.md"):
            path.unlink()
        rule = "A\n\nA"
        (self.rules / "legacy.md").write_text(rule, encoding="utf-8")
        nested = "A" * 16384 + "\n\n" + "A" * 16384
        self.initialize_aggregate_targets(nested)

        started = time.monotonic()
        self.run_sync()
        elapsed = time.monotonic() - started
        first = self.aggregate_bytes()
        self.run_sync()

        self.assertLess(elapsed, 5.0)
        self.assertEqual(self.aggregate_bytes(), first)
        for data in first.values():
            parsed = rule_blocks.parse_managed_blocks(
                data.decode("utf-8"),
                {"legacy"},
            )
            self.assertEqual(data[: parsed.blocks[0].start], b"")
            self.assertEqual(data.count(rule.encode("utf-8")), 1)

    def test_legacy_cleanup_removes_8000_and_32000_copies_quickly(self):
        for path in self.rules.glob("*.md"):
            path.unlink()
        legacy_rule = "[Legacy Rule]\nBody"
        (self.rules / "legacy.md").write_text(
            legacy_rule,
            encoding="utf-8",
        )
        for copies in (8000, 32000):
            with self.subTest(copies=copies):
                self.initialize_aggregate_targets(
                    (legacy_rule + "\n\n") * copies + "KEEP\n"
                )
                started = time.monotonic()
                self.run_sync()
                elapsed = time.monotonic() - started

                self.assertLess(elapsed, 6.0)
                for relative, data in self.aggregate_bytes().items():
                    parsed = rule_blocks.parse_managed_blocks(
                        data.decode("utf-8"),
                        {"legacy"},
                    )
                    self.assertEqual(len(parsed.blocks), 1)
                    self.assertEqual(data[: parsed.blocks[0].start], b"KEEP\n\n")
                    self.assertEqual(
                        data.count(legacy_rule.encode("utf-8")),
                        1,
                    )


class RuleTransactionTests(unittest.TestCase):
    def setUp(self):
        self.tempdir = tempfile.TemporaryDirectory()
        self.root = Path(self.tempdir.name)

    def tearDown(self):
        self.tempdir.cleanup()

    def snapshot(self, root=None):
        root = root or self.root
        snapshot = {}
        for path in sorted(root.rglob("*")):
            metadata = path.lstat()
            relative = str(path.relative_to(root))
            mode = stat.S_IMODE(metadata.st_mode)
            if stat.S_ISREG(metadata.st_mode):
                snapshot[relative] = (
                    "file",
                    path.read_bytes(),
                    mode,
                    metadata.st_mtime_ns,
                )
            elif stat.S_ISDIR(metadata.st_mode):
                snapshot[relative] = ("directory", mode)
            else:
                snapshot[relative] = ("other", mode)
        return snapshot

    def transaction_artifacts(self, root=None):
        root = root or self.root
        return sorted(
            path
            for path in root.rglob(".agent-sync-rule-*")
            if path.is_file()
        )

    def make_mixed_outputs(self, root):
        root.mkdir()
        first = root / "first.md"
        second = root / "second.md"
        first.write_bytes(b"first original\n")
        second.write_bytes(b"second original\n")
        first.chmod(0o640)
        second.chmod(0o600)
        os.utime(first, ns=(1_600_000_000_000_000_000,) * 2)
        os.utime(second, ns=(1_610_000_000_000_000_000,) * 2)
        return (
            (first, b"first replacement\n"),
            (root / "created.md", b"created\n"),
            (second, b"second replacement\n"),
            (root / "nested" / "created.md", b"nested created\n"),
        )

    def _assert_backup_open_failure(self, *, after_creation, error_type):
        from scripts import rule_transaction

        target = self.root / "target.md"
        target.write_bytes(b"original\n")
        target.chmod(0o640)
        os.utime(target, ns=(1_600_000_000_000_000_000,) * 2)
        before = self.snapshot()
        real_open = os.open
        injections = 0

        def fail_backup_open(path, *args, **kwargs):
            nonlocal injections
            if str(path).startswith(".agent-sync-rule-backup-"):
                injections += 1
                if after_creation:
                    descriptor = real_open(path, *args, **kwargs)
                    os.close(descriptor)
                raise error_type("injected backup open failure")
            return real_open(path, *args, **kwargs)

        with mock.patch.object(
            rule_transaction.os,
            "open",
            side_effect=fail_backup_open,
        ):
            if error_type is KeyboardInterrupt:
                with self.assertRaises(KeyboardInterrupt):
                    rule_transaction.publish_outputs(
                        ((target, b"replacement\n"),)
                    )
            else:
                with self.assertRaises(
                    rule_transaction.OutputTransactionError
                ) as raised:
                    rule_transaction.publish_outputs(
                        ((target, b"replacement\n"),)
                    )
                self.assertTrue(raised.exception.recovered)

        self.assertEqual(injections, 1)
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(self.transaction_artifacts(), [])

    def test_keyboard_interrupt_at_every_commit_position_restores_everything(self):
        from scripts import rule_transaction

        for fail_at in range(1, 5):
            with self.subTest(fail_at=fail_at):
                transaction_root = self.root / f"interrupt-{fail_at}"
                outputs = self.make_mixed_outputs(transaction_root)
                before = self.snapshot(transaction_root)
                replacements = 0

                def interrupt_commit(source, destination):
                    nonlocal replacements
                    replacements += 1
                    if replacements == fail_at:
                        raise KeyboardInterrupt
                    os.replace(source, destination)

                with self.assertRaises(KeyboardInterrupt):
                    rule_transaction.publish_outputs(
                        outputs,
                        replace=interrupt_commit,
                    )

                self.assertEqual(self.snapshot(transaction_root), before)
                self.assertEqual(self.transaction_artifacts(transaction_root), [])

    def test_interrupt_after_creating_output_directory_removes_it(self):
        from scripts import rule_transaction

        output_parent = self.root / "created-parent"
        target = output_parent / "target.md"
        real_mkdir = Path.mkdir

        def mkdir_then_interrupt(path, *args, **kwargs):
            real_mkdir(path, *args, **kwargs)
            if path == output_parent:
                raise KeyboardInterrupt

        with mock.patch.object(Path, "mkdir", new=mkdir_then_interrupt):
            with self.assertRaises(KeyboardInterrupt):
                rule_transaction.publish_outputs(((target, b"replacement\n"),))

        self.assertFalse(output_parent.exists())
        self.assertEqual(self.transaction_artifacts(), [])

    def test_directory_lstat_error_after_mkdir_uses_provisional_journal(self):
        from scripts import rule_transaction

        output_parent = self.root / "created-parent"
        target = output_parent / "target.md"
        real_lstat = Path.lstat
        injected = False

        def fail_first_post_mkdir_lstat(path):
            nonlocal injected
            if path == output_parent and path.exists() and not injected:
                injected = True
                raise OSError("injected directory lstat failure")
            return real_lstat(path)

        with mock.patch.object(Path, "lstat", new=fail_first_post_mkdir_lstat):
            with self.assertRaises(
                rule_transaction.OutputTransactionError
            ) as raised:
                rule_transaction.publish_outputs(((target, b"replacement\n"),))

        self.assertTrue(raised.exception.recovered)
        self.assertFalse(output_parent.exists())
        self.assertEqual(self.transaction_artifacts(), [])

    def test_backup_timestamp_failure_is_registered_and_cleaned(self):
        from scripts import rule_transaction

        target = self.root / "target.md"
        target.write_bytes(b"original\n")
        before = self.snapshot()

        def fail_utime(_path, *, ns):
            raise OSError(f"injected utime failure: {ns}")

        with self.assertRaises(rule_transaction.OutputTransactionError) as raised:
            rule_transaction.publish_outputs(
                ((target, b"replacement\n"),),
                utime=fail_utime,
            )

        self.assertTrue(raised.exception.recovered)
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(self.transaction_artifacts(), [])

    def test_backup_open_oserror_before_creation_is_recovered(self):
        self._assert_backup_open_failure(
            after_creation=False,
            error_type=OSError,
        )

    def test_backup_open_interrupt_before_creation_is_reraised(self):
        self._assert_backup_open_failure(
            after_creation=False,
            error_type=KeyboardInterrupt,
        )

    def test_backup_open_oserror_after_creation_is_recovered(self):
        self._assert_backup_open_failure(
            after_creation=True,
            error_type=OSError,
        )

    def test_backup_open_interrupt_after_creation_is_reraised(self):
        self._assert_backup_open_failure(
            after_creation=True,
            error_type=KeyboardInterrupt,
        )

    def test_interrupt_during_new_stage_or_backup_registration_leaves_no_artifact(self):
        from scripts import rule_transaction

        cases = (
            ("stage", self.root / "new.md", 2),
            ("backup", self.root / "existing.md", 5),
        )
        for label, target, interrupt_at in cases:
            with self.subTest(label=label):
                if label == "backup":
                    target.write_bytes(b"original\n")
                before = self.snapshot()
                real_fstat = os.fstat
                calls = 0

                def interrupt_fstat(descriptor):
                    nonlocal calls
                    calls += 1
                    if calls == interrupt_at:
                        raise KeyboardInterrupt
                    return real_fstat(descriptor)

                with mock.patch.object(
                    rule_transaction.os,
                    "fstat",
                    side_effect=interrupt_fstat,
                ):
                    with self.assertRaises(KeyboardInterrupt):
                        rule_transaction.publish_outputs(
                            ((target, b"replacement\n"),)
                        )

                self.assertEqual(self.snapshot(), before)
                self.assertEqual(self.transaction_artifacts(), [])

    def test_unremovable_pre_registration_artifact_is_unrecovered(self):
        from scripts import rule_transaction

        target = self.root / "new.md"
        real_fstat = os.fstat
        calls = 0

        def fail_stage_fstat(descriptor):
            nonlocal calls
            calls += 1
            if calls == 2:
                raise OSError("injected stage fstat failure")
            return real_fstat(descriptor)

        def fail_unlink(*_args, **_kwargs):
            raise OSError("injected artifact unlink failure")

        with mock.patch.object(
            rule_transaction.os,
            "fstat",
            side_effect=fail_stage_fstat,
        ), mock.patch.object(
            rule_transaction.os,
            "unlink",
            side_effect=fail_unlink,
        ):
            with self.assertRaises(
                rule_transaction.OutputTransactionError
            ) as raised:
                rule_transaction.publish_outputs(((target, b"replacement\n"),))

        self.assertFalse(raised.exception.recovered)
        self.assertEqual(len(self.transaction_artifacts()), 1)

    def test_each_rollback_operation_failure_preserves_recovery_backup(self):
        from scripts import rule_transaction

        for operation in ("replace", "chmod", "utime"):
            with self.subTest(operation=operation):
                transaction_root = self.root / f"rollback-{operation}"
                transaction_root.mkdir()
                first = transaction_root / "first.md"
                second = transaction_root / "second.md"
                first.write_bytes(b"first original\n")
                second.write_bytes(b"second original\n")
                commits = 0

                def fail_second_commit(source, destination):
                    nonlocal commits
                    commits += 1
                    if commits == 2:
                        raise OSError("injected second commit failure")
                    os.replace(source, destination)

                def fail_rollback_replace(_source, _destination):
                    raise OSError("injected rollback replace failure")

                def fail_rollback_chmod(_path, _mode):
                    raise OSError("injected rollback chmod failure")

                def fail_rollback_utime(_path, *, ns):
                    raise OSError(f"injected rollback utime failure: {ns}")

                kwargs = {
                    "rollback_replace": (
                        fail_rollback_replace if operation == "replace" else None
                    ),
                    "rollback_chmod": (
                        fail_rollback_chmod if operation == "chmod" else None
                    ),
                    "rollback_utime": (
                        fail_rollback_utime if operation == "utime" else None
                    ),
                }
                with self.assertRaises(
                    rule_transaction.OutputTransactionError
                ) as raised:
                    rule_transaction.publish_outputs(
                        (
                            (first, b"first replacement\n"),
                            (second, b"second replacement\n"),
                        ),
                        replace=fail_second_commit,
                        **kwargs,
                    )

                self.assertFalse(raised.exception.recovered)
                backups = self.transaction_artifacts(transaction_root)
                self.assertTrue(
                    any(path.read_bytes() == b"first original\n" for path in backups)
                )

    def test_transaction_rejects_new_copilot_collision_at_snapshot(self):
        from scripts import rule_transaction

        first = self.root / "first.md"
        copilot = self.root / "alpha.instructions.md"
        first.write_bytes(b"Local aggregate rules.\n")
        copilot.write_bytes(b"Local Copilot instructions.\n")
        before = self.snapshot()

        def validate_original(target, original):
            if target == copilot and not rule_blocks.is_generated_copilot_rule("alpha", original):
                raise SystemExit("Copilot filename collision")

        with self.assertRaisesRegex(SystemExit, "Copilot filename collision"):
            rule_transaction.publish_outputs(
                ((first, b"Managed aggregate rules.\n"), (copilot, b"Managed Copilot instructions.\n")),
                validate_original=validate_original,
            )

        self.assertEqual(self.snapshot(), before)

    def test_concurrent_destination_replace_is_not_overwritten(self):
        from scripts import rule_transaction

        first = self.root / "first.md"
        second = self.root / "second.md"
        first.write_bytes(b"first original\n")
        second.write_bytes(b"second original\n")
        commits = 0

        def replace_then_concurrent_write(source, destination):
            nonlocal commits
            commits += 1
            if commits == 2:
                concurrent = self.root / "concurrent.tmp"
                concurrent.write_bytes(b"CONCURRENT\n")
                os.replace(concurrent, first)
                raise OSError("stop after concurrent write")
            os.replace(source, destination)

        with self.assertRaises(rule_transaction.OutputTransactionError) as raised:
            rule_transaction.publish_outputs(
                (
                    (first, b"first replacement\n"),
                    (second, b"second replacement\n"),
                ),
                replace=replace_then_concurrent_write,
            )

        self.assertFalse(raised.exception.recovered)
        self.assertEqual(first.read_bytes(), b"CONCURRENT\n")
        self.assertEqual(second.read_bytes(), b"second original\n")
        self.assertTrue(
            any(
                path.read_bytes() == b"first original\n"
                for path in self.transaction_artifacts()
            )
        )

    def test_parent_path_swap_does_not_publish_into_replacement_directory(self):
        from scripts import rule_transaction

        parent = self.root / "outputs"
        parent.mkdir()
        target = parent / "target.md"
        target.write_bytes(b"original\n")
        moved = self.root / "moved-outputs"

        def swap_parent(_source, _destination):
            parent.rename(moved)
            parent.mkdir()
            (parent / "target.md").write_bytes(b"CONCURRENT\n")
            raise OSError("parent swapped")

        with self.assertRaises(rule_transaction.OutputTransactionError) as raised:
            rule_transaction.publish_outputs(
                ((target, b"replacement\n"),),
                replace=swap_parent,
            )

        self.assertFalse(raised.exception.recovered)
        self.assertEqual((parent / "target.md").read_bytes(), b"CONCURRENT\n")
        self.assertEqual((moved / "target.md").read_bytes(), b"original\n")
        self.assertTrue(
            any(
                path.read_bytes() == b"original\n"
                for path in self.transaction_artifacts(moved)
            )
        )

    def test_existing_hardlink_destination_is_rejected_without_mutation(self):
        from scripts import rule_transaction

        target = self.root / "target.md"
        peer = self.root / "peer.md"
        target.write_bytes(b"original\n")
        os.link(target, peer)
        before = self.snapshot()

        with self.assertRaises(rule_transaction.OutputTransactionError) as raised:
            rule_transaction.publish_outputs(((target, b"replacement\n"),))

        self.assertTrue(raised.exception.recovered)
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(target.stat().st_ino, peer.stat().st_ino)

    def test_cli_reports_manual_recovery_for_incomplete_rollback(self):
        script_dir = self.root / "scripts"
        script_dir.mkdir()
        for name in ("sync-rules.sh", "lib.sh", "rule_blocks.py"):
            shutil.copy2(REPO / "scripts" / name, script_dir / name)
        (script_dir / "rule_transaction.py").write_text(
            "class OutputTransactionError(RuntimeError):\n"
            "    def __init__(self, *, recovered):\n"
            "        self.recovered = recovered\n"
            "\n"
            "def publish_outputs(outputs, *, validate_original=None):\n"
            "    list(outputs)\n"
            "    raise OutputTransactionError(recovered=False)\n",
            encoding="utf-8",
        )
        hub = self.root / "hub"
        rules = hub / "rules"
        rules.mkdir(parents=True)
        (rules / "alpha.md").write_text("[Alpha]\n", encoding="utf-8")
        home = self.root / "home"
        for relative in AGGREGATE_TARGETS:
            target = home / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text("USER\n", encoding="utf-8")

        result = subprocess.run(
            ["bash", str(script_dir / "sync-rules.sh")],
            cwd=self.root,
            env=os.environ
            | {
                "HOME": str(home),
                "AGENT_HUB_ROOT": str(hub),
            },
            text=True,
            capture_output=True,
        )

        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(
            result.stderr,
            "ERROR: rule synchronization output transaction failed; "
            "manual recovery required.\n",
        )


class TieredRulesCompilerTests(unittest.TestCase):
    def setUp(self):
        self.tempdir = tempfile.TemporaryDirectory()
        self.root = Path(self.tempdir.name)
        self.home = self.root / "home"
        self.hub = self.root / "hub"
        self.rules = self.hub / "rules"
        self.rules.mkdir(parents=True)
        (self.hub / "manifest.yaml").write_text("skills: []\n", encoding="utf-8")
        (self.hub / "mcp").mkdir()
        (self.hub / "mcp" / "shared-servers.json").write_text(
            '{"mcpServers": {}}\n', encoding="utf-8"
        )
        self.env = os.environ | {
            "HOME": str(self.home),
            "AGENT_HUB_ROOT": str(self.hub),
        }

    def tearDown(self):
        self.tempdir.cleanup()

    def init_targets(self, user_header="# User manual notes\nKeep untouched.\n"):
        for relative in AGGREGATE_TARGETS:
            target = self.home / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(user_header, encoding="utf-8")

    def run_sync(self, *args, check=True):
        return subprocess.run(
            ["bash", str(SYNC_RULES), *args],
            cwd=self.root,
            env=self.env,
            text=True,
            capture_output=True,
            check=check,
        )

    def run_verify(self):
        return subprocess.run(
            ["bash", str(VERIFY_ALL)],
            cwd=self.root,
            env=self.env,
            text=True,
            capture_output=True,
        )

    def run_doctor_messages(self):
        doctor = subprocess.run(
            ["python3", str(DOCTOR), "--json"],
            cwd=self.root,
            env=self.env,
            text=True,
            capture_output=True,
            check=True,
        )
        return "\n".join(
            finding["message"]
            for finding in json.loads(doctor.stdout)["findings"]
        )

    def test_core_and_domain_rules_compile_per_target_and_preserve_manual_text(self):
        (self.rules / "core-plain.md").write_text(
            "[Core Plain Rule]\nAlways inline without frontmatter.\n",
            encoding="utf-8",
        )
        (self.rules / "core-explicit.md").write_text(
            "---\n"
            "tier: core\n"
            "trigger: always_on\n"
            'description: "Explicit core rule."\n'
            "---\n\n"
            "[Core Explicit Rule]\nCore body only.\n",
            encoding="utf-8",
        )
        (self.rules / "domain-ops.md").write_text(
            "---\n"
            "tier: domain\n"
            'description: "Load when running remote maintenance or release checks."\n'
            'stub: "Never bypass approval gates before release."\n'
            "---\n\n"
            "[Domain Ops Rule]\nLong domain handbook body.\n",
            encoding="utf-8",
        )
        self.init_targets("# Personal Header\nDo not delete.\n")

        self.run_sync()

        # Claude & Codex: core inline, domain offloaded to domain-rules-index, manual text preserved
        for relative in (".claude/CLAUDE.md", ".codex/AGENTS.md"):
            content = (self.home / relative).read_text(encoding="utf-8")
            self.assertIn("# Personal Header\nDo not delete.\n", content)
            self.assertIn("<!-- agent-sync:begin:core-plain -->", content)
            self.assertIn("<!-- agent-sync:begin:core-explicit -->", content)
            self.assertNotIn("tier: core", content)
            self.assertNotIn("<!-- agent-sync:begin:domain-ops -->", content)
            self.assertNotIn("Long domain handbook body.", content)
            self.assertIn("<!-- agent-sync:begin:domain-rules-index -->", content)
            self.assertIn("domain-ops", content)
            self.assertIn("Never bypass approval gates before release.", content)
            self.assertIn("domain-ops.md", content)

        # Antigravity: modular files with native always_on vs model_decision headers
        gemini_dir = self.home / ".gemini" / "config" / "rules"
        plain_mod = (gemini_dir / "agent-sync-core-plain.md").read_text(encoding="utf-8")
        explicit_mod = (gemini_dir / "agent-sync-core-explicit.md").read_text(encoding="utf-8")
        domain_mod = (gemini_dir / "agent-sync-domain-ops.md").read_text(encoding="utf-8")
        self.assertTrue(plain_mod.startswith(rule_blocks.ANTIGRAVITY_RULE_HEADER))
        self.assertTrue(explicit_mod.startswith("---\ntrigger: always_on\ndescription: \"Explicit core rule.\"\n---\n"))
        self.assertTrue(
            domain_mod.startswith(
                "---\ntrigger: model_decision\n"
                'description: "Load when running remote maintenance or release checks. | Never bypass approval gates before release."\n'
                "---\n\n<!-- agent-sync:generated:antigravity-global-rule -->\n\n"
            )
        )
        self.assertIn("Long domain handbook body.", domain_mod)
        self.assertNotIn("tier: domain", domain_mod)
        self.assertEqual(
            (self.home / ".gemini" / "GEMINI.md").read_text(encoding="utf-8"),
            "# Personal Header\nDo not delete.\n",
        )

        # Copilot: strips frontmatter from body cleanly
        copilot_domain = (
            self.home / ".copilot" / "instructions" / "domain-ops.instructions.md"
        ).read_text(encoding="utf-8")
        self.assertIn("[Domain Ops Rule]", copilot_domain)
        self.assertNotIn("tier: domain", copilot_domain)

        # Verify & doctor both pass cleanly
        verify = self.run_verify()
        self.assertEqual(verify.returncode, 0, verify.stdout + verify.stderr)
        self.assertIn("[context budget]", verify.stdout)
        self.assertIn("within 12288 B budget", verify.stdout)
        messages = self.run_doctor_messages()
        self.assertNotIn("synced rule", messages)
        self.assertNotIn("synced-rule", messages)

        # Idempotent on second sync
        before = {
            rel: (self.home / rel).read_bytes()
            for rel in AGGREGATE_TARGETS
        }
        self.run_sync()
        after = {
            rel: (self.home / rel).read_bytes()
            for rel in AGGREGATE_TARGETS
        }
        self.assertEqual(before, after)

    def test_migrating_inline_rule_to_domain_removes_old_inline_block(self):
        (self.rules / "alpha.md").write_text("[Alpha]\nCore body.\n", encoding="utf-8")
        (self.rules / "beta.md").write_text("[Beta]\nBig handbook.\n", encoding="utf-8")
        self.init_targets("# Manual\n")
        self.run_sync()
        self.assertIn(
            "<!-- agent-sync:begin:beta -->",
            (self.home / ".codex" / "AGENTS.md").read_text(encoding="utf-8"),
        )

        # Promote beta to domain tier
        (self.rules / "beta.md").write_text(
            "---\ntier: domain\ndescription: \"Use for beta tasks.\"\n---\n\n[Beta]\nBig handbook.\n",
            encoding="utf-8",
        )
        self.run_sync()

        for relative in (".claude/CLAUDE.md", ".codex/AGENTS.md"):
            content = (self.home / relative).read_text(encoding="utf-8")
            self.assertIn("# Manual\n", content)
            self.assertIn("<!-- agent-sync:begin:alpha -->", content)
            self.assertNotIn("<!-- agent-sync:begin:beta -->", content)
            self.assertNotIn("Big handbook.", content)
            self.assertIn("<!-- agent-sync:begin:domain-rules-index -->", content)

        verify = self.run_verify()
        self.assertEqual(verify.returncode, 0, verify.stdout + verify.stderr)

    def test_antigravity_model_decision_embeds_stub_and_validates_drift(self):
        (self.rules / "domain-with-stub.md").write_text(
            "---\n"
            "tier: domain\n"
            'description: "Load for deployment reviews."\n'
            'stub: "Never skip staged canary checks."\n'
            "---\n\n"
            "[Domain With Stub]\nDetailed checklist.\n",
            encoding="utf-8",
        )
        (self.rules / "domain-no-stub.md").write_text(
            "---\n"
            "tier: domain\n"
            'description: "Load for style questions."\n'
            "---\n\n"
            "[Domain No Stub]\nStyle details.\n",
            encoding="utf-8",
        )
        (self.rules / "core-with-stub.md").write_text(
            "---\n"
            "tier: core\n"
            "trigger: always_on\n"
            'description: "Always loaded core rule."\n'
            'stub: "Should not duplicate into always_on header."\n'
            "---\n\n"
            "[Core With Stub]\nCore body.\n",
            encoding="utf-8",
        )
        self.init_targets("")
        self.run_sync()

        gemini_dir = self.home / ".gemini" / "config" / "rules"
        with_stub = (gemini_dir / "agent-sync-domain-with-stub.md").read_text(encoding="utf-8")
        no_stub = (gemini_dir / "agent-sync-domain-no-stub.md").read_text(encoding="utf-8")
        core_stub = (gemini_dir / "agent-sync-core-with-stub.md").read_text(encoding="utf-8")

        self.assertTrue(
            with_stub.startswith(
                "---\ntrigger: model_decision\n"
                'description: "Load for deployment reviews. | Never skip staged canary checks."\n'
                "---\n\n<!-- agent-sync:generated:antigravity-global-rule -->\n\n"
            )
        )
        self.assertTrue(
            no_stub.startswith(
                "---\ntrigger: model_decision\n"
                'description: "Load for style questions."\n'
                "---\n\n<!-- agent-sync:generated:antigravity-global-rule -->\n\n"
            )
        )
        self.assertNotIn(" | ", no_stub.splitlines()[2])
        self.assertTrue(
            core_stub.startswith(
                "---\ntrigger: always_on\n"
                'description: "Always loaded core rule."\n'
                "---\n\n<!-- agent-sync:generated:antigravity-global-rule -->\n\n"
            )
        )

        verify = self.run_verify()
        self.assertEqual(verify.returncode, 0, verify.stdout + verify.stderr)
        self.assertNotIn("synced rule", self.run_doctor_messages())

        # Stripping the embedded stub from the generated Antigravity header is flagged as drift.
        mod = gemini_dir / "agent-sync-domain-with-stub.md"
        mod.write_text(
            with_stub.replace(" | Never skip staged canary checks.", "", 1),
            encoding="utf-8",
        )
        verify = self.run_verify()
        self.assertNotEqual(verify.returncode, 0)
        self.assertIn(
            "Drifted synced rule in GEMINI.md: domain-with-stub.md",
            self.run_doctor_messages(),
        )

    def test_verify_and_doctor_detect_drifted_antigravity_trigger_header(self):
        (self.rules / "domain-ops.md").write_text(
            "---\ntier: domain\ndescription: \"Ops only.\"\n---\n\n[Ops]\nBody.\n",
            encoding="utf-8",
        )
        self.init_targets("")
        self.run_sync()

        # Tamper Antigravity header back to always_on
        mod = self.home / ".gemini" / "config" / "rules" / "agent-sync-domain-ops.md"
        mod.write_text(
            mod.read_text(encoding="utf-8").replace("trigger: model_decision", "trigger: always_on", 1),
            encoding="utf-8",
        )
        verify = self.run_verify()
        self.assertNotEqual(verify.returncode, 0)
        messages = self.run_doctor_messages()
        self.assertIn("Drifted synced rule in GEMINI.md: domain-ops.md", messages)

    def test_verify_warns_on_core_budget_and_live_retired_mcp(self):
        (self.rules / "heavy-core.md").write_text(
            "[Heavy Core]\n" + ("A" * 13000) + "\n",
            encoding="utf-8",
        )
        (self.hub / "mcp" / "retired-servers.json").write_text(
            json.dumps({"retiredServers": ["legacy-mcp"]}),
            encoding="utf-8",
        )
        claude_json = self.home / ".claude.json"
        claude_json.parent.mkdir(parents=True, exist_ok=True)
        claude_json.write_text(
            json.dumps({"mcpServers": {"legacy-mcp": {"command": "/bin/echo"}}}),
            encoding="utf-8",
        )
        self.init_targets("")
        self.run_sync()

        verify = self.run_verify()
        self.assertEqual(verify.returncode, 0, verify.stdout + verify.stderr)
        self.assertIn("exceed 12288 B budget", verify.stdout)
        self.assertIn("live retired MCP(s): legacy-mcp", verify.stdout)

    def test_invalid_frontmatter_fails_preflight_without_mutation(self):
        (self.rules / "bad.md").write_text(
            "---\ntier: invalid-tier\n---\n\n[Bad]\n",
            encoding="utf-8",
        )
        self.init_targets("# Keep me\n")
        before = (self.home / ".codex" / "AGENTS.md").read_bytes()

        result = self.run_sync(check=False)

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("preflight failed", result.stderr)
        self.assertEqual((self.home / ".codex" / "AGENTS.md").read_bytes(), before)


if __name__ == "__main__":
    unittest.main()
