"""Resume Intelligence — extract, version, correct. Resume is source of truth."""

from __future__ import annotations

import json
import re
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .activity import log_activity
from .paths import RESUME_META, RESUMES_DIR
from .prefs import load_prefs, save_prefs


def read_resume_text(path: str | Path) -> str:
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
            print(f"[ResumeAgent] pypdf failed: {e}")
        try:
            import subprocess

            out = subprocess.run(
                ["pdftotext", "-layout", str(p), "-"],
                capture_output=True,
                text=True,
                timeout=20,
            )
            if out.returncode == 0 and out.stdout.strip():
                return out.stdout[:20000]
        except Exception:
            pass
        raw = p.read_bytes()
        chunks = re.findall(rb"[\x20-\x7E]{4,}", raw)
        return "\n".join(t.decode("ascii", errors="ignore") for t in chunks)[:20000]

    if suffix == ".docx":
        try:
            import zipfile

            with zipfile.ZipFile(p) as z:
                xml = z.read("word/document.xml").decode("utf-8", errors="ignore")
            return re.sub(r"<[^>]+>", " ", xml)
        except Exception as e:
            raise RuntimeError(f"Could not read DOCX: {e}") from e

    return p.read_text(encoding="utf-8", errors="ignore")


def _llm(prompt: str, system: str, max_tokens: int = 2000) -> str:
    from or_client import OpenRouterClient

    return OpenRouterClient().chat(
        prompt, system=system, max_tokens=max_tokens, temperature=0.2
    )


def _parse_json(raw: str) -> dict:
    raw = raw.strip().removeprefix("```json").removeprefix("```").removesuffix("```").strip()
    try:
        data = json.loads(raw)
        if isinstance(data, dict):
            return data
    except Exception:
        pass
    # salvage nested JSON inside a string field
    m = re.search(r"\{[\s\S]*\}", raw)
    if m:
        try:
            data = json.loads(m.group(0))
            if isinstance(data, dict):
                return data
        except Exception:
            pass
    return {}


