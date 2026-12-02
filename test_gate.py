import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import gate

HERE = Path(__file__).parent
EXAMPLE = HERE / "example.json"


class GateTests(unittest.TestCase):
    def setUp(self):
        self.doc = gate.load(EXAMPLE)

    def decide(self, model="MOCK-A", parameter="shadow-index", as_of="2026-12-02", revision=None):
        return gate.decide(self.doc, model, parameter, as_of, revision)

    def assert_block(self, expected, **kwargs):
        result = self.decide(**kwargs)
        self.assertEqual(result["status"], "blocked")
        self.assertIn(expected, result["issues"])
        self.assertNotIn("value", result)
        self.assertNotIn("unit", result)
        return result

    def test_current_conflict_preserves_both_original_locations(self):
        result = self.assert_block("value_conflict")
        self.assertEqual([r["value"] for r in result["evidence"]], ["3.00", "4.00"])
        self.assertEqual([r["source"] for r in result["evidence"]], ["p2:t1:r2:c3", "p3:t1:r2:c3"])

    def test_unit_mismatch_even_for_converted_equivalent(self):
        row = self.doc["records"][2]
        row["unit"], row["value"] = "kPa", "300.00"
        self.assert_block("unit_conflict")

    def test_equal_duplicates_keep_evidence(self):
        self.doc["records"][2]["value"] = "3.00"
        result = self.decide()
        self.assertEqual((result["status"], result["value"], len(result["evidence"])), ("ok", "3.00", 2))
        self.assertEqual(gate.audit(self.doc)["status"], "ok")

    def test_numeric_format_does_not_silently_normalize(self):
        self.doc["records"][2]["value"] = "3.0"
        self.assert_block("value_conflict")

    def test_other_model_does_not_inherit_conflict(self):
        result = self.decide(model="MOCK-B")
        self.assertEqual((result["status"], result["revision"], result["value"], result["unit"]),
                         ("ok", "R2", "8.00", "kPa"))

    def test_transition_day_uses_new_revision(self):
        self.assertEqual(self.decide(as_of="2026-06-30", revision="R1")["value"], "2.00")
        self.assert_block("value_conflict", as_of="2026-07-01")
        self.assert_block("requested_revision_not_effective", as_of="2026-07-01", revision="R1")

    def test_overlaps_block_even_if_explicit_preference(self):
        self.doc["revisions"][0]["until"] = "2027-01-01"
        self.assert_block("overlapping_effective_revisions", revision="R2")
        self.assertEqual(gate.audit(self.doc)["issues"][0]["code"], "overlapping_windows")

    def test_gap_and_unrecognized_identifiers(self):
        self.doc["revisions"][0]["until"] = "2026-06-01"
        self.assert_block("no_effective_revision", as_of="2026-06-15")
        self.assert_block("unknown_model", model="mock-a")
        self.assert_block("undefined_revision", revision="R3")

    def test_dangling_row_is_not_ignored(self):
        self.doc["records"].append({**self.doc["records"][1], "revision": "UNLISTED"})
        self.assert_block("undefined_revision")
        self.assertTrue(any("undefined_revision" in item.get("codes", []) for item in gate.audit(self.doc)["issues"]))

    def test_no_stale_fallback_for_missing_parameter(self):
        self.doc["records"] = [self.doc["records"][0], self.doc["records"][3]]
        self.assert_block("missing_parameter_in_effective_revision")
        self.assert_block("missing_parameter_in_effective_revision", parameter="temperature")

    def test_schema_date_and_data_validation(self):
        for change in [("from", "2026-02-30"), ("until", "2025-01-01")]:
            document = gate.load(EXAMPLE)
            document["revisions"][0][change[0]] = change[1]
            with self.assertRaises(gate.Invalid):
                gate.audit(document)
        self.doc["records"][0]["unit"] = ""
        with self.assertRaises(gate.Invalid):
            self.decide()

    def test_invalid_json_and_bounds(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "fixture.json"
            for bad in ['{"schema":1,"schema":1}', "{", "NaN", " " * (gate.LIMIT + 1)]:
                path.write_text(bad, encoding="utf-8")
                with self.assertRaises(gate.Invalid):
                    gate.load(path)

    def test_published_entry_point(self):
        def invoke(args):
            process = subprocess.run([sys.executable, str(HERE / "gate.py"), *args],
                                     capture_output=True, text=True, check=False)
            self.assertEqual(process.stderr, "")
            return process.returncode, json.loads(process.stdout)
        self.assertEqual(invoke(["audit", str(EXAMPLE)])[0], 1)
        code, result = invoke(["query", str(EXAMPLE), "--model", "MOCK-B",
                               "--parameter", "shadow-index", "--as-of", "2026-12-02"])
        self.assertEqual((code, result["value"]), (0, "8.00"))
        code, result = invoke(["audit", str(EXAMPLE) + ".missing"])
        self.assertEqual((code, result["status"]), (2, "invalid"))


if __name__ == "__main__":
    unittest.main()
