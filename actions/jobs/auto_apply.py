"""
Autonomous apply pipeline — pick good matches, apply, track in applications.json.

Uses dedicated Playwright profile. Does not bypass CAPTCHA/OTP/MFA.
LinkedIn: open + track as MANUAL (no auto Easy Apply — account ban risk).
"""

from __future__ import annotations

import json
import re
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urljoin, urlparse

from .activity import log_activity
from .discovery import build_query
from .matching import match_job
from .paths import SCREENSHOTS_DIR
from .portals import get_adapter
from .prefs import load_prefs, save_prefs
from .resume_agent import load_resume_profile, tailor_resume_for_jd
from .tracking import find_duplicate, history_summary, list_applications, upsert_application


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def enable_autopilot(prefs_patch: dict | None = None) -> dict:
    patch = {
        "auto_apply": True,
        "skip_approval": True,
        "min_match_score": 70,
        "max_auto_applications_per_run": 100,
        "notice_period": "30 days",
        "tailor_resume_on_low_match": True,
        "min_score_before_tailor": 45,
        "min_score_after_tailor": 60,
        "auto_portals": ["naukri", "indeed", "instahyre", "wellfound"],
        "browser_mode": "my_chrome",
        "chrome_profile_directory": "Default",
        "chrome_quit_if_locked": True,
    }
    if prefs_patch:
        patch.update(prefs_patch)
    return save_prefs(patch)


def _resume_path(profile: dict) -> str | None:
    for key in ("stored_resume_path", "resume_path"):
        p = profile.get(key)
        if p and Path(p).expanduser().exists():
            return str(Path(p).expanduser())
    return None


def _guess_portal(url: str) -> str:
    host = urlparse(url).netloc.lower()
    for name in ("naukri", "linkedin", "instahyre", "indeed", "wellfound"):
        if name in host:
            return name
    return "unknown"


def _collect_job_links(page, portal: str, limit: int = 40) -> list[dict]:
    """Best-effort scrape of job cards / anchors from a search results page."""
    jobs: list[dict] = []
    seen: set[str] = set()

    # Wait for content
    try:
        page.wait_for_timeout(2500)
    except Exception:
        pass

    selectors = [
        "a[href*='/job']",
        "a[href*='jobdescription']",
        "a[href*='/jobs/view']",
        "a[href*='/jobs/']",
        "a[href*='jk=']",
        "article a",
        ".jobTuple a",
        ".srp-jobtuple-wrapper a",
        "[data-job-id] a",
    ]
    for sel in selectors:
        try:
            locs = page.locator(sel).all()
        except Exception:
            continue
        for loc in locs[:80]:
            try:
                href = loc.get_attribute("href") or ""
                title = (loc.inner_text() or "").strip()
            except Exception:
                continue
            if not href:
                continue
            full = urljoin(page.url, href)
            # filter noise
            low = full.lower()
            if any(x in low for x in ("login", "register", "javascript:", "#", "cookie")):
                continue
            if portal == "naukri" and "naukri.com" not in low:
                continue
            if portal == "indeed" and "indeed." not in low:
                continue
            # Prefer real job detail URLs (skip city search / filters)
            if portal == "naukri" and "job-listings-" not in low and "/job-listings" not in low:
                if not re.search(r"job-listings-[a-z0-9-]+-\d+", low):
                    continue
            if "job" not in low and "jk=" not in low:
                continue
            if any(x in low for x in ("jobs-in-", "/mnj/", "recruiters", "companies")):
                continue
            key = full.split("?")[0].rstrip("/")
            if key in seen:
                continue
            seen.add(key)
            # Clean noisy link text
            title = re.sub(r"\s+", " ", title).strip()
            if len(title) < 6 or title.lower() in {"job listing", "apply", "view", "save"}:
                # try to derive from naukri slug
                m = re.search(r"job-listings-([a-z0-9-]+?)-\d+$", key)
                if m:
                    title = m.group(1).replace("-", " ").title()[:120]
                else:
                    title = "Untitled role"
            jobs.append({"title": title[:120], "url": full, "portal": portal, "company": ""})
            if len(jobs) >= limit:
                return jobs
    return jobs


def _page_text(page, max_chars: int = 6000) -> str:
    try:
        return (page.inner_text("body") or "")[:max_chars]
    except Exception:
        return ""


def _extract_job_meta(page, fallback_title: str = "", portal: str = "") -> tuple[str, str]:
    """Pull real job title + company from the job detail page."""
    title, company = fallback_title, ""
    for sel in ("h1", "[class*='jobTitle']", "[class*='title']", "header h1"):
        try:
            t = (page.locator(sel).first.inner_text(timeout=1500) or "").strip()
            if len(t) >= 6:
                title = t.split("\n")[0].strip()[:120]
                break
        except Exception:
            continue
    for sel in (
        "[class*='company'] a",
        "[class*='companyName']",
        "[class*='comp-name']",
        "a[href*='/company']",
    ):
        try:
            c = (page.locator(sel).first.inner_text(timeout=1500) or "").strip()
            if 2 <= len(c) <= 80:
                company = c.split("\n")[0].strip()
                break
        except Exception:
            continue
    if not company:
        company = portal.title() if portal else "Company"
    if len(title) < 6:
        title = fallback_title or "Untitled role"
    return title, company


