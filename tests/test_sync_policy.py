"""Runs the JavaScript retry-policy tests when Node.js is available."""

from __future__ import annotations

from pathlib import Path
import shutil
import subprocess
import unittest

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "tests" / "test_sync_policy.mjs"


class SyncPolicyTestCase(unittest.TestCase):
    def test_retry_policy(self) -> None:
        node = shutil.which("node")
        if node is None:
            self.skipTest("Node.js не установлен: JS-тесты политики повторов пропущены")
        completed = subprocess.run(
            [node, str(SCRIPT)],
            cwd=ROOT,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=60,
        )
        output = (completed.stdout or "") + (completed.stderr or "")
        self.assertEqual(completed.returncode, 0, output)
        self.assertIn("ok - 429 is transient", output)


if __name__ == "__main__":
    unittest.main()
