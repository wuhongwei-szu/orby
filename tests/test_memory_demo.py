"""A working offline example with synthetic messages and no access to the live database."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "replay_memory.py"


class ReplayTests(unittest.TestCase):
    def test_isolated_demo_keeps_latest_preference_per_sender(self):
        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory)
            live = work / "memory" / "companion.sqlite3"
            live.parent.mkdir()
            live.write_bytes(b"leave existing state alone")
            cmd = [sys.executable, "-I", "-B", "-X", "utf8", str(SCRIPT), "--json"]
            first = subprocess.check_output(cmd, cwd=work)
            self.assertEqual(first, subprocess.check_output(cmd, cwd=work))
            self.assertEqual(live.read_bytes(), b"leave existing state alone")
            self.assertEqual(list(live.parent.iterdir()), [live])
        rows = json.loads(first)
        self.assertEqual([row["a"] for row in rows], ["红茶", "红茶", "桂花茶", "桂花茶", None, "茉莉茶"])
        self.assertEqual([row["b"] for row in rows], [None] + ["柠檬水"] * 5)
        self.assertEqual([row["day"] for row in rows], [1, 1, 3, 2, 4, 5])
        self.assertTrue(all(set(row) == {"day", "speaker", "message", "a", "b"} for row in rows))


if __name__ == "__main__":
    unittest.main()
