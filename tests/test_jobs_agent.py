"""Unit tests for Job Application Agent core logic (no network)."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


class TestMatchingAndTracking(unittest.TestCase):
    def test_skill_match_structure(self):
        from actions.jobs.matching import _heuristic_score, load_match_config

        profile = {
            "skills": ["React Native", "Node.js", "MongoDB"],
            "years_experience": "3+",
            "target_roles": ["React Native Developer"],
        }
        prefs = {
            "primary_skills": profile["skills"],
            "preferred_locations": ["Hyderabad", "Remote"],
            "expected_ctc_lpa": 18,
            "target_roles": profile["target_roles"],
        }
        result = _heuristic_score(
            profile,
            prefs,
            "React Native Developer",
            "Acme",
            "Hyderabad",
            "Looking for React Native and Redux. Remote ok. 15-20 LPA. 3 years.",
            load_match_config(),
        )
        self.assertIn("match_score", result)
        self.assertTrue(0 <= result["match_score"] <= 100)
        self.assertIn("React Native", result["matched_skills"])
        self.assertTrue(result["advisory_only"])

    def test_duplicate_detection(self):
        from actions.jobs import tracking

        with tempfile.TemporaryDirectory() as tmp:
            apps = Path(tmp) / "applications.json"
            with patch.object(tracking, "APPLICATIONS_FILE", apps):
                a = tracking.upsert_application(
                    {
                        "company": "Acme",
                        "job_title": "RN Dev",
                        "job_url": "https://example.com/jobs/1?ref=x",
                        "portal": "naukri",
                        "status": "DISCOVERED",
                    }
                )
                b = tracking.upsert_application(
                    {
                        "company": "Acme",
                        "job_title": "RN Dev",
                        "job_url": "https://example.com/jobs/1",
                        "portal": "naukri",
                        "status": "DISCOVERED",
                    }
                )
                self.assertTrue(b.get("duplicate"))
                self.assertEqual(a["id"], b["id"])

    def test_submitted_requires_confirmation(self):
        from actions.jobs import tracking

        with tempfile.TemporaryDirectory() as tmp:
            apps = Path(tmp) / "applications.json"
            with patch.object(tracking, "APPLICATIONS_FILE", apps):
                row = tracking.upsert_application(
                    {
                        "company": "Acme",
                        "job_title": "FE",
                        "job_url": "https://example.com/j/2",
                        "status": "APPROVED",
                    }
                )
                with self.assertRaises(ValueError):
                    tracking.set_status(row["id"], "SUBMITTED")
                ok = tracking.set_status(row["id"], "SUBMITTED", portal_confirmed=True)
                self.assertEqual(ok["status"], "SUBMITTED")

    def test_approval_hash_binding(self):
        from actions.jobs import approval, tracking

        with tempfile.TemporaryDirectory() as tmp:
            apps = Path(tmp) / "applications.json"
            appr = Path(tmp) / "approvals"
            appr.mkdir()
            with patch.object(tracking, "APPLICATIONS_FILE", apps), patch.object(
                approval, "APPROVALS_DIR", appr
            ), patch.object(tracking, "APPROVALS_DIR", appr, create=True):
                # patch APPROVALS_DIR used inside approval module only
                row = tracking.upsert_application(
                    {
                        "company": "Acme",
                        "job_title": "Full Stack",
                        "job_url": "https://example.com/j/3",
                        "form_fields": {"name": "Kanhaiya"},
                        "submitted_answers": {"cover_letter": "Hi"},
                        "documents": ["/tmp/r.pdf"],
                        "resume_version": "default",
                        "status": "PREPARING",
                    }
                )
                art = approval.request_approval(row)
                self.assertEqual(art["preview"]["status"], "WAITING_FOR_APPROVAL")
                # mutate content
                tracking.upsert_application(
                    {"id": row["id"], "form_fields": {"name": "Changed"}}
                )
                result = approval.decide(art["approval_id"], "approve")
                self.assertFalse(result.get("ok"))
                self.assertTrue(result.get("requires_reapproval"))

    def test_resume_text_reader_txt(self):
        from actions.jobs.resume_agent import read_resume_text

        with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False) as f:
            f.write("KANHAIYA CHAUHAN\nReact Native Developer\n")
            path = f.name
        text = read_resume_text(path)
        self.assertIn("KANHAIYA", text)


class TestPrefs(unittest.TestCase):
    def test_default_prefs_keys(self):
        from actions.jobs.prefs import DEFAULT_PREFS

        self.assertEqual(DEFAULT_PREFS["expected_ctc_lpa"], 18)
        self.assertEqual(DEFAULT_PREFS["notice_period"], "30 days")
        self.assertTrue(DEFAULT_PREFS.get("auto_apply"))
        self.assertIn("React Native", DEFAULT_PREFS["primary_skills"])


if __name__ == "__main__":
    unittest.main()
