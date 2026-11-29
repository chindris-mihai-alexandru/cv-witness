"""Tests for the public repository PII guard."""
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class PublicPIIGuardTest(unittest.TestCase):
    def setUp(self):
        sys.path.insert(0, str(ROOT / "scripts"))
        import public_pii_guard
        self.guard = public_pii_guard

    def test_synthetic_and_public_contacts_are_allowed(self):
        public_contact = "support" + "@anthropic" + ".com"
        text = f"alex@example.com\n{public_contact}\n+40 712 345 678"
        self.assertEqual(self.guard.scan_text(text), [])

    def test_personal_contacts_are_flagged(self):
        personal_email = "alice" + "@icloud" + ".com"
        personal_site = "https://mihai" + ".codes"
        linkedin = "https://linked" + "in.com/in/someone"
        for value in (personal_email, personal_site, linkedin):
            self.assertTrue(self.guard.scan_text(value), value[:8])

    def test_commit_history_guards_every_author_and_secret_tokens(self):
        with tempfile.TemporaryDirectory() as directory:
            repo = Path(directory)
            subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
            (repo / "README.md").write_text("Synthetic fixture\n", encoding="utf-8")
            subprocess.run(["git", "add", "README.md"], cwd=repo, check=True)
            personal_email = "alice" + "@icloud" + ".com"
            subprocess.run(
                ["git", "-c", "user.name=Synthetic Author",
                 "-c", f"user.email={personal_email}",
                 "commit", "-q", "-m", "Add PwC CV"],
                cwd=repo, check=True)
            original = self.guard.ROOT
            self.guard.ROOT = repo
            try:
                findings = self.guard.scan_commits()
            finally:
                self.guard.ROOT = original
        joined = " ".join(findings)
        self.assertIn("application-specific employer", joined)
        self.assertIn("non-public author email", joined)

    def test_vercel_token_is_flagged(self):
        token = "vck_" + "A" * 24
        self.assertTrue(self.guard.scan_text(token))


if __name__ == "__main__":
    unittest.main()
