"""Compute visual resume tailor deltas for the assistant glass popup."""

from __future__ import annotations

import difflib
import re
from typing import Any


def _lines(text: str) -> list[str]:
    return [ln.rstrip() for ln in (text or "").splitlines() if ln.strip()]


def _tokenize_skills(text: str) -> set[str]:
    raw = re.findall(r"[A-Za-z][A-Za-z0-9.+#\-]{1,24}", text or "")
    stop = {
        "and", "the", "with", "for", "from", "this", "that", "your", "have",
        "will", "work", "team", "years", "year", "using", "into", "over",
        "role", "job", "must", "should", "experience", "strong", "good",
    }
    out = set()
    for t in raw:
        low = t.lower()
        if low in stop or len(low) < 3:
            continue
        out.add(t if any(c.isupper() for c in t[1:]) else t.title())
    return out


def compute_resume_diff(
    original: str,
    tailored: str,
    *,
    job_title: str = "",
    company: str = "",
    job_description: str = "",
    allowed_skills: set[str] | None = None,
) -> dict[str, Any]:
    """Return structured + HTML diff for UI demo."""
    orig_lines = _lines(original)
    new_lines = _lines(tailored)

    matcher = difflib.SequenceMatcher(a=orig_lines, b=new_lines)
    added: list[str] = []
    removed: list[str] = []
    html_rows: list[str] = []

    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            for ln in new_lines[j1:j2]:
                html_rows.append(
                    f'<div class="eq">{_esc(ln)}</div>'
                )
        elif tag == "insert":
            for ln in new_lines[j1:j2]:
                added.append(ln)
                html_rows.append(
                    f'<div class="add"><span class="mark">＋</span> {_esc(ln)}</div>'
                )
        elif tag == "delete":
            for ln in orig_lines[i1:i2]:
                removed.append(ln)
                html_rows.append(
                    f'<div class="del"><span class="mark">－</span> {_esc(ln)}</div>'
                )
        elif tag == "replace":
            for ln in orig_lines[i1:i2]:
                removed.append(ln)
                html_rows.append(
                    f'<div class="del"><span class="mark">－</span> {_esc(ln)}</div>'
                )
            for ln in new_lines[j1:j2]:
                added.append(ln)
                html_rows.append(
                    f'<div class="add"><span class="mark">＋</span> {_esc(ln)}</div>'
                )

    # Only show skill chips that exist on the real resume (kills junk like "zava")
    allow_l = {a.lower() for a in (allowed_skills or set())} or {
        x.lower() for x in _tokenize_skills(original)
    }

    def _is_allowed_skill(token: str) -> bool:
        tl = token.lower()
        if len(tl) < 3 or tl in {"zava", "null", "none", "test"}:
            return False
        if tl in allow_l:
            return True
        return any(tl == a or tl in a or a in tl for a in allow_l if len(a) >= 3)

    jd_tokens = {t for t in _tokenize_skills(job_description) if _is_allowed_skill(t)}
    orig_set = {x.lower() for x in _tokenize_skills(original) if _is_allowed_skill(x)}
    new_set = {t for t in _tokenize_skills(tailored) if _is_allowed_skill(t)}
    emphasized = sorted(
        {
            t
            for t in new_set
            if t.lower() in {j.lower() for j in jd_tokens} and t.lower() not in orig_set
        },
        key=str.lower,
    )[:24]
    reinforced = sorted(
        {
            t
            for t in new_set
            if t.lower() in {j.lower() for j in jd_tokens} and t.lower() in orig_set
        },
        key=str.lower,
    )[:18]

    summary_bits = []
    if emphasized:
        summary_bits.append(f"Surfaced JD-aligned terms: {', '.join(emphasized[:10])}")
    if reinforced:
        summary_bits.append(f"Reinforced existing skills: {', '.join(reinforced[:8])}")
    if added:
        summary_bits.append(f"Added/rewrote {len(added)} line(s)")
    if removed:
        summary_bits.append(f"Removed/de-emphasized {len(removed)} line(s)")
    if not summary_bits:
        summary_bits.append("Emphasis reordered for ATS keyword alignment (no factual invent).")

    html = _wrap_html(
        title=job_title or "Role",
        company=company or "Company",
        body="\n".join(html_rows),
        emphasized=emphasized,
        reinforced=reinforced,
        summary=summary_bits,
        added_n=len(added),
        removed_n=len(removed),
    )

    # Character + word ops for real-time glass UI playback
    orig_full = "\n".join(orig_lines)
    new_full = "\n".join(new_lines)
    char_ops = build_char_ops(orig_full, new_full)
    word_ops = build_word_ops(orig_full, new_full)

    return {
        "job_title": job_title,
        "company": company,
        "added_lines": added[:40],
        "removed_lines": removed[:40],
        "emphasized_keywords": emphasized,
        "reinforced_keywords": reinforced,
        "summary": summary_bits,
        "added_count": len(added),
        "removed_count": len(removed),
        "original_preview": "\n".join(orig_lines[:80]),
        "tailored_preview": "\n".join(new_lines[:80]),
        "original_full": orig_full[:12000],
        "tailored_full": new_full[:12000],
        "char_ops": char_ops,
        "word_ops": word_ops,
        "char_change_count": sum(
            len(op.get("text") or "") for op in char_ops if op.get("op") in {"add", "del"}
        ),
        "word_change_count": sum(
            1 for op in word_ops if op.get("op") in {"add", "del"} and (op.get("text") or "").strip()
        ),
        "html": html,
    }


