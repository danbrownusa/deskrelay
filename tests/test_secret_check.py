"""scripts/secret_check.py against throwaway repos seeded with a made-up secret.

Run from the repo root:  ~/deskrelay-venv/bin/python -m unittest discover -s tests
"""

from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
SECRET = "made-up-secret-value-0123456789"  # not a real credential
MODEL_ID = "provider/some-long-model-id"  # a non-secret setting, 12+ characters
CHECKPOINT_REF = "refs/entire/checkpoints/ab/TESTCHECKPOINT"


class SecretCheckTests(unittest.TestCase):
    def setUp(self) -> None:
        self.repo = Path(tempfile.mkdtemp(prefix="deskrelay-secret-check-"))
        self.addCleanup(shutil.rmtree, self.repo, ignore_errors=True)
        for relative in ("scripts/secret_check.py", "deskrelay/config.py", "deskrelay/__init__.py"):
            target = self.repo / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(REPO_ROOT / relative, target)
        (self.repo / ".gitignore").write_text(".env\nlogs/\n")
        (self.repo / ".env").write_text(f"SOME_API_KEY={SECRET}\nEMBEDDING_MODEL={MODEL_ID}\n")
        (self.repo / "README.md").write_text(f"The embedding model is {MODEL_ID}.\n")
        self.git("init", "-q")
        self.commit("initial")

    def git(self, *args: str, stdin: bytes | None = None) -> str:
        command = ["git", "-C", str(self.repo), "-c", "user.name=t", "-c", "user.email=t@t.invalid"]
        result = subprocess.run([*command, *args], input=stdin, capture_output=True, check=True)
        return result.stdout.decode().strip()

    def commit(self, message: str) -> None:
        self.git("add", "-A")
        self.git("commit", "-q", "-m", message)

    def check(self) -> tuple[int, str, str]:
        result = subprocess.run(
            [sys.executable, str(self.repo / "scripts" / "secret_check.py")],
            capture_output=True,
            text=True,
        )
        self.assertNotIn(SECRET, result.stdout + result.stderr, "the check printed the secret")
        return result.returncode, result.stdout, result.stderr

    def test_clean_repo_and_non_secret_settings_do_not_trip_it(self) -> None:
        self.assertEqual(self.check(), (0, "CLEAN\n", ""))

    def test_secret_in_an_ignored_working_tree_file(self) -> None:
        (self.repo / "logs").mkdir()
        (self.repo / "logs" / "run.log").write_text(f"request failed: key={SECRET}\n")
        self.assertEqual(self.check(), (1, "LEAK\n", "working tree: logs/run.log\n"))

    def test_secret_removed_from_the_tree_but_still_in_history(self) -> None:
        (self.repo / "notes.txt").write_text(f"token {SECRET}\n")
        self.commit("add notes")
        (self.repo / "notes.txt").unlink()
        self.commit("remove notes")
        self.assertEqual(self.check(), (1, "LEAK\n", "git history: notes.txt\n"))

    def test_secret_in_an_entire_checkpoint_ref(self) -> None:
        blob = self.git("hash-object", "-w", "--stdin", stdin=f'{{"text": "{SECRET}"}}\n'.encode())
        tree = self.git("mktree", stdin=f"100644 blob {blob}\tfull.jsonl\n".encode())
        self.git("update-ref", CHECKPOINT_REF, self.git("commit-tree", tree, "-m", "Checkpoint"))
        code, out, err = self.check()
        self.assertEqual((code, out), (1, "LEAK\n"))
        self.assertIn(f"entire checkpoint: {CHECKPOINT_REF}:full.jsonl\n", err)

    def test_without_secrets_to_look_for_nothing_is_called_clean(self) -> None:
        (self.repo / ".env").unlink()
        code, out, err = self.check()
        self.assertEqual((code, out), (2, ""))
        self.assertIn("nothing was checked", err)


if __name__ == "__main__":
    unittest.main()