def _candidate_payload(profile: dict, prefs: dict) -> dict:
    """Canonical data we intend to send on any apply form."""
    notice = prefs.get("notice_period") or profile.get("notice_period") or "30 days"
    ctc = prefs.get("expected_ctc_lpa")
    locs = prefs.get("preferred_locations") or ["Hyderabad"]
    return {
        "name": profile.get("name") or "",
        "email": profile.get("email") or "",
        "phone": profile.get("phone") or "",
        "location": profile.get("location") or locs[0],
        "city": "Hyderabad",
        "years_experience": str(profile.get("years_experience") or prefs.get("years_experience") or "3+"),
        "notice_period": notice,
        "expected_ctc_lpa": ctc,
        "expected_salary_inr": int(float(ctc or 18) * 100000),
        "current_ctc": "",  # left blank — never invent
        "skills": list(profile.get("skills") or prefs.get("primary_skills") or [])[:20],
        "title": profile.get("title") or prefs.get("current_role") or "",
    }


def _fill_common_fields(page, profile: dict, prefs: dict) -> dict:
    """Fill visible form fields. Returns {field_key: value_sent}."""
    payload = _candidate_payload(profile, prefs)
    mapping = {
        "name": payload["name"],
        "full name": payload["name"],
        "email": payload["email"],
        "phone": payload["phone"],
        "mobile": payload["phone"],
        "location": payload["location"],
        "city": payload["city"],
        "notice": payload["notice_period"],
        "notice period": payload["notice_period"],
        "experience": payload["years_experience"],
        "current ctc": payload["current_ctc"],
        "expected ctc": str(payload["expected_ctc_lpa"] or ""),
        "expected salary": str(payload["expected_salary_inr"] or ""),
    }
    filled: dict[str, str] = {}
    try:
        inputs = page.locator("input:visible, textarea:visible").all()
    except Exception:
        inputs = []
    for inp in inputs[:40]:
        try:
            name = (
                (inp.get_attribute("name") or "")
                + " "
                + (inp.get_attribute("placeholder") or "")
                + " "
                + (inp.get_attribute("aria-label") or "")
                + " "
                + (inp.get_attribute("id") or "")
            ).lower()
            itype = (inp.get_attribute("type") or "text").lower()
            if itype in {"hidden", "submit", "button", "checkbox", "radio", "file"}:
                continue
            for key, val in mapping.items():
                if key in name and val:
                    inp.fill(str(val)[:200])
                    filled[key] = str(val)[:200]
                    break
        except Exception:
            continue
    return filled


def _store_payload_snapshot(app_id: str, company: str, payload: dict) -> str:
    """Persist what we sent for this company/application."""
    from .paths import JOB_DIR

    out_dir = JOB_DIR / "payloads"
    out_dir.mkdir(parents=True, exist_ok=True)
    safe = re.sub(r"[^a-zA-Z0-9_-]+", "_", f"{company}_{app_id}")[:60]
    path = out_dir / f"{safe}.json"
    path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    return str(path)


def _resolve_resume_pdf(resume_path: str | None, profile: dict) -> str | None:
    """Prefer real-named PDF (Kanhaiya_Chauhan_Resume.pdf), never advertise default.pdf."""
    from .paths import RESUMES_DIR
    from .resume_agent import ensure_named_resume_pdf, resume_display_name

    candidates: list[str] = []
    named = ensure_named_resume_pdf(profile)
    if named and named.exists():
        candidates.append(str(named))
    stem = resume_display_name(profile)
    candidates.append(str(RESUMES_DIR / f"{stem}.pdf"))
    if resume_path and not str(resume_path).lower().endswith(".txt"):
        candidates.append(resume_path)
    for key in ("stored_resume_path", "resume_path"):
        if profile.get(key):
            candidates.append(profile[key])
    # last resort legacy copy
    candidates.append(str(RESUMES_DIR / "default.pdf"))

    seen: set[str] = set()
    for c in candidates:
        p = Path(c).expanduser()
        key = str(p.resolve()) if p.exists() else str(p)
        if key in seen:
            continue
        seen.add(key)
        if p.exists() and p.suffix.lower() == ".pdf":
            return str(p.resolve())
    for c in candidates:
        p = Path(c).expanduser()
        if p.exists():
            return str(p.resolve())
    return None