def load_resume_profile() -> dict:
    if RESUME_META.exists():
        try:
            data = json.loads(RESUME_META.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                # heal corrupted prior extract (summary was whole JSON string)
                if data.get("raw_extract") and isinstance(data.get("summary"), str):
                    nested = _parse_json(data["summary"])
                    if nested.get("name") or nested.get("skills"):
                        nested["resume_path"] = data.get("resume_path") or nested.get("resume_path")
                        nested["resume_excerpt"] = data.get("resume_excerpt") or ""
                        nested.pop("raw_extract", None)
                        save_resume_profile(nested)
                        return nested
                return data
        except Exception:
            pass
    return {}


def save_resume_profile(data: dict) -> None:
    RESUME_META.write_text(json.dumps(data, indent=2), encoding="utf-8")


def _slug_person_name(name: str) -> str:
    name = re.sub(r"[^A-Za-z0-9]+", "_", (name or "").strip())
    return name.strip("_") or ""


def resume_display_name(profile: dict | None = None, src: Path | None = None) -> str:
    """Human resume filename stem, e.g. Kanhaiya_Chauhan_Resume — never 'default'."""
    profile = profile or load_resume_profile() or {}
    name = (profile.get("name") or "").strip()
    if not name and src is not None:
        stem = re.sub(r"[\(\)\d]+", " ", src.stem)
        stem = re.sub(r"(?i)resume|cv", " ", stem)
        name = re.sub(r"[_\-]+", " ", stem).strip()
    if not name:
        name = "Kanhaiya Chauhan"
    slug = _slug_person_name(name)
    if not slug.lower().endswith("resume"):
        slug = f"{slug}_Resume"
    return slug


def ensure_named_resume_pdf(profile: dict | None = None) -> Path | None:
    """
    Ensure resumes/ holds Kanhaiya_Chauhan_Resume.pdf (real name),
    migrating away from default.pdf when needed.
    """
    profile = profile or load_resume_profile() or {}
    RESUMES_DIR.mkdir(parents=True, exist_ok=True)
    stem = resume_display_name(profile)
    named = RESUMES_DIR / f"{stem}.pdf"

    sources: list[Path] = []
    for key in ("stored_resume_path", "resume_path"):
        raw = profile.get(key)
        if raw:
            sources.append(Path(raw).expanduser())
    sources.append(RESUMES_DIR / "default.pdf")

    if named.exists():
        return named

    for src in sources:
        if src.exists() and src.suffix.lower() == ".pdf":
            if src.resolve() != named.resolve():
                shutil.copy2(src, named)
            meta = {
                "version": stem,
                "original_name": src.name,
                "stored_path": str(named),
                "source_path": str(src.resolve()),
                "saved_at": datetime.now(timezone.utc).isoformat(),
                "display_name": stem,
            }
            (RESUMES_DIR / f"{stem}.meta.json").write_text(
                json.dumps(meta, indent=2), encoding="utf-8"
            )
            return named
    return named if named.exists() else None


def _store_version_copy(src: Path, version: str) -> Path:
    RESUMES_DIR.mkdir(parents=True, exist_ok=True)
    # Prefer real-name PDF instead of default.pdf
    if src.suffix.lower() == ".pdf" and version in {"default", "active", ""}:
        version = resume_display_name(src=src)
    dest = RESUMES_DIR / f"{version}{src.suffix.lower()}"
    shutil.copy2(src, dest)
    meta = {
        "version": version,
        "original_name": src.name,
        "stored_path": str(dest),
        "source_path": str(src.resolve()),
        "saved_at": datetime.now(timezone.utc).isoformat(),
        "display_name": version,
    }
    (RESUMES_DIR / f"{version}.meta.json").write_text(
        json.dumps(meta, indent=2), encoding="utf-8"
    )
    return dest


def _allowed_skill_bank(profile: dict, resume_text: str = "") -> set[str]:
    """Exact skills the candidate already has — tailor may only use these tech terms."""
    bank: set[str] = set()
    for s in profile.get("skills") or []:
        if isinstance(s, str) and s.strip():
            bank.add(s.strip())
    for s in profile.get("keywords") or []:
        if isinstance(s, str) and s.strip():
            bank.add(s.strip())
    # Pull common tech tokens already present in the resume text (whitelist source)
    known = re.findall(
        r"\b(?:React(?:\s*Native|\.js)?|Next\.js|Node\.js|Express\.js|MongoDB|"
        r"PostgreSQL|TypeScript|JavaScript|Redux(?:\s*Toolkit)?|Firebase|"
        r"Tailwind(?:\s*CSS)?|Material\s*UI|Storybook|ShadCN|AWS(?:\s*Lambda)?|"
        r"Jenkins|Playwright|Selenium|Jest|Vitest|Socket\.io|Shopify|"
        r"WooCommerce|HTML5|CSS3|REST(?:\s*APIs?)?|CI/?CD|Agora|GTM|GA4|"
        r"MERN|Java|NoSQL|GitHub|Git)\b",
        resume_text or "",
        flags=re.I,
    )
    for k in known:
        bank.add(k.strip())
    return bank


def _jd_allows_tailor(job_title: str, job_description: str, profile: dict) -> tuple[bool, str]:
    """
    Only tailor when JD is in candidate domains:
    MERN / React / Node / AI / GenAI / overlapping real skills.
    """
    blob = f"{job_title}\n{job_description}".lower()
    domain_hits = [
        "mern",
        "react",
        "react native",
        "react.js",
        "next.js",
        "node",
        "node.js",
        "mongodb",
        "express",
        "full stack",
        "fullstack",
        "front end",
        "frontend",
        "javascript",
        "typescript",
        "ai ",
        " gen ai",
        "genai",
        "generative ai",
        "llm",
        "machine learning",
    ]
    if any(d.strip() in blob for d in domain_hits):
        return True, "domain_match"

    skills = [str(s).lower() for s in (profile.get("skills") or []) if s]
    overlap = [s for s in skills if len(s) >= 3 and s in blob]
    if len(overlap) >= 2:
        return True, f"skill_overlap:{','.join(overlap[:5])}"
    return False, "jd_outside_stack"


def _strip_unknown_tech(text: str, allowed: set[str]) -> str:
    """Remove bullet fragments that inject tech not in the allow-list (best-effort)."""
    if not text or not allowed:
        return text
    allowed_l = {a.lower() for a in allowed}
    # Also allow common non-tech words freely
    suspicious = re.compile(
        r"\b([A-Z][A-Za-z0-9.+#]{2,}(?:\s(?:JS|Native|CSS|UI|Toolkit|Lambda))?)\b"
    )
    out_lines = []
    for ln in text.splitlines():
        techs = suspicious.findall(ln)
        bad = []
        for t in techs:
            tl = t.lower()
            if tl in {"the", "and", "for", "with", "india", "hyderabad", "present"}:
                continue
            if any(tl == a or tl in a or a in tl for a in allowed_l):
                continue
            # Allow person/company-ish capitalized words in experience headers
            if re.search(r"\b(Pvt|Ltd|Inc|LLC|Engineer|Developer|Summary|Skills)\b", ln):
                continue
            bad.append(t)
        # If a skills-ish line introduces many unknown tech tokens, drop those tokens
        if bad and re.search(r"(?i)skill|tech|stack|proficien", ln):
            cleaned = ln
            for b in bad:
                cleaned = re.sub(rf"\b{re.escape(b)}\b,?\s*", "", cleaned)
            cleaned = re.sub(r"[,|/]\s*[,|/]", ",", cleaned).strip(" ,|/")
            if cleaned:
                out_lines.append(cleaned)
            continue
        out_lines.append(ln)
    return "\n".join(out_lines)


def list_resume_versions() -> list[dict]:
    out = []
    for meta in sorted(RESUMES_DIR.glob("*.meta.json")):
        try:
            out.append(json.loads(meta.read_text(encoding="utf-8")))
        except Exception:
            continue
    return out


def analyze_resume(
    path: str,
    *,
    version: str = "default",
    player=None,
    speak=None,
) -> dict:
    """Extract structured profile. Never invent notice_period / salary."""
    src = Path(path).expanduser().resolve()
    text = read_resume_text(src)[:12000]
    # Store under real name (Kanhaiya_Chauhan_Resume.pdf), not default.pdf
    if version in {"default", "active", ""}:
        version = resume_display_name(src=src)
    stored = _store_version_copy(src, version)

    prefs = load_prefs()
    prompt = (
        "Extract a structured job-seeker profile as JSON with keys:\n"
        "name, email, phone, location, title, years_experience, skills (list),\n"
        "summary (2 sentences), target_roles (list), education (list),\n"
        "projects (list of {name, stack, highlights}),\n"
        "experience (list of {company, title, start, end, highlights}),\n"
        "keywords (list of ATS keywords),\n"
        "notice_period (string or null — ONLY if explicitly stated in resume),\n"
        "expected_ctc (string or null — ONLY if explicitly stated).\n"
        "CRITICAL: Do NOT invent skills, employers, dates, salary, or notice period.\n"
        "If unknown, use null or empty list.\n"
        "Resume text:\n"
        f"{text}"
    )
    raw = _llm(prompt, system="Return ONLY valid JSON. No markdown fences.", max_tokens=2500)
    profile = _parse_json(raw)
    if not profile:
        profile = {
            "summary": text[:500],
            "skills": list(prefs.get("primary_skills") or []),
            "target_roles": list(prefs.get("target_roles") or []),
            "keywords": [],
            "notice_period": None,
            "parse_warning": "LLM JSON parse failed — used resume excerpt + prefs skills",
        }

    # Name from resume header if model missed it
    if not profile.get("name"):
        m = re.search(r"(?im)^\s*([A-Z][A-Za-z]+(?:\s+[A-Z][A-Za-z]+){1,3})\s*$", text[:400])
        if m:
            profile["name"] = m.group(1).strip()
        else:
            profile["name"] = "Kanhaiya Chauhan"

    # Never invent notice period
    if not profile.get("notice_period"):
        profile["notice_period"] = prefs.get("notice_period")  # may still be None

    # Merge prefs as editable overlays (do not overwrite resume skills with empty)
    if not profile.get("skills"):
        profile["skills"] = list(prefs.get("primary_skills") or [])
    if not profile.get("target_roles"):
        profile["target_roles"] = list(prefs.get("target_roles") or [])
    if not profile.get("years_experience"):
        profile["years_experience"] = prefs.get("years_experience") or "3+"

    # Re-store under final real name after we know profile["name"]
    final_version = resume_display_name(profile, src)
    if final_version != version or not (RESUMES_DIR / f"{final_version}{src.suffix.lower()}").exists():
        stored = _store_version_copy(src, final_version)
        version = final_version

    profile["resume_path"] = str(src)
    profile["stored_resume_path"] = str(stored)
    profile["resume_version"] = version
    profile["resume_file_name"] = Path(stored).name
    profile["resume_excerpt"] = text[:4000]
    profile["prefs_overlay"] = {
        "expected_ctc_lpa": prefs.get("expected_ctc_lpa"),
        "preferred_locations": prefs.get("preferred_locations"),
        "notice_period": profile.get("notice_period"),
    }
    save_resume_profile(profile)
    save_prefs({"active_resume_version": version})

    log_activity(
        f"Resume analysed — {profile.get('name') or 'candidate'} "
        f"({len(profile.get('skills') or [])} skills)",
        player=player,
        speak=speak,
        meta={"version": version, "path": str(stored)},
    )
    return profile


def correct_profile(corrections: dict, player=None) -> dict:
    """Manual corrections — user overrides win; still never invent notice_period."""
    profile = load_resume_profile()
    if not profile:
        raise ValueError("No resume profile to correct. Run set_resume first.")
    for key, val in corrections.items():
        if val is None:
            continue
        if key == "notice_period" and str(val).strip().lower() in {"", "unknown", "n/a"}:
            profile["notice_period"] = None
            continue
        profile[key] = val
    save_resume_profile(profile)
    log_activity("Resume profile corrected manually", player=player, meta={"keys": list(corrections)})
    return profile


def recommend_improvements(job_description: str, player=None) -> str:
    profile = load_resume_profile()
    if not profile:
        return "Set a resume first."
    # Use only verified profile fields
    safe = {
        k: profile.get(k)
        for k in (
            "name",
            "title",
            "years_experience",
            "skills",
            "summary",
            "projects",
            "experience",
            "education",
        )
    }
    prompt = (
        "Recommend resume improvements for this JD using ONLY the candidate profile.\n"
        "Do not invent experience. If a gap exists, say so clearly.\n\n"
        f"Profile:\n{json.dumps(safe, indent=2)}\n\n"
        f"Job description:\n{job_description[:6000]}\n\n"
        "Return: 5 concrete bullet improvements + 5 ATS keywords to add if true."
    )
    out = _llm(prompt, system="Honest resume coach. Never fabricate.", max_tokens=1200)
    log_activity("Resume improvement tips ready", player=player)
    return out


def tailor_resume_for_jd(
    job_description: str,
    *,
    job_title: str = "",
    company: str = "",
    player=None,
) -> dict:
    """
    Light rewrite for JD emphasis using ONLY real skills already on the resume.
    - No new tech skills
    - Only runs for MERN/React/Node/AI/GenAI (or clear skill overlap)
    - Non-tech wording (summary soft language) may be tightened
    Upload file = real named PDF (Kanhaiya_Chauhan_Resume.pdf), never default.pdf
    """
    profile = load_resume_profile()
    if not profile:
        return {"ok": False, "error": "No resume profile. Analyse resume first."}

    if not profile.get("name"):
        profile["name"] = "Kanhaiya Chauhan"
        save_resume_profile(profile)

    excerpt = profile.get("resume_excerpt") or ""
    if profile.get("resume_path"):
        try:
            excerpt = read_resume_text(profile["resume_path"])[:12000] or excerpt
        except Exception:
            pass

    allowed = _allowed_skill_bank(profile, excerpt)
    ok_domain, reason = _jd_allows_tailor(job_title, job_description, profile)
    if not ok_domain:
        named = ensure_named_resume_pdf(profile)
        return {
            "ok": False,
            "skipped": True,
            "reason": reason,
            "error": f"Skip tailor — JD not in MERN/AI/overlap stack ({reason})",
            "path": str(named) if named else None,
        }

    safe = {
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
            "projects",
            "experience",
            "education",
            "keywords",
        )
    }
    allowed_list = sorted(allowed)
    prompt = (
        "Rewrite this resume for ATS emphasis. PLAIN TEXT ONLY.\n"
        "HARD RULES:\n"
        f"- Candidate real name MUST stay exactly: {profile.get('name')}\n"
        "- Do NOT add ANY technology/skill that is not in ALLOWED_SKILLS.\n"
        "- Do NOT invent employers, titles, dates, certifications, or projects.\n"
        "- You MAY reorder bullets and rephrase NON-TECH wording (leadership, impact, soft skills).\n"
        "- You MAY highlight ALLOWED_SKILLS that also appear in the JD.\n"
        "- If the JD asks for a skill not in ALLOWED_SKILLS, leave it out — never fake it.\n"
        "- Keep contact details and company names unchanged.\n\n"
        f"ALLOWED_SKILLS:\n{json.dumps(allowed_list)}\n\n"
        f"Target role: {job_title}\nCompany: {company}\n\n"
        f"Profile JSON:\n{json.dumps(safe, indent=2)}\n\n"
        f"Original resume text:\n{excerpt[:9000]}\n\n"
        f"Job description:\n{job_description[:5500]}\n"
    )
    text = _llm(
        prompt,
        system=(
            "Expert ATS editor. Never fabricate skills. "
            "Only emphasize skills from ALLOWED_SKILLS. Plain text only."
        ),
        max_tokens=2500,
    ).strip()
    if text.startswith("```"):
        text = text.strip("`").removeprefix("text").strip()

    text = _strip_unknown_tech(text, allowed)
    # Force real name at top if model drifted
    real_name = profile.get("name") or "Kanhaiya Chauhan"
    if real_name.lower() not in text[:200].lower():
        text = f"{real_name}\n{text}"

    RESUMES_DIR.mkdir(parents=True, exist_ok=True)
    person = resume_display_name(profile)
    slug = re.sub(r"[^a-zA-Z0-9_-]+", "_", f"{company}_{job_title}")[:40] or "role"
    version = f"{person}_tailored_{slug}_{datetime.now(timezone.utc).strftime('%Y%m%d%H%M%S')}"
    out_txt = RESUMES_DIR / f"{version}.txt"
    out_txt.write_text(text, encoding="utf-8")

    # Upload the real named PDF — never default.pdf
    named_pdf = ensure_named_resume_pdf(profile)
    upload_path = str(named_pdf) if named_pdf and named_pdf.exists() else str(out_txt)
    if profile.get("stored_resume_path") != upload_path and named_pdf:
        profile["stored_resume_path"] = str(named_pdf)
        profile["resume_file_name"] = named_pdf.name
        save_resume_profile(profile)

    from .resume_diff import compute_resume_diff

    diff = compute_resume_diff(
        excerpt,
        text,
        job_title=job_title,
        company=company,
        job_description=job_description,
        allowed_skills=allowed,
    )
    meta = {
        "version": version,
        "job_title": job_title,
        "company": company,
        "stored_path": upload_path,
        "upload_file_name": Path(upload_path).name,
        "txt_path": str(out_txt),
        "saved_at": datetime.now(timezone.utc).isoformat(),
        "tailored": True,
        "tailor_reason": reason,
        "diff_summary": diff.get("summary"),
        "emphasized_keywords": diff.get("emphasized_keywords"),
    }
    (RESUMES_DIR / f"{version}.meta.json").write_text(
        json.dumps(meta, indent=2), encoding="utf-8"
    )
    log_activity(
        f"Resume tailored (no new skills) for {job_title or 'role'} @ {company or 'company'} "
        f"— upload {Path(upload_path).name}",
        player=player,
        meta={"version": version, "path": upload_path},
    )

    payload = {
        "phase": "stream",
        "version": version,
        "job_title": job_title,
        "company": company,
        "path": upload_path,
        "txt_path": str(out_txt),
        "upload_file_name": Path(upload_path).name,
        "message": f"Tailor complete — streaming word-by-word changes for {company or 'role'}",
        **diff,
    }
    if player is not None:
        for attr in ("show_resume_tailor", "request_resume_tailor_preview"):
            fn = getattr(player, attr, None)
            if callable(fn):
                try:
                    fn(payload)
                except Exception as e:
                    print(f"[ResumeAgent] UI tailor preview failed: {e}")
                break

    return {
        "ok": True,
        "version": version,
        "path": upload_path,
        "upload_file_name": Path(upload_path).name,
        "text": text[:4000],
        "diff": diff,
        "tailored_skills_hint": list(profile.get("skills") or [])[:20],
    }
