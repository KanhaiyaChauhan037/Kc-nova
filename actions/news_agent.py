"""Latest news agent — headlines by topic/region via search + LLM summary."""

from __future__ import annotations

import json
import sys
import webbrowser
from pathlib import Path
from urllib.parse import quote_plus


def _base_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).parent
    return Path(__file__).resolve().parent.parent


BASE_DIR = _base_dir()
CACHE_DIR = BASE_DIR / "memory" / "news_cache"
CACHE_DIR.mkdir(parents=True, exist_ok=True)


def _ddg_news(query: str, max_results: int = 8) -> list[dict]:
    try:
        from ddgs import DDGS
    except ImportError:
        from duckduckgo_search import DDGS

    items: list[dict] = []
    with DDGS() as ddgs:
        # Prefer dedicated news API when available
        try:
            for r in ddgs.news(query, max_results=max_results):
                items.append({
                    "title":   r.get("title", ""),
                    "snippet": r.get("body") or r.get("excerpt", ""),
                    "url":     r.get("url") or r.get("href", ""),
                    "source":  r.get("source", ""),
                    "date":    r.get("date", ""),
                })
        except Exception:
            for r in ddgs.text(f"{query} latest news", max_results=max_results):
                items.append({
                    "title":   r.get("title", ""),
                    "snippet": r.get("body", ""),
                    "url":     r.get("href", ""),
                    "source":  "",
                    "date":    "",
                })
    return items


def _summarize(topic: str, items: list[dict], style: str = "brief") -> str:
    if not items:
        return f"No recent news found for: {topic}"

    bullet = "\n".join(
        f"- {i.get('title','')} | {i.get('source','')} | {i.get('snippet','')[:160]} | {i.get('url','')}"
        for i in items[:8]
    )
    prompt = (
        f"Summarize the latest news about '{topic}'.\n"
        f"Style: {style} (brief = 4-6 bullets for voice; detailed = short paragraphs).\n"
        f"Be factual. Mention sources when useful. No fluff.\n\n"
        f"Headlines:\n{bullet}"
    )
    try:
        from or_client import OpenRouterClient
        return OpenRouterClient().chat(
            prompt,
            system="You are a concise news briefing assistant for a voice AI.",
            max_tokens=900,
            temperature=0.3,
        )
    except Exception as e:
        print(f"[News] LLM summarize failed: {e}")
        lines = [f"Latest news — {topic}:"]
        for i, it in enumerate(items[:6], 1):
            lines.append(f"{i}. {it.get('title','')}")
            if it.get("snippet"):
                lines.append(f"   {it['snippet'][:140]}")
        return "\n".join(lines)


def news_agent(
    parameters: dict,
    response=None,
    player=None,
    speak=None,
) -> str:
    """
    Actions:
      briefing | search | open | save
    """
    action = (parameters.get("action") or "briefing").strip().lower()
    topic  = (parameters.get("topic") or parameters.get("query") or "world").strip()
    region = (parameters.get("region") or "").strip()
    style  = (parameters.get("style") or "brief").strip().lower()
    open_browser = bool(parameters.get("open_browser", False))

    query = f"{topic} {region}".strip() if region else topic

    try:
        if action == "open":
            url = parameters.get("url") or f"https://news.google.com/search?q={quote_plus(query)}"
            webbrowser.open(url)
            msg = f"Opened news for {query}."
            _log(player, msg)
            return msg

        items = _ddg_news(query, max_results=int(parameters.get("count") or 8))
        summary = _summarize(query, items, style=style)

        if action == "save":
            path = CACHE_DIR / f"briefing_{topic.replace(' ', '_')[:40]}.txt"
            path.write_text(summary, encoding="utf-8")
            summary = f"{summary}\n\nSaved to: {path}"

        if open_browser or action == "search":
            webbrowser.open(f"https://news.google.com/search?q={quote_plus(query)}")

        _log(player, f"NEWS: {query}")
        if speak:
            try:
                speak(summary[:500])
            except Exception:
                pass
        return summary

    except Exception as e:
        msg = f"News agent failed: {e}"
        _log(player, msg)
        return msg


def _log(player, text: str) -> None:
    if player:
        try:
            player.write_log(f"JARVIS: {text}")
        except Exception:
            pass
