"""Exercise each skill as one isolated file. No agent, user history or transport."""
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
MEMORY = ROOT / "skills/chat-memory-check/scripts/memory_check.py"
RETRIES = ROOT / "skills/reminder-retry-check/scripts/retry_check.py"


class SkillChecks(unittest.TestCase):
    def run_tool(self, source, *args, data=None, code=0):
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp) / "standalone.py"
            shutil.copyfile(source, script)
            result = subprocess.run(
                [sys.executable, "-I", "-B", "-X", "utf8", str(script), *args],
                input=data if isinstance(data, bytes) else json.dumps(data).encode(),
                capture_output=True, cwd=tmp, timeout=15,
            )
            self.assertEqual(result.returncode, code, result)
            self.assertEqual(list(Path(tmp).iterdir()), [script])
            self.assertNotIn(b"Traceback", result.stderr)
            return result

    def check(self, script, data, code=0):
        return json.loads(self.run_tool(script, "check", "--json", data=data, code=code).stdout)

    def test_real_orby_state_snapshots(self):
        # Use the existing offline SQLite replay. The writes below are the inputs,
        # independent of the actual database values we observe after each write.
        replay = ROOT / "scripts/replay_memory.py"
        rows = json.loads(subprocess.check_output(
            [sys.executable, "-I", "-B", "-X", "utf8", str(replay), "--json"]))
        writes = ["红茶", "柠檬水", "桂花茶", "绿茶", None, "茉莉茶"]
        trace = [dict(by=row["speaker"].upper(), rev=row["day"], value=value,
                      seen={"A": row["a"], "B": row["b"]})
                 for row, value in zip(rows, writes, strict=True)]
        report = self.check(MEMORY, trace)
        self.assertEqual((report["matched"], report["total"]), (12, 12))
        self.assertEqual(report["findings"], [])

    def test_memory_partial_view_is_not_an_empty_slot(self):
        rows = [{"by": "A", "rev": 1, "value": "tea", "seen": {"B": None}},
                {"by": "B", "rev": 5, "value": "water", "seen": {"B": "water"}}]
        summary = self.check(MEMORY, rows, 3)
        self.assertEqual((summary["matched"], summary["missing"], summary["total"]), (2, 2, 4))
        self.assertEqual(summary["findings"], [])

    def test_memory_diagnoses_each_bad_read_without_echoing_text(self):
        rows = [{"by": "A", "rev": 2, "value": "mint", "seen": {"A": "mint", "B": None}},
                {"by": "B", "rev": 1, "value": "private", "seen": {"A": "private", "B": "private"}},
                {"by": "A", "rev": 1, "value": "lime", "seen": {"A": "lime", "B": "private"}},
                {"by": "A", "rev": 3, "value": None, "seen": {"A": None, "B": "private"}},
                {"by": "A", "rev": 2, "value": "mint", "seen": {"A": "mint", "B": "private"}}]
        summary = self.check(MEMORY, rows, 1)
        self.assertEqual([(f["step"], f["kind"]) for f in summary["findings"]],
                         [(2, "other_account_value"), (3, "stale_value"), (5, "value_after_clear")])
        self.assertNotIn("private", json.dumps(summary))
        self.assertEqual(summary["matched"], 7)

    def test_conflicting_revision_and_empty_inputs_are_invalid(self):
        row = dict(by="A", rev=1, value="one")
        for data in ([], [row, dict(row, value="two")], [dict(row, rev=True)],
                     [dict(row, seen={"Z": "one"})], b'[{"by":"A","rev":1,"value":null,"value":"one"}]'):
            with self.subTest(data=data):
                self.run_tool(MEMORY, "check", data=data, code=2)

    def test_memory_plan_does_not_forge_observations(self):
        rows = json.loads(self.run_tool(MEMORY, "plan").stdout)
        self.assertEqual(len(rows), 8)
        result = self.check(MEMORY, rows, 3)
        self.assertEqual((result["missing"], result["matched"]), (16, 0))

    def test_receipt_replay_is_distinct_from_another_attempt(self):
        doc = {"due": [["A", "x"], ["B", "x"]],
               "events": [["A", "x", "try1", "accepted", "a1"],
                          ["A", "x", "try1", "accepted", "a1"],
                          ["B", "x", "try1", "not_sent"],
                          ["B", "x", "try2", "accepted", "b1"]]}
        r = self.check(RETRIES, doc)
        self.assertEqual((r["accepted"], r["due"], r["attempts"], r["repeated_updates"]), (2, 2, 3, 1))
        self.assertEqual(r["findings"], [])
        doc["events"].append(["A", "x", "try2", "accepted", "a1"])
        r = self.check(RETRIES, doc, 1)
        self.assertEqual([f["kind"] for f in r["findings"]], ["retry_after_acceptance"])
        self.assertEqual(r["accepted"], 2)

    def test_risk_at_retry_survives_late_resolution(self):
        doc = {"due": [["A", "slot1"], ["A", "slot2"], ["B", "slot2"]],
               "events": [["A", "slot1", "t1", "unknown"],
                          ["A", "slot1", "t2", "accepted", "rec2"],
                          ["A", "slot1", "t1", "accepted", "rec1"],
                          ["A", "slot2", "t1", "unknown"]]}
        r = self.check(RETRIES, doc, 1)
        self.assertEqual([(f["row"], f["kind"]) for f in r["findings"]],
                         [(2, "retry_while_unknown"), (3, "distinct_receipts")])
        self.assertEqual((r["accepted"], r["unresolved"], r["missing"], r["due"]), (1, 1, 1, 3))
        self.assertNotIn("rec1", json.dumps(r))

    def test_reconciliation_without_new_send_and_unplanned_job(self):
        doc = {"due": [["A", "h1"]], "events": [
            ["A", "h1", "t1", "unknown"], ["A", "h1", "t1", "accepted"]]}
        self.assertEqual(self.check(RETRIES, doc)["attempts"], 1)
        doc["events"].append(["B", "h1", "t1", "accepted"])
        r = self.check(RETRIES, doc, 1)
        self.assertEqual((r["accepted"], r["due"]), (1, 1))
        self.assertEqual(r["findings"][0]["kind"], "unplanned_group")
        self.assertEqual(r["findings"][0]["group"], "extra-1")
        doc["events"].extend([["C", "h1", "c", "unknown"],
                              ["B", "h1", "t2", "accepted"]])
        r = self.check(RETRIES, doc, 1)
        self.assertEqual([f["group"] for f in r["findings"]], ["extra-1", "extra-2", "extra-1"])

    def test_no_record_and_unconfirmed_attempt_are_incomplete(self):
        doc = {"due": [["A", "x"], ["B", "y"], ["B", "z"]],
               "events": [["A", "x", "u", "unknown"], ["B", "y", "a", "not_sent"]]}
        r = self.check(RETRIES, doc, 3)
        self.assertEqual((r["missing"], r["unresolved"], r["not_sent"]), (1, 1, 1))
        self.assertEqual(r["accepted"], 0)

    def test_bad_receipt_inputs_fail_closed(self):
        first = ["A", "x", "a", "accepted", "one"]
        for other in [["A", "x", "a", "accepted", "two"], ["A", "x", "a", "not_sent"],
                      ["A", "x", "b", "unknown", "ref"], ["B", "x", "a", "timeout"]]:
            with self.subTest(other=other):
                self.run_tool(RETRIES, "check",
                              data={"due": [["A", "x"]], "events": [first, other]}, code=2)

    def test_demos_have_an_explicit_source_and_reproducible_findings(self):
        for skill in (MEMORY, RETRIES):
            sample = json.loads(self.run_tool(skill, "sample").stdout)
            demo = json.loads(self.run_tool(skill, "demo", "--json").stdout)
            self.assertEqual(demo["source"], "synthetic demo")
            self.assertEqual(self.check(skill, sample, 1), dict(demo, source="input"))

    def test_cli_reads_explicit_utf8_files_and_rejects_oversized_input(self):
        for skill in (MEMORY, RETRIES):
            sample = self.run_tool(skill, "sample").stdout
            with tempfile.TemporaryDirectory() as tmp:
                path = Path(tmp) / "测试.json"
                path.write_bytes(b"\xef\xbb\xbf" + sample)
                result = self.run_tool(skill, "check", str(path), "--json", code=1)
                self.assertEqual(json.loads(result.stdout)["status"], "flag")
                self.assertEqual(path.read_bytes(), b"\xef\xbb\xbf" + sample)
            self.run_tool(skill, "check", data=b" " * 2_000_001, code=2)
            self.run_tool(skill, "check", data=b"\xff", code=2)

    def test_missing_data_and_flags_can_coexist(self):
        trace = [{"by": "B", "rev": 4, "value": "cocoa", "seen": {"A": "cocoa"}}]
        r = self.check(MEMORY, trace, 1)
        self.assertEqual(r["missing"], 1)
        self.assertEqual(r["findings"][0]["expected_from"], None)
        self.assertEqual(r["findings"][0]["kind"], "other_account_value")

    def test_distinct_receipts_require_distinct_message_evidence(self):
        doc = {"due": [["A", "h1"]], "events": [
            ["A", "h1", "q", "accepted"], ["A", "h1", "q", "accepted", "p1"],
            ["A", "h1", "w", "accepted"]]}
        r = self.check(RETRIES, doc, 1)
        self.assertEqual(r["groups"][0]["distinct_receipts"], 1)
        self.assertEqual(r["attempts"], 2)
        self.assertEqual([f["kind"] for f in r["findings"]], ["retry_after_acceptance"])

    def test_clean_multi_step_memory_replay_and_relearn(self):
        rows = json.loads(self.run_tool(MEMORY, "plan").stdout)
        a = ["black", "black", "osmanthus", "osmanthus", None, None, None, "jasmine"]
        b = [None] + ["lemon"] * 7
        for i, row in enumerate(rows):
            row["seen"] = {"A": a[i], "B": b[i]}
        self.assertEqual(self.check(MEMORY, rows)["matched"], 16)

    def test_package_and_run_without_checkout(self):
        from zipfile import ZipFile

        builder = ROOT / "scripts" / "package_chat_skills.py"
        with tempfile.TemporaryDirectory() as tmp:
            subprocess.run([sys.executable, "-I", "-B", str(builder), tmp], cwd=tmp, check=True,
                           capture_output=True)
            archives = sorted(Path(tmp).glob("*.zip"))
            self.assertEqual(len(archives), 3)
            for item in archives:
                pack = item.name.startswith("orby-")
                with ZipFile(item) as z:
                    self.assertIsNone(z.testzip())
                    names = z.namelist()
                    self.assertEqual(len(names), 8 if pack else 4)
                    self.assertIn("README.md" if pack else names[0].split("/")[0] + "/LICENSE.txt", names)
                    scripts = [p for p in names if p.endswith(".py")]
                    self.assertEqual(len(scripts), 2 if pack else 1)
                    for path in scripts:
                        script = Path(tmp) / Path(path).name
                        script.write_bytes(z.read(path))
                        folder = path.split("/")[-3]
                        entry = z.read(path.rsplit("/scripts/", 1)[0] + "/SKILL.md").decode()
                        self.assertIn("name: " + folder + "\n", entry)
                        self.assertIn("scripts/" + script.name, entry)
                        demo = self.run_tool(script, "demo", "--json")
                        self.assertEqual(json.loads(demo.stdout)["status"], "flag")
