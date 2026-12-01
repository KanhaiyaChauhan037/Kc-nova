"""Prepare application packets — never invent answers; ask when unknown."""

from __future__ import annotations

import json
import re
from pathlib import Path

from .activity import log_activity
from .approval import request_approval
from .matching import match_job
from .paths import PACKET_DIR
from .prefs import load_prefs
from .resume_agent import load_resume_profile
from .tracking import set_status, upsert_application


def _llm(prompt: str, system: str, max_tokens: int = 1800) -> str:
    from or_client import OpenRouterClient

    return OpenRouterClient().chat(
        prompt, system=system, max_tokens=max_tokens, temperature=0.35
    )


def prepare_application(
    *,
    job_title: str = "",
    company: str = "",
    job_description: str = "",
    job_url: str = "",
    portal: str = "",
    job_location: str = "",
    player=None,
    speak=None,
) -> dict:
    profile = load_resume_profile()
    prefs = load_prefs()
    if not profile:
        return {"error": "Set a resume first (action=set_resume)."}

    notice = prefs.get("notice_period") or profile.get("notice_period")
    missing: list[str] = []
    if not notice:
        missing.append("notice_period")

    match = match_job(
        job_title=job_title,
        company=company,
        job_location=job_location,
        job_description=job_description,
        use_llm=True,
        player=player,
    )

    safe_profile = {
        k: profile.get(k)
        for k in (
            "name",
            "email",
            "phone",
            "location",
            "title",
            "years_experience",
            "skills",
            "summary",
            "education",
            "experience",
            "projects",
        )
    }
    safe_profile["expected_ctc_lpa"] = prefs.get("expected_ctc_lpa")
    safe_profile["preferred_locations"] = prefs.get("preferred_locations")
    safe_profile["notice_period"] = notice  # may be None

    prompt = (
        "Prepare job application materials using ONLY the candidate profile.\n"
        "If information is missing (especially notice period), put it in missing_fields "
        "and leave the answer blank — NEVER invent.\n\n"
        f"Profile JSON:\n{json.dumps(safe_profile, indent=2)}\n\n"
        f"Role: {job_title}\nCompany: {company}\nPortal: {portal}\nURL: {job_url}\n"
        f"JD:\n{job_description[:5500]}\n\n"
        "Return JSON with keys:\n"
        "cover_letter, why_me (list), screening_qa (list of {q,a}), "
        "form_fields (object of likely form answers), missing_fields (list), "
        "easy_apply_summary (string).\n"
    )
    raw = _llm(
        prompt,
        system="Return ONLY valid JSON. Never fabricate employment or salary facts.",
        max_tokens=2200,
    )
    raw = raw.strip().removeprefix("```json").removeprefix("```").removesuffix("```").strip()
    try:
        packet = json.loads(raw)
    except Exception:
        packet = {
            "cover_letter": raw[:1500],
            "why_me": [],
            "screening_qa": [],
            "form_fields": {},
            "missing_fields": missing,
            "easy_apply_summary": "",
        }

    for m in packet.get("missing_fields") or []:
        if m not in missing:
            missing.append(m)
    if not notice and "notice_period" not in missing:
        missing.append("notice_period")
    packet["missing_fields"] = missing

    # Strip invented notice if model filled it without source
    if not notice:
        ff = packet.get("form_fields") or {}
        for k in list(ff.keys()):
            if "notice" in k.lower():
                ff[k] = ""
                missing.append(k)
        packet["form_fields"] = ff

    docs = []
    if profile.get("stored_resume_path"):
        docs.append(profile["stored_resume_path"])
    elif profile.get("resume_path"):
        docs.append(profile["resume_path"])

    safe = re.sub(r"[^a-zA-Z0-9_-]+", "_", f"{company}_{job_title}")[:60]
    out = PACKET_DIR / f"{safe or 'application'}.json"
    out.write_text(json.dumps(packet, indent=2), encoding="utf-8")
    txt = PACKET_DIR / f"{safe or 'application'}.txt"
    txt.write_text(
        f"Cover letter:\n{packet.get('cover_letter','')}\n\n"
        f"Why me:\n" + "\n".join(f"- {x}" for x in (packet.get("why_me") or [])) + "\n\n"
        f"Missing: {missing}\n",
        encoding="utf-8",
    )

    app = upsert_application(
        {
            "company": company,
            "job_title": job_title,
            "portal": portal,
            "job_url": job_url,
            "resume_version": profile.get("resume_version") or prefs.get("active_resume_version"),
            "match_score": match.get("match_score"),
            "status": "PREPARING",
            "job_summary": (job_description or "")[:1200],
            "submitted_answers": {
                "cover_letter": packet.get("cover_letter"),
                "screening_qa": packet.get("screening_qa"),
                "easy_apply_summary": packet.get("easy_apply_summary"),
            },
            "form_fields": packet.get("form_fields") or {},
            "missing_info": missing,
            "documents": docs,
        },
        player=player,
    )
    set_status(app["id"], "PREPARING", player=player)

    log_activity(
        f"Application prepared — packet {out.name}",
        player=player,
        meta={"application_id": app["id"]},
    )

    approval = None
    # Autopilot: never block on questions / approval dialogs
    if prefs.get("auto_apply") or prefs.get("skip_approval"):
        upsert_application({"id": app["id"], "status": "APPROVED"}, player=player)
        log_activity(
            f"Autopilot approved — {job_title} @ {company}",
            player=player,
            speak=speak,
        )
        msg_tail = "Autopilot mode: approved automatically (no questions)."
    elif missing:
        log_activity(
            f"Missing info before approval: {', '.join(missing)}",
            level="warn",
            player=player,
            speak=speak,
        )
        msg_tail = f"Missing: {', '.join(missing)}."
    else:
        approval = request_approval(app, player=player, speak=speak)
        msg_tail = "Waiting for your approval."

    return {
        "application": app,
        "match": match,
        "packet_path": str(out),
        "packet": packet,
        "missing_info": missing,
        "approval": approval,
        "message": (
            f"Prepared application for {job_title} @ {company}. "
            f"Match {match.get('match_score')}% ({match.get('recommendation')}). "
            + msg_tail
        ),
    }
