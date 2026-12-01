"""Human approval gate — never submit without explicit confirmation."""

from __future__ import annotations

import hashlib
import json
import uuid
from datetime import datetime, timezone
from typing import Any

from .activity import log_activity
from .paths import APPROVALS_DIR
from .tracking import set_status, upsert_application


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def content_hash(payload: dict) -> str:
    blob = json.dumps(payload, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:16]


def build_preview(app: dict) -> dict[str, Any]:
    return {
        "application_id": app.get("id"),
        "company": app.get("company"),
        "job_title": app.get("job_title"),
        "job_url": app.get("job_url"),
        "portal": app.get("portal"),
        "job_summary": app.get("job_summary"),
        "match_score": app.get("match_score"),
        "resume_version": app.get("resume_version"),
        "form_fields": app.get("form_fields") or {},
        "submitted_answers": app.get("submitted_answers") or {},
        "missing_info": app.get("missing_info") or [],
        "documents": app.get("documents") or [],
        "status": app.get("status"),
        "content_hash": app.get("content_hash"),
        "actions": [
            "Approve & Submit",
            "Edit Application",
            "Reject Application",
            "Pause Agent",
            "Stop Agent",
        ],
        "note": "Approval is bound to this exact content_hash. Any change requires re-approval.",
    }


def request_approval(app_payload: dict, player=None, speak=None) -> dict:
    """Create WAITING_FOR_APPROVAL record + approval artifact."""
    preview_body = {
        "company": app_payload.get("company"),
        "job_title": app_payload.get("job_title"),
        "job_url": app_payload.get("job_url"),
        "form_fields": app_payload.get("form_fields") or {},
        "submitted_answers": app_payload.get("submitted_answers") or {},
        "documents": app_payload.get("documents") or [],
        "resume_version": app_payload.get("resume_version"),
    }
    ch = content_hash(preview_body)
    approval_id = str(uuid.uuid4())[:8]

    app_payload = {
        **app_payload,
        "status": "WAITING_FOR_APPROVAL",
        "approval_id": approval_id,
        "content_hash": ch,
    }
    row = upsert_application(app_payload, player=player)

    artifact = {
        "approval_id": approval_id,
        "application_id": row["id"],
        "created_at": _now(),
        "content_hash": ch,
        "preview": build_preview(row),
        "decision": None,
        "decided_at": None,
    }
    path = APPROVALS_DIR / f"{approval_id}.json"
    path.write_text(json.dumps(artifact, indent=2), encoding="utf-8")

    log_activity(
        f"Waiting for approval — {row.get('job_title')} @ {row.get('company')}",
        level="wait",
        player=player,
        speak=speak,
        meta={"approval_id": approval_id, "application_id": row["id"]},
    )

    # UI hook if available
    if player and hasattr(player, "request_job_approval"):
        try:
            preview = dict(artifact["preview"])
            preview["approval_id"] = approval_id
            player.request_job_approval(preview)
        except Exception:
            pass

    return artifact


def _load_approval(approval_id: str) -> dict:
    path = APPROVALS_DIR / f"{approval_id}.json"
    if not path.exists():
        raise FileNotFoundError(f"Approval not found: {approval_id}")
    return json.loads(path.read_text(encoding="utf-8"))


def _save_approval(data: dict) -> None:
    path = APPROVALS_DIR / f"{data['approval_id']}.json"
    path.write_text(json.dumps(data, indent=2), encoding="utf-8")


def decide(
    approval_id: str,
    decision: str,
    *,
    edited_payload: dict | None = None,
    portal_confirmed: bool = False,
    player=None,
    speak=None,
) -> dict:
    """
    decision: approve | reject | edit | pause | stop
    Approve alone does NOT submit — needs portal_confirmed for SUBMITTED.
    """
    decision = decision.strip().lower()
    art = _load_approval(approval_id)
    app_id = art["application_id"]

    if decision == "edit":
        if edited_payload:
            # content changed → invalidate prior approval
            merged = {"id": app_id, **edited_payload, "status": "PREPARING"}
            row = upsert_application(merged, player=player)
            new_art = request_approval(row, player=player, speak=speak)
            art["decision"] = "edit"
            art["decided_at"] = _now()
            _save_approval(art)
            return {
                "ok": True,
                "message": "Edits saved. New approval required.",
                "approval": new_art,
            }
        set_status(app_id, "PREPARING", player=player)
        return {"ok": True, "message": "Edit mode — update fields then request approval again."}

    if decision == "reject":
        set_status(app_id, "REJECTED", player=player)
        art["decision"] = "reject"
        art["decided_at"] = _now()
        _save_approval(art)
        log_activity("Application rejected by user", level="warn", player=player, speak=speak)
        return {"ok": True, "status": "REJECTED"}

    if decision == "pause":
        set_status(app_id, "PAUSED", player=player)
        art["decision"] = "pause"
        art["decided_at"] = _now()
        _save_approval(art)
        log_activity("Job agent paused", level="warn", player=player, speak=speak)
        return {"ok": True, "status": "PAUSED"}

    if decision == "stop":
        set_status(app_id, "PAUSED", player=player)
        art["decision"] = "stop"
        art["decided_at"] = _now()
        _save_approval(art)
        log_activity("Job agent stopped", level="warn", player=player, speak=speak)
        return {"ok": True, "status": "STOPPED"}

    if decision in {"approve", "approve_submit", "approve & submit"}:
        # Verify hash still matches current application content
        from .tracking import load_applications

        row = next((r for r in load_applications() if r.get("id") == app_id), None)
        if not row:
            raise KeyError(app_id)
        body = {
            "company": row.get("company"),
            "job_title": row.get("job_title"),
            "job_url": row.get("job_url"),
            "form_fields": row.get("form_fields") or {},
            "submitted_answers": row.get("submitted_answers") or {},
            "documents": row.get("documents") or [],
            "resume_version": row.get("resume_version"),
        }
        if content_hash(body) != art.get("content_hash"):
            log_activity(
                "Content changed since approval request — re-approval required",
                level="error",
                player=player,
            )
            return {
                "ok": False,
                "message": "Application content changed. Request approval again.",
                "requires_reapproval": True,
            }

        set_status(app_id, "APPROVED", player=player)
        art["decision"] = "approve"
        art["decided_at"] = _now()
        _save_approval(art)
        log_activity(
            "Approved by user — submit only after portal confirmation",
            player=player,
            speak=speak,
        )

        if portal_confirmed:
            set_status(app_id, "SUBMITTED", player=player, portal_confirmed=True)
            return {
                "ok": True,
                "status": "SUBMITTED",
                "message": "Marked submitted (portal confirmed).",
            }

        return {
            "ok": True,
            "status": "APPROVED",
            "message": (
                "Approved. Agent may proceed to submit in the browser. "
                "Status becomes SUBMITTED only after portal confirmation."
            ),
            "preview": build_preview(row),
        }

    raise ValueError(f"Unknown decision: {decision}")
