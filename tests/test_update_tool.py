import os
import shutil
import subprocess
import tempfile
import time
import unittest
from pathlib import Path


SOURCE_REPO = Path(__file__).resolve().parents[1]


class UpdateToolTests(unittest.TestCase):
    def setUp(self):
        self.tempdir = tempfile.TemporaryDirectory()
        self.root = Path(self.tempdir.name)
        self.seed = self.root / "seed"
        self.origin = self.root / "origin.git"
        self.tool = self.root / "tool"
        self.home = self.root / "home"
        self.home.mkdir()
        self.hub = self.root / "hub"
        self.cache = self.root / "cache"
        self.last_check = self.cache / "agent-sync" / "last-update-check"

        shutil.copytree(
            SOURCE_REPO,
            self.seed,
            ignore=shutil.ignore_patterns(".git", "__pycache__"),
        )
        self.git("-C", self.seed, "init", "-b", "main")
        self.git("-C", self.seed, "add", ".")
        self.git(
            "-C",
            self.seed,
            "-c",
            "user.name=Agent Sync Test",
            "-c",
            "user.email=agent-sync-test@example.invalid",
            "commit",
            "-m",
            "seed",
        )
        self.git("init", "--bare", self.origin)
        self.git("-C", self.origin, "symbolic-ref", "HEAD", "refs/heads/main")
        self.git("-C", self.seed, "remote", "add", "origin", str(self.origin))
        self.git("-C", self.seed, "push", "-u", "origin", "main")
        self.git("clone", str(self.origin), self.tool)

    def tearDown(self):
        self.tempdir.cleanup()

    def git(self, *args):
        return subprocess.run(
            ["git", *map(str, args)],
            text=True,
            capture_output=True,
            check=True,
        )

    def run_update(self, *args):
        return self.run_tool("update", *args)

    def run_tool(self, *args):
        env = os.environ | {
            "HOME": str(self.home),
            "AGENT_HUB_ROOT": str(self.hub),
            "XDG_CACHE_HOME": str(self.cache),
            "GIT_ALLOW_PROTOCOL": "file",
        }
        return subprocess.run(
            [str(self.tool / "bin" / "agent-sync"), *args],
            cwd=self.tool,
            env=env,
            text=True,
            capture_output=True,
        )

    def commit_file(self, worktree, filename, content):
        (worktree / filename).write_text(content, encoding="utf-8")
        self.git("-C", worktree, "add", filename)
        self.git(
            "-C",
            worktree,
            "-c",
            "user.name=Agent Sync Test",
            "-c",
            "user.email=agent-sync-test@example.invalid",
            "commit",
            "-m",
            filename,
        )
        return self.git("-C", worktree, "rev-parse", "HEAD").stdout.strip()

    def test_update_without_options_runs_on_up_to_date_repo(self):
        result = self.run_update()

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Already up to date.", result.stdout)

    def test_update_check_treats_local_ahead_as_up_to_date(self):
        self.commit_file(self.tool, "local-policy.txt", "local policy\n")

        result = self.run_update("--check")

        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("Everything up to date.", result.stdout)
        self.assertNotIn("update available:", result.stdout)

    def test_failed_fetch_never_reports_success_or_starts_sync(self):
        self.git("-C", self.tool, "remote", "set-url", "origin", self.root / "missing.git")
        self.hub.mkdir()
        (self.hub / "manifest.yaml").write_text("skills:\n", encoding="utf-8")
        (self.tool / "scripts" / "sync-skills.sh").write_text(
            'printf "unexpected sync\n"\nexit 98\n', encoding="utf-8"
        )

        for option in ("--check", "--sync"):
            with self.subTest(option=option):
                result = self.run_update(option)
                self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
                self.assertIn("fetch failed", result.stderr)
                self.assertNotIn("up to date.", result.stdout)
                self.assertNotIn("Update complete.", result.stdout)
                self.assertNotIn("unexpected sync", result.stdout)
                self.assertFalse(self.last_check.exists())

    def test_all_respects_the_daily_automatic_update_check(self):
        self.git("-C", self.tool, "remote", "set-url", "origin", self.root / "missing.git")
        self.hub.mkdir()
        (self.hub / "manifest.yaml").write_text(
            "skills: []\nauto_update_check: true\n", encoding="utf-8"
        )
        (self.hub / "mcp").mkdir()
        (self.hub / "mcp" / "shared-servers.json").write_text('{"mcpServers": {}}\n')
        (self.tool / "scripts" / "sync-skills.sh").write_text("exit 73\n", encoding="utf-8")
        self.last_check.parent.mkdir(parents=True)
        recent = f"{int(time.time())}\n"
        self.last_check.write_text(recent, encoding="utf-8")

        result = self.run_tool("all")
        self.assertEqual(result.returncode, 73, result.stdout + result.stderr)
        self.assertNotIn("automatic update failed", result.stderr)
        self.assertEqual(self.last_check.read_text(), recent)

        self.last_check.write_text("not a timestamp\n", encoding="utf-8")
        result = self.run_tool("all")
        self.assertEqual(result.returncode, 73, result.stdout + result.stderr)
        self.assertIn("automatic update failed", result.stderr)

    def test_diverged_branch_does_not_report_an_update(self):
        local_commit = self.commit_file(self.tool, "local.txt", "local\n")
        self.commit_file(self.seed, "upstream.txt", "upstream\n")
        self.git("-C", self.seed, "push", "origin", "main")
        local_file = self.tool / "local.txt"
        local_file.write_text("pending local change\n", encoding="utf-8")

        for option in ("--check", "--force"):
            with self.subTest(option=option):
                result = self.run_update(option)
                self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
                self.assertIn("cannot fast-forward", result.stderr)
                self.assertNotIn("update available:", result.stdout)
                self.assertNotIn("updated to", result.stdout)
                self.assertNotIn("Update complete.", result.stdout)
                self.assertFalse(self.last_check.exists())

        self.assertEqual(self.git("-C", self.tool, "rev-parse", "HEAD").stdout.strip(), local_commit)
        self.assertEqual(self.git("-C", self.tool, "stash", "list").stdout, "")
        self.assertEqual(local_file.read_text(encoding="utf-8"), "pending local change\n")

    def test_blocked_fast_forward_does_not_report_an_update(self):
        previous_commit = self.git("-C", self.tool, "rev-parse", "HEAD").stdout.strip()
        self.commit_file(self.seed, "upstream.txt", "upstream\n")
        self.git("-C", self.seed, "push", "origin", "main")
        local_file = self.tool / "upstream.txt"
        local_file.write_text("untracked local file\n", encoding="utf-8")

        result = self.run_update()
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn("untracked working tree files", result.stderr)
        self.assertNotIn("updated to", result.stdout)
        self.assertNotIn("Update complete.", result.stdout)
        self.assertEqual(self.git("-C", self.tool, "rev-parse", "HEAD").stdout.strip(), previous_commit)
        self.assertEqual(local_file.read_text(encoding="utf-8"), "untracked local file\n")
        self.assertFalse(self.last_check.exists())

    def test_update_merges_the_checked_upstream_commit(self):
        self.git("-C", self.seed, "switch", "-c", "release")
        self.git("-C", self.seed, "push", "origin", "release")
        self.git("-C", self.tool, "remote", "add", "release-source", self.origin)
        self.git("-C", self.tool, "fetch", "release-source")
        self.git("-C", self.tool, "branch", "--set-upstream-to=release-source/release", "main")
        release_commit = self.commit_file(self.seed, "release.txt", "release\n")
        self.git("-C", self.seed, "push", "origin", "release")
        self.git("-C", self.seed, "switch", "main")
        self.commit_file(self.seed, "main.txt", "main\n")
        self.git("-C", self.seed, "push", "origin", "main")
        previous_commit = self.git("-C", self.tool, "rev-parse", "HEAD").stdout.strip()

        check = self.run_update("--check")
        self.assertEqual(check.returncode, 2, check.stdout + check.stderr)
        self.assertIn("Updates available.", check.stdout)
        self.assertIn("release.txt", check.stdout)
        self.assertEqual(self.git("-C", self.tool, "rev-parse", "HEAD").stdout.strip(), previous_commit)
        self.assertTrue(self.last_check.is_file())

        result = self.run_update()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("Update complete.", result.stdout)
        self.assertEqual(self.git("-C", self.tool, "rev-parse", "HEAD").stdout.strip(), release_commit)

    def test_update_hub_refuses_to_use_a_parent_repository(self):
        self.hub = self.seed / "nested-hub"
        self.hub.mkdir()
        (self.hub / "manifest.yaml").write_text("skills:\n", encoding="utf-8")

        result = self.run_update("--check", "--hub")

        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn("personal hub is not the root of its git worktree", result.stderr)
        self.assertNotIn("Everything up to date.", result.stdout)
        self.assertFalse(self.last_check.exists())


if __name__ == "__main__":
    unittest.main()
