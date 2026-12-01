"""Shared paths for the Job Application Agent (JSON storage — no DB)."""

from __future__ import annotations

import sys
from pathlib import Path


def base_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).parent
    return Path(__file__).resolve().parent.parent.parent


BASE_DIR = base_dir()
JOB_DIR = BASE_DIR / "memory" / "jobs"
JOB_DIR.mkdir(parents=True, exist_ok=True)

RESUME_META = JOB_DIR / "resume.json"
PREFS_FILE = JOB_DIR / "prefs.json"
PREFS_EXAMPLE = JOB_DIR / "prefs.example.json"
MATCH_CONFIG = JOB_DIR / "match_config.json"
APPLICATIONS_FILE = JOB_DIR / "applications.json"
JOBS_CACHE = JOB_DIR / "jobs_cache.json"
ACTIVITY_LOG = JOB_DIR / "activity.jsonl"

PACKET_DIR = JOB_DIR / "packets"
PACKET_DIR.mkdir(parents=True, exist_ok=True)

RESUMES_DIR = JOB_DIR / "resumes"
RESUMES_DIR.mkdir(parents=True, exist_ok=True)

APPROVALS_DIR = JOB_DIR / "approvals"
APPROVALS_DIR.mkdir(parents=True, exist_ok=True)

SCREENSHOTS_DIR = JOB_DIR / "screenshots"
SCREENSHOTS_DIR.mkdir(parents=True, exist_ok=True)

BROWSER_PROFILE_DIR = JOB_DIR / "browser_profile"
BROWSER_PROFILE_DIR.mkdir(parents=True, exist_ok=True)

STATUSES = (
    "DISCOVERED",
    "ANALYSED",
    "SHORTLISTED",
    "PREPARING",
    "WAITING_FOR_APPROVAL",
    "APPROVED",
    "SUBMITTED",
    "REJECTED",
    "FAILED",
    "PAUSED",
    "SKIPPED",  # e.g. company-website apply — not attempted on portal
)