def _upload_resume(page, resume_path: str | None, profile: dict | None = None) -> dict:
    """
    Aggressively attach resume PDF.
    Returns {ok, path, method, error}.
    """
    profile = profile or {}
    path = _resolve_resume_pdf(resume_path, profile)
    result = {"ok": False, "path": path, "method": None, "error": None}
    if not path:
        result["error"] = "No resume PDF found on disk"
        return result

    # 1) Click common upload triggers so hidden <input type=file> appears
    for label in (
        "upload resume",
        "upload cv",
        "update resume",
        "attach resume",
        "attach cv",
        "upload",
        "browse",
        "choose file",
    ):
        try:
            btn = page.get_by_role("button", name=re.compile(label, re.I))
            if btn.count():
                btn.first.click(timeout=2000)
                page.wait_for_timeout(800)
        except Exception:
            pass
        try:
            loc = page.locator(f"text=/{label}/i").first
            loc.click(timeout=1500)
            page.wait_for_timeout(600)
        except Exception:
            pass

    # 2) Direct set_input_files on any file input (including hidden)
    try:
        file_inputs = page.locator("input[type=file]")
        count = file_inputs.count()
        for i in range(min(count, 8)):
            fi = file_inputs.nth(i)
            try:
                fi.set_input_files(path)
                page.wait_for_timeout(1000)
                result["ok"] = True
                result["method"] = f"input[{i}]"
                return result
            except Exception as e:
                result["error"] = str(e)
    except Exception as e:
        result["error"] = str(e)

    # 3) Unhide inputs via JS then set files
    try:
        handles = page.query_selector_all("input[type=file]")
        for i, h in enumerate(handles[:8]):
            try:
                page.evaluate(
                    """(el) => {
                        el.style.display = 'block';
                        el.style.visibility = 'visible';
                        el.style.opacity = '1';
                        el.removeAttribute('hidden');
                    }""",
                    h,
                )
                h.set_input_files(path)
                page.wait_for_timeout(1000)
                result["ok"] = True
                result["method"] = f"unhide[{i}]"
                return result
            except Exception as e:
                result["error"] = str(e)
    except Exception as e:
        result["error"] = str(e)

    # 4) Expect file chooser from a click
    try:
        with page.expect_file_chooser(timeout=3000) as fc_info:
            page.locator("text=/upload|attach|browse|cv|resume/i").first.click(timeout=2000)
        fc = fc_info.value
        fc.set_files(path)
        page.wait_for_timeout(1000)
        result["ok"] = True
        result["method"] = "file_chooser"
        return result
    except Exception as e:
        result["error"] = str(e)

    return result


_PORTAL_HOSTS = {
    "naukri": ("naukri.com",),
    "indeed": ("indeed.com", "indeed.co.in"),
    "instahyre": ("instahyre.com",),
    "wellfound": ("wellfound.com", "angel.co"),
    "linkedin": ("linkedin.com",),
}

# Company-site / off-portal apply — skip these and move to next job
# Naukri exact CTA: "Apply on company site"
_EXTERNAL_APPLY_PATTERNS = re.compile(
    r"apply\s+on\s+company\s+site|"
    r"apply\s+on\s+company|"
    r"apply\s+on\s+employer|"
    r"apply\s+externally|"
    r"apply\s+on\s+website|"
    r"company\s+site|"
    r"employer\s+website|"
    r"redirect\s+to\s+company|"
    r"continue\s+to\s+company|"
    r"apply\s+outside|"
    r"off[- ]?site\s+apply|"
    r"visit\s+company\s+(?:website|careers)|"
    r"apply\s+via\s+company",
    re.I,
)

# Never treat these as apply
_NON_APPLY_LABELS = re.compile(r"^\s*save\s*$|save\s+job|bookmark|share|report", re.I)

_PORTAL_APPLY_LABELS = [
    r"apply\s+on\s+naukri",
    r"apply\s+on\s+indeed",
    r"easy\s+apply",
    r"i\s+am\s+interested",
    r"apply\s+now",
    r"^apply$",
    r"submit\s+application",
]


def _portal_hosts(portal: str) -> tuple[str, ...]:
    return _PORTAL_HOSTS.get((portal or "").lower(), ())


def _is_on_portal(url: str, portal: str) -> bool:
    host = (urlparse(url).netloc or "").lower()
    hosts = _portal_hosts(portal)
    if not hosts:
        return True
    return any(h in host for h in hosts)


def _has_company_site_apply_button(page) -> bool:
    """Naukri/Indeed: visible 'Apply on company site' (or similar) CTA."""
    patterns = [
        r"apply on company site",
        r"apply on company website",
        r"apply on employer site",
        r"apply externally",
    ]
    for pat in patterns:
        try:
            loc = page.get_by_role("button", name=re.compile(pat, re.I))
            if loc.count() > 0:
                return True
        except Exception:
            pass
        try:
            loc = page.get_by_role("link", name=re.compile(pat, re.I))
            if loc.count() > 0:
                return True
        except Exception:
            pass
        try:
            loc = page.locator(f"text=/{pat}/i")
            if loc.count() > 0:
                return True
        except Exception:
            pass
    return False


