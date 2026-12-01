"""Activity timeline → UI log + local audit file."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any

from .paths import ACTIVITY_LOG


def _ts() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def log_activity(
    message: str,
    *,
    level: str = "info",
    player=None,
    speak=None,
    meta: dict[str, Any] | None = None,
) -> None:
    """Append to activity.jsonl and mirror to Jarvis UI."""
    entry = {"ts": _ts(), "level": level, "message": message, "meta": meta or {}}
    try:
        with ACTIVITY_LOG.open("a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    except Exception:
        pass

    mark = {"info": "✓", "warn": "!", "error": "✗", "wait": "…"}.get(level, "•")
    line = f"[{mark}] {message}"
    if player:
        try:
            player.write_log(f"JARVIS: JOB: {line}")
        except Exception:
            pass
    if speak and level in {"warn", "error", "wait"}:
        try:
            speak(message[:180])
        except Exception:
            pass
