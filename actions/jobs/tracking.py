"""Application tracking + duplicate detection (JSON store)."""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urlparse, urlunparse

from .activity import log_activity
from .paths import APPLICATIONS_FILE, STATUSES


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _norm_url(url: str) -> str:
    if not url:
        return ""
    try:
        p = urlparse(url.strip())
        # drop fragments & common tracking query noise lightly
        return urlunparse((p.scheme.lower(), p.netloc.lower(), p.path.rstrip("/"), "", "", ""))
    except Exception:
        return url.strip().lower()


def load_applications() -> list[dict]:
    if not APPLICATIONS_FILE.exists():
        return []
    try:
        data = json.loads(APPLICATIONS_FILE.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except Exception:
        return []


def save_applications(rows: list[dict]) -> None:
    APPLICATIONS_FILE.write_text(json.dumps(rows, indent=2), encoding="utf-8")


_GENERIC_TITLES = {
    "job listing",
    "job",
    "jobs",
    "apply",
    "view job",
    "naukri",
    "indeed",
}


def find_duplicate(job_url: str = "", company: str = "", job_title: str = "") -> dict | None:
    """Duplicate = same job URL. Title+company only if both are specific (not placeholders)."""
    nu = _norm_url(job_url)
    for row in load_applications():
        if nu and _norm_url(row.get("job_url") or "") == nu:
            return row
        title = (job_title or "").strip().lower()
        company_l = (company or "").strip().lower()
        # Avoid false dupes like "Job listing" @ "Naukri" for every card
        if title in _GENERIC_TITLES or company_l in {"naukri", "indeed", "instahyre", "wellfound", "linkedin"}:
            continue
        if (
            company
            and job_title
            and len(title) >= 8
            and (row.get("company") or "").lower() == company_l
            and (row.get("job_title") or "").lower() == title
            and row.get("status") not in {"REJECTED", "FAILED", "SKIPPED"}
        ):
            return row
    return None


def upsert_application(payload: dict, player=None) -> dict:
    rows = load_applications()
    app_id = payload.get("id")
    now = _now()

    if not app_id:
        dup = find_duplicate(
            payload.get("job_url") or "",
            payload.get("company") or "",
            payload.get("job_title") or "",
        )
        if dup and payload.get("allow_duplicate") is not True:
            log_activity(
                f"Duplicate application detected — {dup.get('job_title')} @ {dup.get('company')}",
                level="warn",
                player=player,
                meta={"id": dup.get("id")},
            )
            return {**dup, "duplicate": True}

        app_id = str(uuid.uuid4())[:8]
        row = {
            "id": app_id,
            "company": payload.get("company") or "",
            "job_title": payload.get("job_title") or "",
            "portal": payload.get("portal") or "",
            "job_url": payload.get("job_url") or "",
            "resume_version": payload.get("resume_version") or "default",
            "match_score": payload.get("match_score"),
            "application_date": now,
            "submitted_answers": payload.get("submitted_answers") or {},
            "status": payload.get("status") or "DISCOVERED",
            "last_activity": now,
            "job_summary": payload.get("job_summary") or "",
            "form_fields": payload.get("form_fields") or {},
            "missing_info": payload.get("missing_info") or [],
            "documents": payload.get("documents") or [],
            "approval_id": payload.get("approval_id"),
            "content_hash": payload.get("content_hash"),
            "history": [{"status": payload.get("status") or "DISCOVERED", "at": now}],
        }
        rows.append(row)
        save_applications(rows)
        log_activity(
            f"Tracked {row['status']}: {row['job_title']} @ {row['company']}",
            player=player,
            meta={"id": app_id},
        )
        return row

    for i, row in enumerate(rows):
        if row.get("id") == app_id:
            for k, v in payload.items():
                if k in {"id", "history"} or v is None:
                    continue
                row[k] = v
            if payload.get("status") and payload["status"] in STATUSES:
                if row.get("status") != payload["status"]:
                    row.setdefault("history", []).append(
                        {"status": payload["status"], "at": now}
                    )
                row["status"] = payload["status"]
            row["last_activity"] = now
            rows[i] = row
            save_applications(rows)
            log_activity(
                f"Updated {row['status']}: {row.get('job_title')} ({app_id})",
                player=player,
                meta={"id": app_id},
            )
            return row

    raise KeyError(f"Application not found: {app_id}")


def set_status(app_id: str, status: str, player=None, **extra: Any) -> dict:
    if status not in STATUSES:
        raise ValueError(f"Invalid status {status}. Allowed: {STATUSES}")
    payload = {"id": app_id, "status": status, **extra}
    # Never mark SUBMITTED without confirmation flag
    if status == "SUBMITTED" and not extra.get("portal_confirmed"):
        raise ValueError(
            "Refusing SUBMITTED without portal_confirmed=true "
            "(must confirm portal success + user approval)."
        )
    return upsert_application(payload, player=player)


def list_applications(status: str | None = None) -> list[dict]:
    rows = load_applications()
    if status:
        rows = [r for r in rows if r.get("status") == status.upper()]
    return sorted(rows, key=lambda r: r.get("last_activity") or "", reverse=True)


def history_summary(limit: int = 20) -> str:
    rows = list_applications()[:limit]
    if not rows:
        return "No applications tracked yet."
    lines = []
    for r in rows:
        lines.append(
            f"- [{r.get('status')}] {r.get('job_title')} @ {r.get('company')} "
            f"| {r.get('portal')} | score={r.get('match_score')} | id={r.get('id')}"
        )
    return "Application history:\n" + "\n".join(lines)
