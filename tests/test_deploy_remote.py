import os
import pty
import signal
import subprocess
import tempfile
import unittest
from pathlib import Path


REPO = Path(__file__).resolve().parents[1]
DEPLOY = REPO / "scripts" / "deploy-remote.sh"
ENTRYPOINT = REPO / "bin" / "agent-sync"


class DeployRemoteTests(unittest.TestCase):
    def setUp(self):
        self.tempdir = tempfile.TemporaryDirectory()
        root = Path(self.tempdir.name)
        self.tool = root / "tool"
        self.hub = root / "hub"
        self.remote_root = root / "remote"
        self.remote_tool = self.remote_root / ".local/share/agent-sync"
        self.remote_hub = self.remote_root / ".config/agent-hub"
        self.backup = self.remote_root / ".local/state/agent-sync/remote-backups/fixture"
        self.log = root / "ssh.log"
        self.activation_log = root / "activation.sh"
        self.ssh = root / "fake-ssh"
        self.ssh.write_text(
            "#!/bin/sh\n"
            'printf "CALL\\n" >> "$SSH_LOG"\n'
            'case "$*" in\n'
            '  *"tar -xf -"*) printf "ARCHIVE\\n" >> "$SSH_LOG"; cat >/dev/null ;;\n'
            '  *"bash -s"*) printf "ACTIVATE\\n" >> "$SSH_LOG"; '
            'cat > "$SSH_ACTIVATION_LOG"; exit 0 ;;\n'
            "esac\n"
            'printf "remote preflight ok\\n"\n',
            encoding="utf-8",
        )
        self.ssh.chmod(0o755)
        for repo, filename in (
            (self.tool, "VERSION"),
            (self.hub, "manifest.yaml"),
        ):
            repo.mkdir()
            (repo / filename).write_text("test\n", encoding="utf-8")
            subprocess.run(["git", "init", "-q", "-b", "main"], cwd=repo, check=True)
            subprocess.run(["git", "add", filename], cwd=repo, check=True)
            subprocess.run(
                [
                    "git",
                    "-c",
                    "user.name=Agent Sync Test",
                    "-c",
                    "user.email=test@example.invalid",
                    "commit",
                    "-qm",
                    "init",
                ],
                cwd=repo,
                check=True,
            )
        self.env = os.environ | {
            "AGENT_SYNC_HOME": str(self.tool),
            "AGENT_HUB_ROOT": str(self.hub),
            "AGENT_SYNC_SSH_BIN": str(self.ssh),
            "SSH_LOG": str(self.log),
            "SSH_ACTIVATION_LOG": str(self.activation_log),
        }

    def tearDown(self):
        self.tempdir.cleanup()

    def run_deploy(self, *args):
        return subprocess.run(
            ["bash", str(DEPLOY), *args],
            env=self.env,
            text=True,
            capture_output=True,
        )

    def run_activation_with_move_failure(self, source, destination):
        deploy = self.run_deploy("mac-mini", "--apply")
        self.assertEqual(deploy.returncode, 0, deploy.stderr)

        for path in (self.remote_tool, self.remote_hub):
            path.mkdir(parents=True)
            (path / "original").touch()
        stage = self.remote_root / "stage"
        (stage / "tool" / "bin").mkdir(parents=True)
        (stage / "hub").mkdir()
        staged_entrypoint = stage / "tool" / "bin" / "agent-sync"
        staged_entrypoint.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
        staged_entrypoint.chmod(0o755)
        (stage / "hub" / "manifest.yaml").touch()

        activation = self.activation_log.read_text(encoding="utf-8")
        activation = activation.replace("$HOME/", "$AGENT_SYNC_TEST_REMOTE_ROOT/")
        activation = activation.replace("/bin/zsh -lic", "/bin/false")
        fail_move = """
mv() {
    if [ "$1" = "$AGENT_SYNC_TEST_MOVE_SOURCE" ] && [ "$2" = "$AGENT_SYNC_TEST_MOVE_DEST" ]; then
        printf "Fixture refused move to %s\n" "$2" >&2
        return 1
    fi
    command mv "$@"
}
"""
        env = self.env | {
            "AGENT_SYNC_TEST_REMOTE_ROOT": str(self.remote_root),
            "AGENT_SYNC_TEST_MOVE_SOURCE": str(source),
            "AGENT_SYNC_TEST_MOVE_DEST": str(destination),
            "AGENT_SYNC_REMOTE_STAGE": str(stage),
            "AGENT_SYNC_REMOTE_RUN": "fixture",
            "AGENT_SYNC_TOOL_SHA": "fixture-tool",
            "AGENT_SYNC_HUB_SHA": "fixture-hub",
        }
        return subprocess.run(
            ["bash", "-c", fail_move + activation],
            env=env,
            text=True,
            capture_output=True,
        )

    def test_default_is_read_only_preflight(self):
        result = self.run_deploy("mac-mini")

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Preflight only", result.stdout)
        calls = self.log.read_text(encoding="utf-8").splitlines()
        self.assertEqual(calls.count("CALL"), 1)
        self.assertNotIn("ARCHIVE", calls)

    def test_default_preflight_does_not_wait_for_interactive_stdin(self):
        master, slave = pty.openpty()
        process = subprocess.Popen(
            ["bash", str(DEPLOY), "mac-mini"],
            env=self.env,
            stdin=slave,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            start_new_session=True,
        )
        os.close(slave)
        try:
            try:
                stdout, stderr = process.communicate(timeout=5)
            except subprocess.TimeoutExpired:
                os.killpg(process.pid, signal.SIGKILL)
                process.communicate()
                self.fail("read-only preflight waited for interactive stdin")
        finally:
            os.close(master)

        self.assertEqual(process.returncode, 0, stderr)
        self.assertIn("Preflight only", stdout)

    def test_apply_streams_committed_archives_and_activation_script(self):
        result = self.run_deploy("mac-mini", "--apply")

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Remote deployment completed", result.stdout)
        calls = self.log.read_text(encoding="utf-8").splitlines()
        self.assertEqual(calls.count("CALL"), 3)
        self.assertEqual(calls.count("ARCHIVE"), 2)
        self.assertEqual(calls.count("ACTIVATE"), 1)
        self.assertIn(
            "/bin/zsh -lic",
            self.activation_log.read_text(encoding="utf-8"),
        )

    def test_apply_rolls_back_only_on_structural_sync_failure(self):
        result = self.run_deploy("mac-mini", "--apply")

        self.assertEqual(result.returncode, 0, result.stderr)
        activation = self.activation_log.read_text(encoding="utf-8")
        self.assertIn('"$tool/bin/agent-sync" sync', activation)
        self.assertNotIn('"$tool/bin/agent-sync" all', activation)
        self.assertIn('doctor --runtime\' || true', activation)

    def test_failed_hub_backup_keeps_the_original_hub_and_restores_the_tool(self):
        result = self.run_activation_with_move_failure(self.remote_hub, self.backup / "hub")

        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn("Fixture refused move", result.stderr)
        self.assertIn("previous snapshots restored", result.stderr)
        self.assertTrue((self.remote_tool / "original").is_file())
        self.assertTrue((self.remote_hub / "original").is_file())
        self.assertFalse((self.backup / "failed-hub").exists())

    def test_hub_rollback_continues_after_tool_restore_fails(self):
        result = self.run_activation_with_move_failure(self.backup / "tool", self.remote_tool)

        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn("Fixture refused move", result.stderr)
        self.assertIn("rollback was incomplete", result.stderr)
        self.assertNotIn("previous snapshots restored", result.stderr)
        self.assertTrue((self.backup / "tool" / "original").is_file())
        self.assertTrue((self.remote_hub / "original").is_file())
        self.assertTrue((self.backup / "failed-hub" / "manifest.yaml").is_file())

    def test_apply_refuses_dirty_source_before_ssh_mutation(self):
        (self.hub / "manifest.yaml").write_text("dirty\n", encoding="utf-8")

        result = self.run_deploy("mac-mini", "--apply")

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("uncommitted changes", result.stderr)
        self.assertFalse(self.log.exists())

    def test_entrypoint_dispatches_deploy(self):
        result = subprocess.run(
            [str(ENTRYPOINT), "deploy", "bad host"],
            env=self.env,
            text=True,
            capture_output=True,
        )

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Invalid SSH host", result.stderr)


if __name__ == "__main__":
    unittest.main()
