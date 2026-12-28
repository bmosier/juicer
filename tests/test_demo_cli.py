"""Smoke test ensuring the zero-cloud CLI simulation runs end-to-end cleanly."""

from __future__ import annotations

import unittest
from io import StringIO

from juicer.demo import run_demo


class TestDemoCli(unittest.TestCase):
    def test_demo_runs_all_scenarios_and_produces_expected_counts(self) -> None:
        buf = StringIO()
        counts = run_demo(buf)
        output = buf.getvalue()
        self.assertIn("ACCEPTED (202)", output)
        self.assertIn("REJECTED (403)", output)
        self.assertIn("idempotency verified", output)
        self.assertIn("Reconciled ITSD-402", output)
        self.assertEqual(counts["identity_aggregates"], 2)
        self.assertEqual(counts["entra_events"], 6)
        self.assertGreaterEqual(counts["jira_issues_cached"], 4)


if __name__ == "__main__":
    unittest.main()