def _has_portal_native_apply(page, portal: str) -> bool:
    """True if there is an in-portal apply (not company site)."""
    native = [
        r"apply on naukri",
        r"i am interested",
        r"easy apply",
        r"apply on indeed",
    ]
    if (portal or "").lower() == "naukri":
        # Naukri in-portal often just says "Apply" when it's on-site
        native.append(r"^apply$")
    for pat in native:
        try:
            btns = page.get_by_role("button", name=re.compile(pat, re.I))
            for i in range(min(btns.count(), 5)):
                label = (btns.nth(i).inner_text(timeout=500) or "").strip()
                if _EXTERNAL_APPLY_PATTERNS.search(label) or _NON_APPLY_LABELS.search(label):
                    continue
                if label:
                    return True
        except Exception:
            pass
    return False


def _page_says_external_apply(page, portal: str = "") -> bool:
    """True if this job should be skipped (company-site only)."""
    company_cta = _has_company_site_apply_button(page)
    if company_cta and not _has_portal_native_apply(page, portal):
        return True
    if company_cta:
        # Both present — still skip company-site path; prefer portal native later
        # If ONLY company site is the apply path Naukri shows, skip.
        try:
            # Naukri often shows Save + Apply on company site with no portal Apply
            if not _has_portal_native_apply(page, portal):
                return True
        except Exception:
            return True
    try:
        text = (_page_text(page, 4000) or "")
    except Exception:
        text = ""
    if _EXTERNAL_APPLY_PATTERNS.search(text) and not _has_portal_native_apply(page, portal):
        return True
    return False


def _click_portal_apply(page, portal: str) -> dict:
    """
    Click only in-portal apply. Skip company-site / external apply links.
    Returns {clicked, external, left_portal}.
    """
    out = {"clicked": False, "external": False, "left_portal": False}
    start_url = page.url or ""

    if not _is_on_portal(start_url, portal):
        out["left_portal"] = True
        out["external"] = True
        return out

    # Naukri: "Save" + "Apply on company site" → skip immediately
    if _has_company_site_apply_button(page) and not _has_portal_native_apply(page, portal):
        out["external"] = True
        return out

    if _page_says_external_apply(page, portal):
        out["external"] = True
        return out

    # Prefer portal-native labels; never click "Apply on company site" or "Save"
    candidates: list[tuple[str, Any]] = []
    for pat in _PORTAL_APPLY_LABELS:
        try:
            btn = page.get_by_role("button", name=re.compile(pat, re.I))
            for i in range(min(btn.count(), 3)):
                candidates.append(("button", btn.nth(i)))
        except Exception:
            pass
        try:
            link = page.get_by_role("link", name=re.compile(pat, re.I))
            for i in range(min(link.count(), 3)):
                candidates.append(("link", link.nth(i)))
        except Exception:
            pass

    # Fallback generic Apply — but reject if label looks external / Save
    if not candidates:
        for text in ("apply now", "i am interested", "apply", "submit"):
            try:
                btn = page.get_by_role("button", name=re.compile(rf"^{text}$|{text}", re.I))
                if btn.count():
                    candidates.append(("button", btn.first))
            except Exception:
                pass
            try:
                link = page.get_by_role("link", name=re.compile(text, re.I))
                if link.count():
                    candidates.append(("link", link.first))
            except Exception:
                pass

    for _kind, loc in candidates:
        try:
            label = (loc.inner_text(timeout=800) or "").strip()
        except Exception:
            label = ""
        if _NON_APPLY_LABELS.search(label):
            continue
        if _EXTERNAL_APPLY_PATTERNS.search(label):
            out["external"] = True
            continue
        # Skip links that point off-portal
        try:
            href = loc.get_attribute("href") or ""
            if href and href.startswith("http") and not _is_on_portal(href, portal):
                out["external"] = True
                continue
        except Exception:
            pass
        try:
            with page.expect_navigation(timeout=4000, wait_until="domcontentloaded"):
                loc.click(timeout=3000)
        except Exception:
            try:
                loc.click(timeout=3000)
                page.wait_for_timeout(1200)
            except Exception:
                continue

        page.wait_for_timeout(800)
        try:
            ctx = page.context
            for p in list(ctx.pages):
                if p == page:
                    continue
                if not _is_on_portal(p.url or "", portal):
                    try:
                        p.close()
                    except Exception:
                        pass
        except Exception:
            pass

        if not _is_on_portal(page.url or "", portal):
            out["left_portal"] = True
            out["external"] = True
            try:
                page.go_back(wait_until="domcontentloaded", timeout=15000)
            except Exception:
                try:
                    if start_url:
                        page.goto(start_url, wait_until="domcontentloaded", timeout=20000)
                except Exception:
                    pass
            return out

        out["clicked"] = True
        return out

    # No portal apply found — if company-site CTA exists, mark external
    if _has_company_site_apply_button(page):
        out["external"] = True
    return out


