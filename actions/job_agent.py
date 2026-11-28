"""
Job apply assistant — resume analysis, job search, match scoring, draft answers,
and open apply pages on LinkedIn / Naukri / Instahyre.

Design: assistive + transparent. Opens portals and prepares application packets.
Does NOT silent mass-submit applications (platform ToS / account safety).
"""

from __future__ import annotations

import json
import re
import sys
import webbrowser
from pathlib import Path
from urllib.parse import quote_plus


def _base_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).parent
    return Path(__file__).resolve().parent.parent


BASE_DIR = _base_dir()
JOB_DIR = BASE_DIR / "memory" / "jobs"
JOB_DIR.mkdir(parents=True, exist_ok=True)
RESUME_META = JOB_DIR / "resume.json"
PACKET_DIR = JOB_DIR / "packets"
PACKET_DIR.mkdir(parents=True, exist_ok=True)

PORTALS = {
    "linkedin":  "https://www.linkedin.com/jobs/search/?keywords={q}",
    "naukri":    "https://www.naukri.com/{q}-jobs",
    "instahyre": "https://www.instahyre.com/search-jobs/?q={q}",
    "indeed":    "https://www.indeed.com/jobs?q={q}",
    "wellfound": "https://wellfound.com/jobs?query={q}",
}


def _read_resume_text(path: str | Path) -> str:
    p = Path(path).expanduser()
    if not p.exists():
        raise FileNotFoundError(f"Resume not found: {p}")

    suffix = p.suffix.lower()
    if suffix in {".txt", ".md", ".csv", ".json"}:
        return p.read_text(encoding="utf-8", errors="ignore")

    if suffix == ".pdf":
        try:
            from pypdf import PdfReader
            reader = PdfReader(str(p))
            text = "\n".join((page.extract_text() or "") for page in reader.pages)
            if text.strip():
                return text[:20000]
        except Exception as e:
            print(f"[JobAgent] pypdf failed: {e}")
        try:
            import subprocess
            out = subprocess.run(
                ["pdftotext", "-layout", str(p), "-"],
                capture_output=True, text=True, timeout=20
            )
            if out.returncode == 0 and out.stdout.strip():
                return out.stdout[:20000]
        except Exception:
            pass
        raw = p.read_bytes()
        text = re.findall(rb"[\x20-\x7E]{4,}", raw)
        return "\n".join(t.decode("ascii", errors="ignore") for t in text)[:20000]

    if suffix in {".docx"}:
        try:
            import zipfile
            with zipfile.ZipFile(p) as z:
                xml = z.read("word/document.xml").decode("utf-8", errors="ignore")
            return re.sub(r"<[^>]+>", " ", xml)
        except Exception as e:
            raise RuntimeError(f"Could not read DOCX: {e}")

    return p.read_text(encoding="utf-8", errors="ignore")


def _llm(prompt: str, system: str, max_tokens: int = 1200) -> str:
    from or_client import OpenRouterClient
    return OpenRouterClient().chat(
        prompt, system=system, max_tokens=max_tokens, temperature=0.35
    )


