"""Local, synthetic regression tests. No access to official cases or external services."""
import copy
import csv
import io
import json
import tempfile
import unittest
from pathlib import Path

import clean

ROOT = Path(__file__).resolve().parents[1] / "examples"
DATA = ROOT / "data.csv"
RULES = ROOT / "rules.json"
C = clean.decode(RULES.read_text(encoding="utf-8"))
HEAD, ROWS = clean.read_rows(DATA.read_bytes(), C)


class TestCleaning(unittest.TestCase):
    def test_example(self):
        ledger = clean.process(ROWS, C)
        expected = {1: "1.20", 3: "0", 11: "25.00", 13: "95", 15: "25"}
        self.assertEqual({e["record"]: e["value"] for e in ledger if e["action"] == "keep"}, expected)
        self.assertEqual([e["missing"] for e in ledger if e["missing"]],
                         ["not_detected", "not_recorded", "below_limit", "blank"])
        self.assertEqual(ledger[1]["winner"], 1)
        self.assertEqual(ledger[1]["action"], "duplicate")
        self.assertEqual(ledger[12]["flags"], ["review_range"])
        q = clean.summary(ledger, C)
        self.assertEqual(q["actions"], {"duplicate": 1, "quarantine": 10, "keep": 5})
        self.assertEqual(q["duplicate_groups"], 2)
        self.assertEqual(q["flags"]["conflict"], 2)
        self.assertEqual(q["fields"]["value"]["fraction"], [4, 16])
        raw_unique = len({tuple(r.values()) for r in ROWS})
        print("synthetic rows", len(ROWS), "exact-row removals", len(ROWS) - raw_unique,
              "semantic duplicate removals", q["actions"]["duplicate"])

    def test_replay(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / "out"
            clean.run(DATA, RULES, folder)
            clean.verify(folder)
            with self.assertRaises(ValueError):
                clean.run(DATA, RULES, folder)
            (folder / "quality.json").write_bytes(b"{}")
            with self.assertRaisesRegex(ValueError, "hash mismatch"):
                clean.verify(folder)

    def test_io(self):
        ts = io.StringIO()
        writer = csv.DictWriter(ts, fieldnames=HEAD, delimiter="\t")
        writer.writeheader()
        writer.writerows(ROWS)
        self.assertEqual(clean.read_rows(ts.getvalue().encode("utf-16"),
                                         dict(C, encoding="utf-16", format="tsv"))[1], ROWS)
        self.assertEqual(clean.read_rows(json.dumps(ROWS).encode(), dict(C, format="json"))[1], ROWS)
        for data in (b"", b"arm,arm\n1,1\n", b"a,b\nx\n", b"x\n", b"\xff", b'a,b\n"1,2'):
            with self.assertRaises((ValueError, csv.Error)):
                clean.read_rows(data, C)

    def test_conflict(self):
        pair = [ROWS[0], dict(ROWS[0], value="ND")]
        self.assertTrue(all(e["action"] == "quarantine" for e in clean.process(pair, C)))
        self.assertEqual(clean.process(pair, dict(C, conflict="unique_valid"))[0]["action"], "keep")
        self.assertTrue(all(e["action"] == "quarantine" for e in
                            clean.process(ROWS[:2], dict(C, compare=["cell"]))))

    def test_missing_and_unknown(self):
        records = [dict(row, value=None) for row in ROWS]
        q = clean.summary(clean.process(records, C), C)
        self.assertEqual(q["clean"], 0)
        self.assertEqual(q["fields"]["value"]["missing"], len(ROWS))
        for key, value, issue in [("metric", "?", "unknown_metric"), ("unit", "MG/L", "unknown_unit"),
                                  ("value", "NaN", "invalid_number"), ("value", "<1", "qualified_value")]:
            e = clean.process([dict(ROWS[0], **{key: value})], C)[0]
            self.assertIn(issue, e["flags"])
            self.assertIsNone(e["value"])

    def test_precision(self):
        c = copy.deepcopy(C)
        c["metrics"]["conc"].update(decimal=",", units={"src": ["0.001", "1"]})
        row = dict(ROWS[0], value="123456789012345678901234567890,1", unit="src")
        self.assertEqual(clean.process([row], c)[0]["value"], "123456789012345678901234568.8901")

    def test_joint_flags(self):
        r = dict(ROWS[0], value="ND", metric="?")
        e = clean.process([r], C)[0]
        self.assertEqual(set(e["flags"]), {"missing", "unknown_metric"})
        self.assertIsNone(clean.summary([e], C)["fields"]["value"]["clean_fraction"])
        self.assertEqual(clean.summary([e], C)["fields"]["value"]["fraction"], [1, 1])

    def test_key_date(self):
        c = copy.deepcopy(C)
        c["fields"]["arm"] = {"date": "%Y/%m/%d"}
        e = clean.process([dict(ROWS[0], arm="2023/02/29")], c)[0]
        self.assertEqual(e["action"], "quarantine")
        self.assertIn("bad_date:arm", e["flags"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