def build_char_ops(original: str, tailored: str, *, max_chars: int = 9000) -> list[dict[str, str]]:
    """
    Build keep/add/del segments for letter-by-letter playback.
    Caps size so the UI stays responsive.
    """
    a = (original or "")[:max_chars]
    b = (tailored or "")[:max_chars]
    if not a and not b:
        return []
    matcher = difflib.SequenceMatcher(a=a, b=b, autojunk=False)
    ops: list[dict[str, str]] = []
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            chunk = a[i1:i2]
            if chunk:
                ops.append({"op": "keep", "text": chunk})
        elif tag == "insert":
            chunk = b[j1:j2]
            if chunk:
                ops.append({"op": "add", "text": chunk})
        elif tag == "delete":
            chunk = a[i1:i2]
            if chunk:
                ops.append({"op": "del", "text": chunk})
        elif tag == "replace":
            old = a[i1:i2]
            new = b[j1:j2]
            if old:
                ops.append({"op": "del", "text": old})
            if new:
                ops.append({"op": "add", "text": new})
    return ops


def _tokenize_words(text: str) -> list[str]:
    """Keep words and whitespace as separate tokens for word-by-word playback."""
    return re.findall(r"\S+|\s+", text or "")


def build_word_ops(original: str, tailored: str, *, max_chars: int = 9000) -> list[dict[str, str]]:
    """Word-level keep/add/del ops for real-time popup streaming."""
    a = _tokenize_words((original or "")[:max_chars])
    b = _tokenize_words((tailored or "")[:max_chars])
    if not a and not b:
        return []
    matcher = difflib.SequenceMatcher(a=a, b=b, autojunk=False)
    ops: list[dict[str, str]] = []
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            for w in a[i1:i2]:
                ops.append({"op": "keep", "text": w})
        elif tag == "insert":
            for w in b[j1:j2]:
                ops.append({"op": "add", "text": w})
        elif tag == "delete":
            for w in a[i1:i2]:
                ops.append({"op": "del", "text": w})
        elif tag == "replace":
            for w in a[i1:i2]:
                ops.append({"op": "del", "text": w})
            for w in b[j1:j2]:
                ops.append({"op": "add", "text": w})
    return ops


def _esc(s: str) -> str:
    return (
        (s or "")
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
    )


def _wrap_html(
    *,
    title: str,
    company: str,
    body: str,
    emphasized: list[str],
    reinforced: list[str],
    summary: list[str],
    added_n: int,
    removed_n: int,
) -> str:
    chips_e = "".join(f'<span class="chip add">{_esc(x)}</span>' for x in emphasized[:12])
    chips_r = "".join(f'<span class="chip keep">{_esc(x)}</span>' for x in reinforced[:10])
    sum_html = "".join(f"<li>{_esc(s)}</li>" for s in summary)
    return f"""<!DOCTYPE html>
<html><head><meta charset="utf-8"><style>
body {{
  margin:0; padding:14px 16px;
  font-family: "Courier New", Consolas, monospace;
  color:#b8f6ff; background: transparent;
  font-size: 11.5px; line-height: 1.45;
}}
h1 {{
  margin:0 0 4px 0; font-size:14px; letter-spacing:2px;
  color:#00e8ff; text-transform:uppercase;
}}
.sub {{ color:#5ab8cc; margin-bottom:10px; font-size:11px; }}
.stats span {{
  display:inline-block; margin-right:10px; padding:2px 8px;
  border:1px solid rgba(0,212,255,0.35); border-radius:3px;
  background: rgba(0,40,60,0.35);
}}
.stats .g {{ color:#00ff88; border-color:rgba(0,255,136,0.4); }}
.stats .r {{ color:#ff6b88; border-color:rgba(255,51,85,0.4); }}
.panel {{
  margin-top:10px; padding:10px;
  border:1px solid rgba(0,212,255,0.28);
  border-radius:10px;
  background: rgba(0,20,32,0.45);
  max-height: 280px; overflow:auto;
}}
.add {{ color:#7dffb3; background:rgba(0,255,136,0.08); padding:2px 4px; margin:1px 0; border-left:3px solid #00ff88; }}
.del {{ color:#ff9aab; background:rgba(255,51,85,0.08); padding:2px 4px; margin:1px 0; border-left:3px solid #ff3355; text-decoration: line-through; opacity:0.85; }}
.eq  {{ color:#4a90a0; padding:1px 4px; }}
.mark {{ font-weight:bold; margin-right:4px; }}
.chip {{
  display:inline-block; margin:3px 4px 0 0; padding:2px 8px;
  border-radius:10px; font-size:10px; letter-spacing:0.5px;
}}
.chip.add {{ background:rgba(0,255,136,0.15); color:#00ff88; border:1px solid rgba(0,255,136,0.35); }}
.chip.keep {{ background:rgba(0,212,255,0.12); color:#00d4ff; border:1px solid rgba(0,212,255,0.35); }}
ul {{ margin:6px 0 0 16px; padding:0; color:#8ffcff; }}
.scan {{
  height:2px; margin:8px 0 12px;
  background: linear-gradient(90deg, transparent, #00d4ff, #00ff88, transparent);
}}
</style></head><body>
<h1>◆ Resume adaptation protocol</h1>
<div class="sub">TARGET // {_esc(title)} @ {_esc(company)} — factual rewrite only (no invented experience)</div>
<div class="scan"></div>
<div class="stats">
  <span class="g">＋ {added_n} added</span>
  <span class="r">－ {removed_n} removed</span>
</div>
<div style="margin-top:8px"><b style="color:#00d4ff">JD KEYWORDS SURFACED</b><br>{chips_e or '<span class="chip keep">none new</span>'}</div>
<div style="margin-top:6px"><b style="color:#5ab8cc">REINFORCED</b><br>{chips_r or '<span class="chip keep">—</span>'}</div>
<div class="panel">{body}</div>
<ul>{sum_html}</ul>
</body></html>"""
