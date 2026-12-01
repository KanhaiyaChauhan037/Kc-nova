"""Editable candidate preferences (CTC, locations, notice period, etc.)."""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any

from .paths import PREFS_EXAMPLE, PREFS_FILE


DEFAULT_PREFS: dict[str, Any] = {
    "expected_ctc_lpa": 18,
    "preferred_locations": ["Hyderabad", "Remote", "Hybrid"],
    "target_roles": [
        "React Native Developer",
        "Software Engineer",
        "Frontend Developer",
        "MERN Stack Developer",
        "Full Stack Developer",
    ],
    "current_role": "Software Engineer",
    "years_experience": "3+",
    "notice_period": "30 days",
    "auto_apply": True,
    "skip_approval": True,
    "min_match_score": 70,
    "max_auto_applications_per_run": 100,
    "tailor_resume_on_low_match": True,
    "tailor_portals": ["linkedin"],
    "min_score_before_tailor": 45,
    "min_score_after_tailor": 60,
    "auto_portals": ["naukri", "indeed", "instahyre", "wellfound"],
    "primary_skills": [
        "React Native",
        "React.js",
        "Next.js",
        "JavaScript",
        "TypeScript",
        "Node.js",
        "Express.js",
        "MongoDB",
        "Redux Toolkit",
        "REST APIs",
        "Firebase",
    ],
    "active_resume_version": "default",
    # Use YOUR logged-in Google Chrome (not a fresh empty profile)
    "browser_mode": "my_chrome",
    "chrome_profile_directory": "Default",
    "chrome_quit_if_locked": True,
}


def ensure_prefs() -> dict:
    if not PREFS_FILE.exists():
        if PREFS_EXAMPLE.exists():
            shutil.copy(PREFS_EXAMPLE, PREFS_FILE)
        else:
            PREFS_FILE.write_text(json.dumps(DEFAULT_PREFS, indent=2), encoding="utf-8")
    return _read_prefs()


def _read_prefs() -> dict:
    try:
        data = json.loads(PREFS_FILE.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return dict(DEFAULT_PREFS)
        merged = dict(DEFAULT_PREFS)
        merged.update(data)
        return merged
    except Exception:
        return dict(DEFAULT_PREFS)


def load_prefs() -> dict:
    if not PREFS_FILE.exists():
        return ensure_prefs()
    return _read_prefs()


def save_prefs(data: dict) -> dict:
    current = load_prefs()
    current.update({k: v for k, v in data.items() if v is not None})
    PREFS_FILE.write_text(json.dumps(current, indent=2), encoding="utf-8")
    return current


def update_prefs_from_params(parameters: dict) -> dict:
    """Patch prefs from voice/tool args (only explicit keys)."""
    patch: dict[str, Any] = {}
    if parameters.get("expected_ctc_lpa") is not None:
        try:
            patch["expected_ctc_lpa"] = float(parameters["expected_ctc_lpa"])
        except (TypeError, ValueError):
            pass
    if parameters.get("location"):
        locs = [x.strip() for x in str(parameters["location"]).split(",") if x.strip()]
        if locs:
            patch["preferred_locations"] = locs
    if parameters.get("notice_period"):
        patch["notice_period"] = str(parameters["notice_period"]).strip()
    if parameters.get("role") and parameters.get("action") == "update_prefs":
        patch["target_roles"] = [str(parameters["role"]).strip()]
    if parameters.get("target_roles"):
        tr = parameters["target_roles"]
        if isinstance(tr, str):
            tr = [x.strip() for x in tr.split(",") if x.strip()]
        if isinstance(tr, list) and tr:
            patch["target_roles"] = tr
    if not patch:
        return load_prefs()
    return save_prefs(patch)