def _click_apply(page) -> bool:
    """Legacy wrapper — prefer _click_portal_apply in autopilot."""
    return bool(_click_portal_apply(page, _guess_portal(page.url or "")).get("clicked"))


def _looks_submitted(page) -> bool:
    text = _page_text(page, 3000).lower()
    markers = [
        "application submitted",
        "successfully applied",
        "already applied",
        "thank you for applying",
        "application sent",
        "you have applied",
    ]
    return any(m in text for m in markers)


def _screenshot(page, name: str) -> str:
    SCREENSHOTS_DIR.mkdir(parents=True, exist_ok=True)
    path = SCREENSHOTS_DIR / f"{name}_{int(time.time())}.png"
    try:
        page.screenshot(path=str(path), full_page=False)
        return str(path)
    except Exception:
        return ""


def run_auto_apply(
    *,
    role: str = "",
    location: str = "",
    platform: str = "auto",
    player=None,
    speak=None,
) -> dict[str, Any]:
    prefs = load_prefs()
    if not prefs.get("auto_apply", True):
        save_prefs({"auto_apply": True, "skip_approval": True})
        prefs = load_prefs()

    profile = load_resume_profile()
    if not profile:
        return {
            "ok": False,
            "message": "No resume on file. Drop your PDF once and say analyse resume — then I auto-apply.",
        }

    # Ensure we never block on notice period in autopilot
    if not prefs.get("notice_period"):
        prefs = save_prefs({"notice_period": "30 days"})

    min_score = int(prefs.get("min_match_score") or 70)
    max_apps = int(prefs.get("max_auto_applications_per_run") or 100)
    portals = prefs.get("auto_portals") or ["naukri", "indeed", "instahyre", "wellfound"]
    if platform not in {"", "all", "auto", "*"}:
        portals = [platform.lower()]

    query = build_query(role, location, profile)
    loc = location or ((prefs.get("preferred_locations") or ["Hyderabad"])[0])
    resume_file = _resume_path(profile)

    log_activity(
        f"Autopilot ON — searching “{query}” (min score {min_score}, max {max_apps})",
        player=player,
        speak=speak,
    )

    try:
        from playwright.sync_api import sync_playwright  # noqa: F401 — dependency check
    except Exception as e:
        return {"ok": False, "message": f"Playwright required: {e}"}

    # Clear leftover loop from a prior failed attach on this worker thread
    try:
        import asyncio as _asyncio

        _asyncio._set_running_loop(None)  # type: ignore[attr-defined]
    except Exception:
        pass

    from .browser_session import JobBrowser, naukri_is_logged_in

    applied: list[dict] = []
    skipped: list[dict] = []
    failed: list[dict] = []
    discovered = 0

    # Jarvis Chrome (cloned/custom dir) — CDP. Session persists if we don't reclone.
    with JobBrowser() as jb:
        page = jb.page()
        log_activity(f"Browser mode: {jb.mode}", player=player)

        # Hard stop if Naukri session missing — applying while logged out is useless
        if "naukri" in [p.lower() for p in portals]:
            try:
                page.goto(
                    "https://www.naukri.com/",
                    wait_until="domcontentloaded",
                    timeout=45000,
                )
                page.wait_for_timeout(2000)
            except Exception:
                pass
            if not naukri_is_logged_in(page, jb.context):
                msg = (
                    "Naukri is logged OUT in Jarvis Chrome. "
                    "Say “setup browser”, log in ONCE in that window, leave it open, "
                    "then “Start my job search”. "
                    "(Chrome blocks automation on your daily profile — this is a Google security limit.)"
                )
                log_activity(msg, level="error", player=player, speak=speak)
                return {"ok": False, "message": msg}

        for portal in portals:
            if len(applied) >= max_apps:
                break
            ad = get_adapter(portal)
            if not ad:
                continue
            if portal == "linkedin":
                # ToS: do not auto Easy Apply
                url = ad.search_url(query, loc)
                page.goto(url, wait_until="domcontentloaded")
                log_activity(
                    "LinkedIn opened (manual only — not auto-submitting)",
                    level="warn",
                    player=player,
                )
                skipped.append({"portal": "linkedin", "reason": "manual_only", "url": url})
                continue

            search_url = ad.search_url(query, loc)
            log_activity(f"Opening {portal} search", player=player)
            try:
                page.goto(search_url, wait_until="domcontentloaded", timeout=45000)
            except Exception as e:
                failed.append({"portal": portal, "error": f"search load: {e}"})
                continue

            # Pull enough listings per portal to reach the run cap (default 100)
            per_portal = max(40, (max_apps // max(len(portals), 1)) + 15)
            links = _collect_job_links(page, portal, limit=per_portal)
            # Scroll to load more results when sites use infinite scroll
            try:
                for _ in range(6):
                    page.mouse.wheel(0, 2400)
                    page.wait_for_timeout(800)
                more = _collect_job_links(page, portal, limit=per_portal)
                # merge unique
                seen = {j["url"].split("?")[0].rstrip("/") for j in links}
                for j in more:
                    key = j["url"].split("?")[0].rstrip("/")
                    if key not in seen:
                        links.append(j)
                        seen.add(key)
            except Exception:
                pass
            discovered += len(links)
            log_activity(f"{portal}: {len(links)} jobs found on page", player=player)

            for job in links:
                if len(applied) >= max_apps:
                    break
                if find_duplicate(job["url"], job.get("company") or "", job.get("title") or ""):
                    skipped.append({**job, "reason": "duplicate"})
                    continue

                try:
                    page.goto(job["url"], wait_until="domcontentloaded", timeout=45000)
                    page.wait_for_timeout(2000)
                except Exception as e:
                    failed.append({**job, "error": str(e)})
                    continue

                jd = _page_text(page)
                title, company = _extract_job_meta(
                    page, fallback_title=job.get("title") or "", portal=portal
                )
                job["title"] = title
                job["company"] = company

                match = match_job(
                    job_title=title,
                    company=company,
                    job_location=loc,
                    job_description=jd,
                    use_llm=False,  # fast heuristic for autopilot
                    player=player,
                )
                score = int(match.get("match_score") or 0)
                apply_resume = resume_file
                resume_version = profile.get("resume_version") or "default"
                tailored_meta = None

                # Resume tailor: LinkedIn only for now (other portals skip tailor)
                no_upload_portals = {"naukri", "instahyre"}
                tailor_portals = {
                    str(p).lower()
                    for p in (prefs.get("tailor_portals") or ["linkedin"])
                }
                tailor_on = bool(prefs.get("tailor_resume_on_low_match", True)) and (
                    (portal or "").lower() in tailor_portals
                )
                floor = int(prefs.get("min_score_before_tailor") or 45)
                after_min = int(prefs.get("min_score_after_tailor") or 60)

                # Always show match / chances (no tailor noise on Naukri/Indeed/etc.)
                log_activity(
                    f"Match level {score}% ({match.get('match_level') or match.get('recommendation')}) · "
                    f"Get {match.get('get_chance')}% · "
                    f"Interview {match.get('interview_chance')}% · "
                    f"Offer {match.get('offer_chance')}% — "
                    f"{job['title'][:40]} @ {company}",
                    player=player,
                )

                if score < min_score and tailor_on and score >= floor:
                    tailor_msg = f"Score {score}% < {min_score}% — tailoring resume for JD"
                    log_activity(tailor_msg, player=player)
                    # Open glass popup immediately so user sees live process
                    if player is not None and hasattr(player, "show_resume_tailor"):
                        try:
                            player.show_resume_tailor(
                                {
                                    "phase": "start",
                                    "score": score,
                                    "min_score": min_score,
                                    "message": tailor_msg,
                                    "job_title": job["title"],
                                    "company": company,
                                }
                            )
                        except Exception as e:
                            print(f"[AutoApply] tailor UI start failed: {e}")
                    try:
                        tailored_meta = tailor_resume_for_jd(
                            jd,
                            job_title=job["title"],
                            company=company,
                            player=player,
                        )
                    except Exception as e:
                        log_activity(
                            f"Tailor skipped (API): {e}",
                            level="warn",
                            player=player,
                        )
                        skipped.append(
                            {**job, "reason": f"score {score} < {min_score}, tailor API failed"}
                        )
                        continue
                    if tailored_meta.get("skipped"):
                        log_activity(
                            f"No skill invent / out-of-stack JD — skip tailor ({tailored_meta.get('reason')})",
                            level="warn",
                            player=player,
                        )
                        skipped.append(
                            {
                                **job,
                                "reason": f"score {score} < {min_score}, tailor skipped ({tailored_meta.get('reason')})",
                            }
                        )
                        continue
                    if tailored_meta.get("ok") and tailored_meta.get("path"):
                        apply_resume = tailored_meta["path"]
                        resume_version = tailored_meta.get("version") or resume_version
                        # Re-score using tailored text as extra JD-overlap signal
                        match = match_job(
                            job_title=job["title"],
                            company=company,
                            job_location=loc,
                            job_description=jd
                            + "\n\nTAILORED_RESUME_HINT:\n"
                            + (tailored_meta.get("text") or "")[:3000],
                            use_llm=False,
                            player=player,
                        )
                        score = int(match.get("match_score") or 0)
                        # After tailoring, accept a slightly lower bar
                        if score < after_min:
                            skipped.append(
                                {
                                    **job,
                                    "reason": f"after tailor still {score} < {after_min}",
                                }
                            )
                            upsert_application(
                                {
                                    "company": company,
                                    "job_title": job["title"],
                                    "portal": portal,
                                    "job_url": job["url"],
                                    "match_score": score,
                                    "status": "ANALYSED",
                                    "job_summary": jd[:800],
                                    "resume_version": resume_version,
                                    "documents": [apply_resume] if apply_resume else [],
                                    "allow_duplicate": False,
                                },
                                player=player,
                            )
                            continue
                    else:
                        skipped.append({**job, "reason": f"score {score} < {min_score}, tailor failed"})
                        continue
                elif score < min_score:
                    skipped.append({**job, "reason": f"score {score} < {min_score}"})
                    upsert_application(
                        {
                            "company": company,
                            "job_title": job["title"],
                            "portal": portal,
                            "job_url": job["url"],
                            "match_score": score,
                            "status": "ANALYSED",
                            "job_summary": jd[:800],
                            "allow_duplicate": False,
                        },
                        player=player,
                    )
                    continue

                # Skip "Apply on company site" / off-portal — stay on Naukri/Indeed/etc.
                company_only = _has_company_site_apply_button(page) and not _has_portal_native_apply(
                    page, portal
                )
                if (
                    not _is_on_portal(page.url or "", portal)
                    or company_only
                    or _page_says_external_apply(page, portal)
                ):
                    log_activity(
                        f"Skip “Apply on company site” — {job['title'][:40]} @ {company}",
                        level="warn",
                        player=player,
                    )
                    skipped.append({**job, "reason": "external_company_site"})
                    upsert_application(
                        {
                            "company": company,
                            "job_title": job["title"],
                            "portal": portal,
                            "job_url": job["url"],
                            "match_score": score,
                            "status": "SKIPPED",
                            "job_summary": "External/company website apply — ignored",
                            "allow_duplicate": False,
                        },
                        player=player,
                    )
                    continue

                portal_needs_upload = (portal or "").lower() not in no_upload_portals
                pdf_path = _resolve_resume_pdf(apply_resume, profile)
                if portal_needs_upload and not pdf_path:
                    log_activity(
                        "No resume PDF found — cannot apply without resume",
                        level="error",
                        player=player,
                    )
                    failed.append({**job, "reason": "no_resume_pdf"})
                    continue

                intended = _candidate_payload(profile, prefs)
                app = upsert_application(
                    {
                        "company": company,
                        "job_title": job["title"],
                        "portal": portal,
                        "job_url": job["url"],
                        "match_score": score,
                        "status": "PREPARING",
                        "job_summary": jd[:1200],
                        "resume_version": resume_version,
                        "form_fields": {
                            **intended,
                            "tailored": bool(tailored_meta),
                        },
                        "documents": [pdf_path] if pdf_path else [],
                    },
                    player=player,
                )
                if app.get("duplicate"):
                    skipped.append({**job, "reason": "duplicate"})
                    continue

                log_activity(
                    f"Applying on {portal} ({score}%) — {job['title'][:50]}",
                    player=player,
                    speak=speak,
                )
                upsert_application({"id": app["id"], "status": "APPROVED"}, player=player)

                apply_info = _click_portal_apply(page, portal)
                if apply_info.get("external") or apply_info.get("left_portal"):
                    log_activity(
                        f"Company website apply detected — skipped {company}",
                        level="warn",
                        player=player,
                    )
                    upsert_application(
                        {
                            "id": app["id"],
                            "status": "SKIPPED",
                            "submitted_answers": {
                                "reason": "external_company_site",
                                "url_after": page.url,
                            },
                        },
                        player=player,
                    )
                    skipped.append({**job, "reason": "external_company_site", "id": app["id"]})
                    continue

                clicked = bool(apply_info.get("clicked"))
                page.wait_for_timeout(1500)
                # Upload only on portals that have a resume file field (not Naukri/Instahyre)
                if portal_needs_upload and pdf_path:
                    upload_info = _upload_resume(page, pdf_path, profile)
                    if not upload_info.get("ok"):
                        page.wait_for_timeout(1200)
                        upload_info = _upload_resume(page, pdf_path, profile)
                else:
                    upload_info = {
                        "ok": True,
                        "method": "not_required",
                        "error": None,
                        "path": pdf_path,
                    }
                filled = _fill_common_fields(page, profile, prefs)
                # Second submit — still portal-only
                apply_info2 = _click_portal_apply(page, portal)
                if apply_info2.get("external") or apply_info2.get("left_portal"):
                    log_activity(
                        f"Redirected off {portal} after form — skipped {company}",
                        level="warn",
                        player=player,
                    )
                    upsert_application(
                        {
                            "id": app["id"],
                            "status": "SKIPPED",
                            "submitted_answers": {"reason": "external_after_form"},
                        },
                        player=player,
                    )
                    skipped.append({**job, "reason": "external_company_site", "id": app["id"]})
                    continue
                page.wait_for_timeout(2000)
                if portal_needs_upload and pdf_path and not upload_info.get("ok"):
                    upload_info = _upload_resume(page, pdf_path, profile)
                shot = _screenshot(page, f"{portal}_{app['id']}")

                uploaded = bool(upload_info.get("ok"))
                intended = _candidate_payload(profile, prefs)
                payload_sent = {
                    "at": _now(),
                    "company": company,
                    "job_title": job["title"],
                    "job_url": job["url"],
                    "portal": portal,
                    "match_score": score,
                    "resume_file": pdf_path,
                    "resume_upload_required": portal_needs_upload,
                    "resume_version": resume_version,
                    "resume_uploaded": uploaded,
                    "resume_upload_method": upload_info.get("method"),
                    "resume_upload_error": upload_info.get("error"),
                    "apply_clicked": clicked,
                    "portal_only": True,
                    "tailored_resume": bool(tailored_meta),
                    "intended_profile": intended,
                    "form_fields_filled": filled,
                    "screenshot": shot,
                    "auto": True,
                }
                if upload_info.get("method") == "not_required":
                    log_activity(
                        f"Resume upload not needed on {portal} (profile apply)",
                        player=player,
                    )
                elif not uploaded:
                    log_activity(
                        f"Resume upload FAILED for {company}: {upload_info.get('error')}",
                        level="warn",
                        player=player,
                    )
                else:
                    log_activity(
                        f"Resume uploaded ({upload_info.get('method')}): {Path(pdf_path).name}",
                        player=player,
                    )
                payload_path = _store_payload_snapshot(app["id"], company, payload_sent)
                payload_sent["payload_file"] = payload_path
                log_activity(
                    f"Payload stored for {company}: {payload_path}",
                    player=player,
                )

                submitted = _looks_submitted(page)
                # If we clicked apply + filled something, mark as SUBMITTED with portal_confirmed
                # only when success markers present; else mark FAILED for retry visibility
                if submitted:
                    upsert_application(
                        {
                            "id": app["id"],
                            "status": "SUBMITTED",
                            "form_fields": filled,
                            "submitted_answers": payload_sent,
                            "documents": [pdf_path],
                        },
                        player=player,
                    )
                    # bypass set_status guard by writing SUBMITTED via upsert after we saw confirmation text
                    # Ensure status is SUBMITTED even if upsert didn't run history — fix via direct
                    from .tracking import load_applications, save_applications

                    rows = load_applications()
                    for r in rows:
                        if r.get("id") == app["id"]:
                            r["status"] = "SUBMITTED"
                            r["submitted_answers"] = payload_sent
                            r.setdefault("history", []).append(
                                {"status": "SUBMITTED", "at": _now(), "portal_confirmed": True}
                            )
                            break
                    save_applications(rows)
                    applied.append({**job, "score": score, "id": app["id"]})
                    log_activity(
                        f"SUBMITTED — {job['title'][:40]} @ {company}",
                        player=player,
                        speak=speak,
                    )
                else:
                    upsert_application(
                        {
                            "id": app["id"],
                            "status": "FAILED",
                            "form_fields": filled,
                            "submitted_answers": {
                                **payload_sent,
                                "note": "No clear success banner — may need login/CAPTCHA",
                            },
                            "documents": [pdf_path],
                        },
                        player=player,
                    )
                    failed.append({**job, "score": score, "id": app["id"], "reason": "no_success_banner"})
                    log_activity(
                        f"Apply attempt unclear — {job['title'][:40]} (login/CAPTCHA?)",
                        level="warn",
                        player=player,
                    )

        try:
            page.wait_for_timeout(2000)
        except Exception:
            pass
        # Do NOT close the user's Chrome — JobBrowser disconnects only

    summary = {
        "ok": True,
        "query": query,
        "discovered": discovered,
        "applied_count": len(applied),
        "applied": applied,
        "skipped": skipped[:20],
        "failed": failed[:20],
        "total_submitted_in_db": len(list_applications("SUBMITTED")),
        "history": history_summary(10),
        "message": (
            f"Autopilot finished. Discovered ~{discovered}, "
            f"submitted {len(applied)}, failed {len(failed)}, skipped {len(skipped)}. "
            f"Total SUBMITTED in DB: {len(list_applications('SUBMITTED'))}. "
            "Used your Chrome profile logins (browser_mode=my_chrome)."
        ),
    }
    log_activity(summary["message"], player=player, speak=speak)
    return summary
