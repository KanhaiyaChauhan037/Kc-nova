"""Job discovery — portal search URLs, cache, dedupe."""

from __future__ import annotations

import json
import webbrowser
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urlparse

from .activity import log_activity
from .paths import JOBS_CACHE
from .portals import ADAPTERS, all_adapters, get_adapter
from .prefs import load_prefs
from .resume_agent import load_resume_profile
from .tracking import upsert_application


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def build_query(role: str = "", location: str = "", profile: dict | None = None) -> str:
    profile = profile or load_resume_profile()
    prefs = load_prefs()
    bits: list[str] = []
    if role:
        bits.append(role)
    elif prefs.get("target_roles"):
        bits.append(prefs["target_roles"][0])
    elif profile.get("target_roles"):
        bits.append(profile["target_roles"][0])
    elif profile.get("title"):
        bits.append(str(profile["title"]).split("|")[0].strip())
    else:
        bits.append("Software Engineer")

    loc = location
    if not loc and prefs.get("preferred_locations"):
        loc = prefs["preferred_locations"][0]
    if loc:
        bits.append(loc)

    skills = profile.get("skills") or prefs.get("primary_skills") or []
    bits.extend([str(s) for s in skills[:2]])
    return " ".join(bits)


def _load_cache() -> list[dict]:
    if not JOBS_CACHE.exists():
        return []
    try:
        data = json.loads(JOBS_CACHE.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except Exception:
        return []


def _save_cache(rows: list[dict]) -> None:
    JOBS_CACHE.write_text(json.dumps(rows, indent=2), encoding="utf-8")


def dedupe_jobs(jobs: list[dict]) -> list[dict]:
    seen: set[str] = set()
    out = []
    for j in jobs:
        key = (j.get("url") or "").split("?")[0].lower().rstrip("/")
        if not key:
            key = f"{(j.get('company') or '').lower()}::{(j.get('title') or '').lower()}"
        if key in seen:
            continue
        seen.add(key)
        out.append(j)
    return out


def search_jobs(
    *,
    platform: str = "all",
    role: str = "",
    location: str = "",
    open_browser: bool = True,
    player=None,
    speak=None,
) -> dict[str, Any]:
    profile = load_resume_profile()
    prefs = load_prefs()
    query = build_query(role, location, profile)
    loc = location or ((prefs.get("preferred_locations") or [""])[0])

    if platform in {"all", "*"}:
        adapters = all_adapters()
    else:
        ad = get_adapter(platform)
        adapters = [ad] if ad else []

    if not adapters:
        return {"error": f"Unknown platform: {platform}", "query": query}

    opened: list[dict] = []
    for ad in adapters:
        url = ad.search_url(query, loc if ad.name != "naukri" else "")
        item = {
            "portal": ad.name,
            "title": f"Search: {query}",
            "company": "",
            "url": url,
            "location": loc,
            "discovered_at": _now(),
            "manual_assisted": ad.manual_assisted,
            "automation_allowed": ad.automation_allowed,
            "notes": ad.notes(),
        }
        opened.append(item)
        if open_browser:
            # LinkedIn & others: system browser for search is OK;
            # dedicated profile used later for apply prep
            webbrowser.open(url)

    cache = dedupe_jobs(_load_cache() + opened)
    _save_cache(cache[-200:])

    log_activity(
        f"Job search completed — {len(opened)} portal(s) for “{query}”",
        player=player,
        speak=speak,
        meta={"portals": [x["portal"] for x in opened]},
    )

    lines = [f"Search query: {query}", "Opened:"]
    for o in opened:
        tag = "MANUAL" if o["manual_assisted"] else "ASSIST"
        lines.append(f"  [{tag}] {o['portal']}: {o['url']}")
        if o.get("notes"):
            lines.append(f"       {o['notes']}")

    ctc = prefs.get("expected_ctc_lpa")
    np = prefs.get("notice_period") or profile.get("notice_period")
    lines.append(
        f"\nFilters (prefs): CTC≈{ctc} LPA | locations={prefs.get('preferred_locations')} "
        f"| notice_period={'ASK USER' if not np else np}"
    )
    if not np:
        lines.append(
            "Notice period unknown — ask me before answering portal forms. Never assume."
        )

    return {
        "query": query,
        "results": opened,
        "message": "\n".join(lines),
        "count": len(opened),
    }


def cache_listing(job: dict, player=None) -> dict:
    """Store a concrete job the user found / pasted."""
    rows = _load_cache()
    rows.append({**job, "discovered_at": _now()})
    rows = dedupe_jobs(rows)
    _save_cache(rows)
    app = upsert_application(
        {
            "company": job.get("company") or "",
            "job_title": job.get("title") or job.get("job_title") or "",
            "portal": job.get("portal") or _guess_portal(job.get("url") or ""),
            "job_url": job.get("url") or job.get("job_url") or "",
            "status": "DISCOVERED",
            "job_summary": (job.get("description") or "")[:1000],
        },
        player=player,
    )
    log_activity(
        f"Job cached — {app.get('job_title')} @ {app.get('company')}",
        player=player,
    )
    return app


def _guess_portal(url: str) -> str:
    host = urlparse(url).netloc.lower()
    for name in ADAPTERS:
        if name in host:
            return name
    return "unknown"
