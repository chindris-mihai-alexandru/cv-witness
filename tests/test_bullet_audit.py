"""Contract tests for the bullet audit's action lexicon and word-number metrics.

Synthetic bullets only: the tests pin parser behavior, never a real candidate's
documents.
"""

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import bullet_audit as ba  # noqa: E402


class BulletAuditLexiconTests(unittest.TestCase):
    def test_common_action_verbs_are_recognized(self):
        for text in (
            "Executed GitLab CI/CD releases and kept service above 99% in AppDynamics.",
            "Raised weekend on-call incidents with root-cause evidence to engineering.",
            "Learned Azure DevOps and PowerShell patterns during Dynamics 365 onboarding.",
            "Aligned global updates with data-compliance requirements across teams.",
            "Evaluated 25 questions: 100% groundedness, 92% citation accuracy, 30 automated tests.",
        ):
            self.assertTrue(ba.audit_bullet(text)["action"], text)

    def test_spelled_out_counts_count_as_metrics(self):
        for text in (
            "Added four Python test layers: unit, integration, E2E and injection hardening.",
            "Built three dashboards for weekly operations review.",
        ):
            self.assertTrue(ba.audit_bullet(text)["metric"], text)

    def test_digit_and_percentage_metrics_still_work(self):
        self.assertTrue(ba.audit_bullet("Kept service above 99% in AppDynamics.")["metric"])
        self.assertTrue(ba.audit_bullet("Ran 10,000+ employee-scale integrations.")["metric"])


if __name__ == "__main__":
    unittest.main()