def _load_resume_profile() -> dict:
    if RESUME_META.exists():
        try:
            return json.loads(RESUME_META.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {}


def _save_resume_profile(data: dict) -> None:
    RESUME_META.write_text(json.dumps(data, indent=2), encoding="utf-8")


def _analyze_resume(path: str) -> dict:
    text = _read_resume_text(path)[:12000]
    prompt = (
        "Extract a structured job-seeker profile as JSON with keys:\n"
        "name, email, phone, location, title, years_experience, skills (list),\n"
        "summary (2 sentences), target_roles (list), education (list),\n"
        "keywords (list of ATS keywords).\n"
        "Resume text:\n"
        f"{text}"
    )
    raw = _llm(
        prompt,
        system="Return ONLY valid JSON. No markdown fences.",
        max_tokens=2000,
    )
    raw = raw.strip().removeprefix("```json").removeprefix("```").removesuffix("```").strip()
    try:
        profile = json.loads(raw)
    except Exception:
        profile = {
            "summary": raw[:800],
            "skills": [],
            "target_roles": [],
            "keywords": [],
            "raw_extract": True,
        }
    profile["resume_path"] = str(Path(path).expanduser().resolve())
    profile["resume_excerpt"] = text[:4000]
    _save_resume_profile(profile)
    return profile


def _search_query(profile: dict, role: str, location: str) -> str:
    bits = []
    if role:
        bits.append(role)
    elif profile.get("target_roles"):
        bits.append(profile["target_roles"][0])
    elif profile.get("title"):
        bits.append(profile["title"])
    else:
        bits.append("software engineer")
    if location:
        bits.append(location)
    elif profile.get("location"):
        bits.append(str(profile["location"]))
    skills = profile.get("skills") or []
    bits.extend([str(s) for s in skills[:3]])
    return " ".join(bits)


def _portal_url(portal: str, query: str) -> str:
    portal = portal.lower().strip()
    if portal == "naukri":
        slug = re.sub(r"[^a-z0-9]+", "-", query.lower()).strip("-")
        return PORTALS["naukri"].format(q=slug)
    tmpl = PORTALS.get(portal) or PORTALS["linkedin"]
    return tmpl.format(q=quote_plus(query))


def _match_jobs(profile: dict, role: str, notes: str = "") -> str:
    skills = ", ".join(profile.get("skills") or [])
    prompt = (
        f"You are a job-matching coach.\n"
        f"Candidate title: {profile.get('title','')}\n"
        f"Skills: {skills}\n"
        f"Target roles: {profile.get('target_roles', [])}\n"
        f"Desired role now: {role or '(from profile)'}\n"
        f"Extra notes: {notes}\n\n"
        "Return:\n"
        "1) Fit summary (3 bullets)\n"
        "2) Top 5 role titles to search\n"
        "3) ATS keywords to include\n"
        "4) Gaps to improve\n"
        "5) Tailored LinkedIn headline (1 line)\n"
        "Keep it voice-friendly and concise."
    )
    return _llm(prompt, system="Helpful career coach. Be specific and actionable.")


def _draft_application(profile: dict, job_title: str, company: str, jd: str) -> str:
    prompt = (
        f"Write an application packet for:\n"
        f"Role: {job_title}\nCompany: {company}\n"
        f"Job description:\n{jd[:5000]}\n\n"
        f"Candidate profile JSON:\n{json.dumps({k: profile.get(k) for k in ['name','title','skills','summary','years_experience','location']}, indent=2)}\n\n"
        "Include:\n"
        "A) Short cover letter (150-220 words)\n"
        "B) 5 bullet 'Why me' points mapped to JD\n"
        "C) 3 likely screening Q&A answers\n"
        "D) LinkedIn Easy Apply summary (3 lines)\n"
        "Tone: professional, confident, no fluff."
    )
    return _llm(prompt, system="Expert job application writer.", max_tokens=1800)


def job_agent(
    parameters: dict,
    response=None,
    player=None,
    speak=None,
) -> str:
    """
    Actions:
      set_resume | analyze | search | match | draft | apply_assist | status
    Platforms: linkedin | naukri | instahyre | indeed | wellfound | all
    """
    action = (parameters.get("action") or "search").strip().lower()
    platform = (parameters.get("platform") or "linkedin").strip().lower()
    role = (parameters.get("role") or parameters.get("job_title") or "").strip()
    location = (parameters.get("location") or "").strip()
    company = (parameters.get("company") or "").strip()
    jd = (parameters.get("job_description") or parameters.get("jd") or "").strip()
    resume_path = (parameters.get("resume_path") or parameters.get("file_path") or "").strip()
    open_browser = parameters.get("open_browser", True)
    if isinstance(open_browser, str):
        open_browser = open_browser.lower() not in {"false", "0", "no"}

    try:
        profile = _load_resume_profile()

        if action in {"set_resume", "analyze"}:
            if not resume_path:
                return "Provide resume_path (PDF/DOCX/TXT) first."
            profile = _analyze_resume(resume_path)
            msg = (
                f"Resume loaded for {profile.get('name') or 'you'}. "
                f"Title: {profile.get('title') or 'n/a'}. "
                f"Skills: {', '.join((profile.get('skills') or [])[:8])}."
            )
            _log(player, msg)
            return msg + "\n\n" + json.dumps({
                "name": profile.get("name"),
                "title": profile.get("title"),
                "skills": profile.get("skills"),
                "target_roles": profile.get("target_roles"),
                "resume_path": profile.get("resume_path"),
            }, indent=2)

        if action == "status":
            if not profile:
                return "No resume profile saved. Call set_resume with resume_path."
            return json.dumps({
                "name": profile.get("name"),
                "title": profile.get("title"),
                "skills": profile.get("skills"),
                "resume_path": profile.get("resume_path"),
            }, indent=2)

        if not profile and resume_path:
            profile = _analyze_resume(resume_path)

        if action == "match":
            if not profile:
                return "Set a resume first (action=set_resume)."
            result = _match_jobs(profile, role, notes=jd)
            _log(player, "JOB: match ready")
            return result

        if action == "draft":
            if not profile:
                return "Set a resume first (action=set_resume)."
            job_title = parameters.get("job_title") or role or profile.get("title") or "Target Role"
            packet = _draft_application(profile, job_title, company or "Company", jd or "(JD not provided — use resume strengths)")
            safe = re.sub(r"[^a-zA-Z0-9_-]+", "_", f"{company}_{job_title}")[:60]
            out = PACKET_DIR / f"{safe or 'application'}.txt"
            out.write_text(packet, encoding="utf-8")
            msg = f"Application packet saved to {out}\n\n{packet}"
            _log(player, f"JOB: drafted {out.name}")
            return msg

        if action in {"search", "apply_assist"}:
            if not profile and not role:
                return "Provide a role, or set_resume first so I can search from your profile."

            query = _search_query(profile, role, location)
            opened = []
            portals = list(PORTALS.keys()) if platform in {"all", "*"} else [platform]
            for p in portals:
                if p not in PORTALS:
                    continue
                url = _portal_url(p, query)
                if open_browser:
                    webbrowser.open(url)
                opened.append(f"{p}: {url}")

            tips = ""
            if action == "apply_assist":
                tips = (
                    "\n\nApply assist mode:\n"
                    "1) Review listings in the opened tabs\n"
                    "2) Tell me a job title + company (+ paste JD) and say 'draft application'\n"
                    "3) I prepare cover letter / Easy Apply text — you submit (safer for accounts)\n"
                )
                if profile.get("resume_path"):
                    tips += f"4) Resume file ready at: {profile['resume_path']}\n"

            match_blurb = ""
            if profile:
                try:
                    match_blurb = "\n\n" + _match_jobs(profile, role or query, notes=location)
                except Exception as e:
                    match_blurb = f"\n\n(Match skipped: {e})"

            msg = (
                f"Job search ready for: {query}\n"
                + "\n".join(opened)
                + tips
                + match_blurb
            )
            _log(player, f"JOB: search {query}")
            return msg

        return (
            "Unknown action. Use: set_resume | analyze | search | match | draft | apply_assist | status"
        )

    except Exception as e:
        msg = f"Job agent failed: {e}"
        _log(player, msg)
        return msg


def _log(player, text: str) -> None:
    if player:
        try:
            player.write_log(f"JARVIS: {text}")
        except Exception:
            pass
