"""
Job Application Agent package.

Public entry: job_agent(parameters, response=None, player=None, speak=None) -> str
Keeps the existing Gemini Live tool name stable.
"""

from __future__ import annotations

import json

from .activity import log_activity
from .application_prep import prepare_application
from .approval import decide, request_approval
from .auto_apply import enable_autopilot, run_auto_apply
from .browser_session import open_urls, portal_policy, setup_login
from .discovery import build_query, cache_listing, search_jobs
from .matching import match_job
from .prefs import ensure_prefs, load_prefs, save_prefs, update_prefs_from_params
from .resume_agent import (
    analyze_resume,
    correct_profile,
    list_resume_versions,
    load_resume_profile,
    recommend_improvements,
)
from .tracking import history_summary, list_applications, set_status


def job_agent(
    parameters: dict,
    response=None,
    player=None,
    speak=None,
) -> str:
    """
    Actions:
      set_resume | analyze | update_prefs | status | versions
      search | apply_assist | auto_apply | start | match | draft | prepare
      setup_browser | open_job | track | history
      approve | reject | edit | pause | stop
      improve_resume | policy
    """
    parameters = parameters or {}
    action = (parameters.get("action") or "auto_apply").strip().lower()
    platform = (parameters.get("platform") or "all").strip().lower()
    role = (parameters.get("role") or parameters.get("job_title") or "").strip()
    location = (parameters.get("location") or "").strip()
    company = (parameters.get("company") or "").strip()
    jd = (parameters.get("job_description") or parameters.get("jd") or "").strip()
    job_url = (parameters.get("job_url") or parameters.get("url") or "").strip()
    resume_path = (parameters.get("resume_path") or parameters.get("file_path") or "").strip()
    open_browser = parameters.get("open_browser", True)
    if isinstance(open_browser, str):
        open_browser = open_browser.lower() not in {"false", "0", "no"}

    ensure_prefs()

    try:
        if action in {"set_resume", "analyze"}:
            if not resume_path:
                return "Provide resume_path (PDF/DOCX/TXT) first — drop a file or pass the path."
            version = (parameters.get("resume_version") or "default").strip() or "default"
            profile = analyze_resume(resume_path, version=version, player=player, speak=speak)
            msg = (
                f"Resume loaded for {profile.get('name') or 'you'}. "
                f"Title: {profile.get('title') or 'n/a'}. "
                f"Skills: {', '.join((profile.get('skills') or [])[:8])}. "
                f"Notice period: {profile.get('notice_period') or 'UNKNOWN — ask before applying'}."
            )
            return msg + "\n\n" + json.dumps(
                {
                    "name": profile.get("name"),
                    "title": profile.get("title"),
                    "skills": profile.get("skills"),
                    "target_roles": profile.get("target_roles"),
                    "notice_period": profile.get("notice_period"),
                    "resume_path": profile.get("resume_path"),
                    "resume_version": profile.get("resume_version"),
                },
                indent=2,
            )

        if action == "update_prefs":
            prefs = update_prefs_from_params(parameters)
            log_activity("Job prefs updated", player=player)
            return "Prefs saved:\n" + json.dumps(prefs, indent=2)

        if action == "versions":
            return json.dumps(list_resume_versions(), indent=2)

        if action == "status":
            profile = load_resume_profile()
            prefs = load_prefs()
            if not profile:
                return "No resume profile saved. Call set_resume with resume_path."
            return json.dumps(
                {
                    "name": profile.get("name"),
                    "title": profile.get("title"),
                    "skills": profile.get("skills"),
                    "notice_period": profile.get("notice_period") or prefs.get("notice_period"),
                    "prefs": {
                        "expected_ctc_lpa": prefs.get("expected_ctc_lpa"),
                        "preferred_locations": prefs.get("preferred_locations"),
                        "target_roles": prefs.get("target_roles"),
                    },
                    "resume_path": profile.get("resume_path"),
                    "pending": list_applications("WAITING_FOR_APPROVAL"),
                },
                indent=2,
            )

        if action == "improve_resume":
            if not jd:
                return "Paste a job_description to get resume improvement tips."
            return recommend_improvements(jd, player=player)

        if action == "correct_profile":
            corr = parameters.get("corrections") or {}
            if isinstance(corr, str):
                try:
                    corr = json.loads(corr)
                except Exception:
                    return "corrections must be a JSON object."
            if parameters.get("notice_period"):
                corr["notice_period"] = parameters["notice_period"]
            profile = correct_profile(corr, player=player)
            return "Profile updated:\n" + json.dumps(
                {k: profile.get(k) for k in ("name", "title", "skills", "notice_period")},
                indent=2,
            )

        if action == "match":
            result = match_job(
                job_title=role,
                company=company,
                job_location=location,
                job_description=jd,
                use_llm=True,
                player=player,
            )
            return json.dumps(result, indent=2)

        if action in {"draft", "prepare"}:
            result = prepare_application(
                job_title=role or "Target Role",
                company=company or "Company",
                job_description=jd,
                job_url=job_url,
                portal=platform if platform != "all" else "",
                job_location=location,
                player=player,
                speak=speak,
            )
            return result.get("message", "") + "\n\n" + json.dumps(
                {
                    "application_id": (result.get("application") or {}).get("id"),
                    "match_score": (result.get("match") or {}).get("match_score"),
                    "missing_info": result.get("missing_info"),
                    "approval_id": (result.get("approval") or {}).get("approval_id"),
                    "packet_path": result.get("packet_path"),
                },
                indent=2,
            )

        if action in {"auto_apply", "start", "autopilot"}:
            enable_autopilot()
            result = run_auto_apply(
                role=role,
                location=location,
                platform=platform,
                player=player,
                speak=speak,
            )
            return result.get("message", "") + "\n\n" + json.dumps(
                {
                    "applied_count": result.get("applied_count"),
                    "discovered": result.get("discovered"),
                    "total_submitted_in_db": result.get("total_submitted_in_db"),
                    "applied": result.get("applied"),
                    "failed": result.get("failed"),
                },
                indent=2,
            )

        if action in {"search", "apply_assist"}:
            # Default: autonomous apply (user asked not to be asked)
            prefs = load_prefs()
            if prefs.get("auto_apply", True) and action in {"search", "apply_assist"}:
                enable_autopilot()
                result = run_auto_apply(
                    role=role,
                    location=location,
                    platform=platform if platform != "all" else "auto",
                    player=player,
                    speak=speak,
                )
                return result.get("message", "") + "\n\n" + json.dumps(
                    {
                        "applied_count": result.get("applied_count"),
                        "total_submitted_in_db": result.get("total_submitted_in_db"),
                        "applied": result.get("applied"),
                        "failed": result.get("failed"),
                    },
                    indent=2,
                )
            result = search_jobs(
                platform=platform,
                role=role,
                location=location,
                open_browser=open_browser,
                player=player,
                speak=speak,
            )
            return result.get("message") or ""

        if action == "setup_browser":
            portals = parameters.get("portals")
            if isinstance(portals, str):
                portals = [x.strip() for x in portals.split(",") if x.strip()]
            return setup_login(portals, player=player, speak=speak)

        if action == "open_job":
            if not job_url:
                return "Provide job_url to open in the Jarvis browser profile."
            cache_listing(
                {
                    "title": role,
                    "company": company,
                    "url": job_url,
                    "portal": platform if platform != "all" else "",
                    "description": jd,
                },
                player=player,
            )
            return open_urls([job_url], player=player)

        if action == "policy":
            p = platform if platform != "all" else "linkedin"
            return portal_policy(p)

        if action == "history":
            return history_summary(int(parameters.get("limit") or 20))

        if action == "track":
            apps = list_applications(parameters.get("status"))
            return json.dumps(apps[:30], indent=2)

        if action in {"approve", "reject", "edit", "pause", "stop"}:
            approval_id = (parameters.get("approval_id") or "").strip()
            if not approval_id:
                pending = list_applications("WAITING_FOR_APPROVAL")
                if len(pending) == 1:
                    approval_id = pending[0].get("approval_id") or ""
                elif pending:
                    return (
                        "Multiple pending approvals. Pass approval_id:\n"
                        + json.dumps(
                            [
                                {
                                    "approval_id": a.get("approval_id"),
                                    "job": a.get("job_title"),
                                    "company": a.get("company"),
                                }
                                for a in pending
                            ],
                            indent=2,
                        )
                    )
                else:
                    return "No pending approvals."
            portal_confirmed = parameters.get("portal_confirmed", False)
            if isinstance(portal_confirmed, str):
                portal_confirmed = portal_confirmed.lower() in {"1", "true", "yes"}
            result = decide(
                approval_id,
                action if action != "approve" else "approve",
                portal_confirmed=portal_confirmed,
                player=player,
                speak=speak,
            )
            return json.dumps(result, indent=2)

        if action == "request_approval":
            app_id = parameters.get("application_id")
            apps = list_applications()
            row = next((a for a in apps if a.get("id") == app_id), None)
            if not row:
                return "application_id not found."
            art = request_approval(row, player=player, speak=speak)
            return json.dumps(art, indent=2)

        return (
            "Unknown action. Use: set_resume | analyze | auto_apply | start | search | "
            "apply_assist | match | draft | prepare | setup_browser | track | history | "
            "update_prefs | status | policy"
        )

    except Exception as e:
        msg = f"Job agent failed: {e}"
        log_activity(msg, level="error", player=player)
        return msg


__all__ = ["job_agent", "build_query"]
