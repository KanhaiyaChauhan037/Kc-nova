"""AI job matching — structured scores, configurable weights. Advisory only."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from .activity import log_activity
from .paths import MATCH_CONFIG
from .prefs import load_prefs
from .resume_agent import load_resume_profile


def load_match_config() -> dict:
    try:
        return json.loads(MATCH_CONFIG.read_text(encoding="utf-8"))
    except Exception:
        return {
            "weights": {
                "skills": 0.45,
                "experience": 0.2,
                "location": 0.15,
                "title": 0.15,
                "salary": 0.05,
            },
            "strong_match_min": 80,
            "good_match_min": 65,
            "disclaimer": "Match scores are advisory only — not a hiring probability.",
        }


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9+#]+", " ", (s or "").lower()).strip()


def _skill_overlap(candidate: list[str], jd_text: str) -> tuple[list[str], list[str], float]:
    jd_n = _norm(jd_text)
    matched, missing = [], []
    for skill in candidate:
        sn = _norm(str(skill))
        if not sn:
            continue
        # token / phrase presence
        if sn in jd_n or all(tok in jd_n.split() for tok in sn.split() if len(tok) > 1):
            matched.append(skill)
        else:
            # soft: common aliases
            aliases = {
                "react.js": "react",
                "react js": "react",
                "node.js": "node",
                "rest apis": "rest",
                "rest api": "rest",
                "redux toolkit": "redux",
            }
            alt = aliases.get(sn, "")
            if alt and alt in jd_n:
                matched.append(skill)
            else:
                missing.append(skill)
    total = max(len(candidate), 1)
    # score by how many candidate skills appear — missing vs JD-required is estimated later by LLM
    score = min(1.0, len(matched) / max(min(total, 12), 1))
    return matched, missing, score


def _location_match(prefs_locs: list[str], job_location: str, jd: str) -> bool:
    blob = _norm(f"{job_location} {jd}")
    for loc in prefs_locs or []:
        if _norm(loc) and _norm(loc) in blob:
            return True
    if "remote" in blob or "hybrid" in blob:
        return True
    return False


def _heuristic_score(
    profile: dict,
    prefs: dict,
    job_title: str,
    company: str,
    job_location: str,
    jd: str,
    cfg: dict,
) -> dict[str, Any]:
    weights = cfg.get("weights") or {}
    skills = list(profile.get("skills") or prefs.get("primary_skills") or [])
    matched, missing_from_profile, skill_score = _skill_overlap(skills, jd + " " + job_title)

    # title
    titles = [job_title] + list(prefs.get("target_roles") or profile.get("target_roles") or [])
    title_score = 0.0
    jt = _norm(job_title)
    for t in titles:
        tn = _norm(str(t))
        if tn and (tn in jt or jt in tn or any(w in jt for w in tn.split() if len(w) > 3)):
            title_score = 1.0
            break
    if not title_score and any(x in jt for x in ("react", "frontend", "full stack", "mern", "software")):
        title_score = 0.7

    loc_ok = _location_match(prefs.get("preferred_locations") or [], job_location, jd)
    loc_score = 1.0 if loc_ok else 0.35

    # experience — soft check for "3+" style
    exp_score = 0.75
    years = str(profile.get("years_experience") or prefs.get("years_experience") or "")
    if re.search(r"[5-9]\+?\s*years?", jd, re.I) and "3" in years:
        exp_score = 0.45
    exp_match = exp_score >= 0.6

    salary_match = "Unknown"
    salary_score = 0.5
    ctc = prefs.get("expected_ctc_lpa")
    m = re.search(r"(\d+)\s*[–\-to]+\s*(\d+)\s*(?:lpa|lakh)", jd, re.I)
    if m and ctc is not None:
        low, high = int(m.group(1)), int(m.group(2))
        if low <= float(ctc) <= high + 2:
            salary_match = "Within range"
            salary_score = 1.0
        elif float(ctc) < low:
            salary_match = "Below posting range"
            salary_score = 0.4
        else:
            salary_match = "Above posting range"
            salary_score = 0.6

    w_s = float(weights.get("skills", 0.45))
    w_e = float(weights.get("experience", 0.2))
    w_l = float(weights.get("location", 0.15))
    w_t = float(weights.get("title", 0.15))
    w_sal = float(weights.get("salary", 0.05))
    total_w = w_s + w_e + w_l + w_t + w_sal or 1.0
    score = int(
        round(
            100
            * (
                w_s * skill_score
                + w_e * exp_score
                + w_l * loc_score
                + w_t * title_score
                + w_sal * salary_score
            )
            / total_w
        )
    )
    score = max(0, min(100, score))

    strong = int(cfg.get("strong_match_min", 80))
    good = int(cfg.get("good_match_min", 65))
    if score >= strong:
        rec = "Strong Match"
    elif score >= good:
        rec = "Good Match"
    else:
        rec = "Weak Match"

    chances = estimate_outcome_chances(
        score,
        recommendation=rec,
        location_match=loc_ok,
        experience_match=exp_match,
        matched_n=len(matched),
        missing_n=len(missing_from_profile),
    )
    return {
        "job_title": job_title or "Unknown role",
        "company": company or "Unknown company",
        "match_score": score,
        "match_level": rec,
        "experience_match": exp_match,
        "matched_skills": matched[:20],
        "missing_skills": missing_from_profile[:15],
        "salary_match": salary_match,
        "location_match": loc_ok,
        "recommendation": rec,
        "get_chance": chances["get_chance"],
        "interview_chance": chances["interview_chance"],
        "offer_chance": chances["offer_chance"],
        "reason": (
            f"Heuristic alignment using weights {weights}. "
            f"{cfg.get('disclaimer', '')}"
        ),
        "advisory_only": True,
    }


def estimate_outcome_chances(
    match_score: int,
    *,
    recommendation: str = "",
    location_match: bool = True,
    experience_match: bool = True,
    matched_n: int = 0,
    missing_n: int = 0,
) -> dict[str, int]:
    """
    Advisory only — not a real hiring probability.
    get_chance ≈ shortlist / recruiter notice
    interview_chance ≈ invite to interview
    offer_chance ≈ eventual offer
    """
    s = max(0, min(100, int(match_score or 0))) / 100.0
    # Base curves (diminishing)
    get_c = 0.12 + 0.78 * (s ** 1.05)
    int_c = 0.06 + 0.62 * (s ** 1.25)
    off_c = 0.02 + 0.28 * (s ** 1.45)

    if not location_match:
        get_c *= 0.85
        int_c *= 0.8
    if not experience_match:
        get_c *= 0.8
        int_c *= 0.7
        off_c *= 0.65
    if missing_n >= 6:
        get_c *= 0.85
        int_c *= 0.8
    if matched_n >= 6:
        get_c = min(0.95, get_c * 1.08)
        int_c = min(0.9, int_c * 1.06)

    rec = (recommendation or "").lower()
    if "strong" in rec:
        get_c = min(0.95, get_c * 1.1)
        int_c = min(0.9, int_c * 1.1)
        off_c = min(0.55, off_c * 1.15)
    elif "weak" in rec:
        get_c *= 0.75
        int_c *= 0.7
        off_c *= 0.6

    return {
        "get_chance": int(round(100 * max(0.03, min(0.95, get_c)))),
        "interview_chance": int(round(100 * max(0.02, min(0.9, int_c)))),
        "offer_chance": int(round(100 * max(0.01, min(0.55, off_c)))),
    }


def _llm_enrich(base: dict, profile: dict, jd: str) -> dict:
    """Optional LLM polish — still cannot invent profile facts."""
    try:
        from or_client import OpenRouterClient

        prompt = (
            "Refine this job-match JSON. You may adjust missing_skills to skills "
            "REQUIRED by the JD that are absent from the candidate skills list. "
            "Do not invent candidate skills. Keep match_score within ±10 of given.\n"
            f"Candidate skills: {profile.get('skills')}\n"
            f"Years: {profile.get('years_experience')}\n"
            f"Base match JSON:\n{json.dumps(base)}\n\n"
            f"JD:\n{jd[:5000]}\n\n"
            "Return ONLY the JSON object with the same keys."
        )
        raw = OpenRouterClient().chat(
            prompt,
            system="Return ONLY valid JSON. Advisory match only.",
            max_tokens=1200,
            temperature=0.2,
        )
        raw = raw.strip().removeprefix("```json").removeprefix("```").removesuffix("```").strip()
        data = json.loads(raw)
        if isinstance(data, dict) and "match_score" in data:
            data["advisory_only"] = True
            data.setdefault("reason", base.get("reason"))
            return data
    except Exception as e:
        base["llm_enrich_error"] = str(e)
    return base


def match_job(
    *,
    job_title: str = "",
    company: str = "",
    job_location: str = "",
    job_description: str = "",
    use_llm: bool = True,
    player=None,
) -> dict:
    profile = load_resume_profile()
    prefs = load_prefs()
    cfg = load_match_config()
    if not profile and not prefs.get("primary_skills"):
        return {"error": "Set a resume first (action=set_resume).", "match_score": 0}

    base = _heuristic_score(
        profile or {},
        prefs,
        job_title,
        company,
        job_location,
        job_description or "",
        cfg,
    )
    result = _llm_enrich(base, profile or {}, job_description) if use_llm and job_description else base
    # Ensure chance fields always present (LLM enrich may drop them)
    if "get_chance" not in result:
        result.update(
            estimate_outcome_chances(
                int(result.get("match_score") or 0),
                recommendation=str(result.get("recommendation") or ""),
                location_match=bool(result.get("location_match", True)),
                experience_match=bool(result.get("experience_match", True)),
                matched_n=len(result.get("matched_skills") or []),
                missing_n=len(result.get("missing_skills") or []),
            )
        )
    result["match_level"] = result.get("recommendation") or result.get("match_level")
    log_activity(
        f"Match {result.get('match_score')}% ({result.get('match_level')}) — "
        f"Get chance {result.get('get_chance')}% · "
        f"Interview {result.get('interview_chance')}% · "
        f"Offer {result.get('offer_chance')}% "
        f"— {result.get('job_title')} @ {result.get('company')}",
        player=player,
        meta={
            "score": result.get("match_score"),
            "get_chance": result.get("get_chance"),
            "interview_chance": result.get("interview_chance"),
            "offer_chance": result.get("offer_chance"),
        },
    )
    return result
