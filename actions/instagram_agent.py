"""
Instagram posting assistant.

- caption: generate caption + hashtags
- open_create: open Instagram create/upload in browser
- post: publish image via Instagram Graph API when tokens are configured

Config keys in config/api_keys.json (optional, Meta Business):
  instagram_access_token
  instagram_business_account_id
"""

from __future__ import annotations

import json
import sys
import webbrowser
from pathlib import Path

import requests


def _base_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).parent
    return Path(__file__).resolve().parent.parent


BASE_DIR = _base_dir()
API_FILE = BASE_DIR / "config" / "api_keys.json"
OUT_DIR = BASE_DIR / "memory" / "instagram"
OUT_DIR.mkdir(parents=True, exist_ok=True)
CREATE_URL = "https://www.instagram.com/"


def _config() -> dict:
    if not API_FILE.exists():
        return {}
    try:
        return json.loads(API_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _llm(prompt: str) -> str:
    from or_client import OpenRouterClient
    return OpenRouterClient().chat(
        prompt,
        system="You are a sharp Instagram content strategist. Keep captions natural.",
        max_tokens=700,
        temperature=0.55,
    )


def _make_caption(topic: str, tone: str = "engaging") -> dict:
    prompt = (
        "Create an Instagram post package as JSON with keys: "
        "caption, hashtags (array max 20), alt_text, story_ ide (1 line).\n"
        f"Topic: {topic}\nTone: {tone}"
    )
    # fix typo in prompt key - story_ide -> story_idea
    prompt = prompt.replace("story_ ide", "story_idea")
    raw = _llm(prompt).strip()
    raw = raw.removeprefix("```json").removeprefix("```").removesuffix("```").strip()
    try:
        data = json.loads(raw)
    except Exception:
        data = {"caption": raw, "hashtags": [], "alt_text": topic, "story_idea": ""}
    (OUT_DIR / "last_caption.json").write_text(json.dumps(data, indent=2), encoding="utf-8")
    return data


def _graph_post_image(image_url: str, caption: str) -> str:
    cfg = _config()
    token = (cfg.get("instagram_access_token") or "").strip()
    ig_id = (cfg.get("instagram_business_account_id") or "").strip()
    if not token or not ig_id:
        return (
            "Instagram Graph API not configured. Add to config/api_keys.json:\n"
            "  instagram_access_token\n"
            "  instagram_business_account_id\n"
            "Requires a Meta Business Instagram account. "
            "Meanwhile I can open Instagram and prepare the caption."
        )

    # Create media container
    create = requests.post(
        f"https://graph.facebook.com/v19.0/{ig_id}/media",
        data={
            "image_url": image_url,
            "caption": caption,
            "access_token": token,
        },
        timeout=60,
    )
    create.raise_for_status()
    creation_id = create.json().get("id")
    if not creation_id:
        return f"Failed to create media container: {create.text}"

    publish = requests.post(
        f"https://graph.facebook.com/v19.0/{ig_id}/media_publish",
        data={"creation_id": creation_id, "access_token": token},
        timeout=60,
    )
    publish.raise_for_status()
    media_id = publish.json().get("id")
    return f"Posted to Instagram. Media ID: {media_id}"


def instagram_agent(
    parameters: dict,
    response=None,
    player=None,
    speak=None,
) -> str:
    """
    Actions: caption | open_create | post | status
    For Graph API post, image must be a publicly reachable image_url.
    Local files → caption + open Instagram for manual upload.
    """
    action = (parameters.get("action") or "caption").strip().lower()
    topic = (parameters.get("topic") or parameters.get("caption_hint") or parameters.get("title") or "").strip()
    tone = (parameters.get("tone") or "engaging").strip()
    image_url = (parameters.get("image_url") or "").strip()
    image_path = (parameters.get("image_path") or parameters.get("file_path") or "").strip()
    caption = (parameters.get("caption") or "").strip()

    try:
        if action == "status":
            cfg = _config()
            return json.dumps({
                "graph_configured": bool(cfg.get("instagram_access_token") and cfg.get("instagram_business_account_id")),
                "last_caption": str(OUT_DIR / "last_caption.json"),
            }, indent=2)

        if action == "open_create":
            webbrowser.open(CREATE_URL)
            extra = ""
            if topic and not caption:
                pkg = _make_caption(topic, tone)
                extra = f"\nCaption ready:\n{pkg.get('caption')}\n#" + " #".join(pkg.get("hashtags") or [])
            elif caption:
                extra = f"\nUse caption:\n{caption}"
            msg = "Opened Instagram." + extra
            _log(player, "IG: open")
            return msg

        if action == "caption":
            if not topic and image_path:
                topic = Path(image_path).stem.replace("_", " ")
            if not topic:
                return "Provide topic/caption_hint."
            pkg = _make_caption(topic, tone)
            hashtags = " ".join(f"#{h.lstrip('#')}" for h in (pkg.get("hashtags") or []))
            return (
                f"Caption:\n{pkg.get('caption')}\n\n"
                f"Hashtags:\n{hashtags}\n\n"
                f"Alt text: {pkg.get('alt_text')}\n"
                f"Story idea: {pkg.get('story_idea')}\n"
                f"Saved: {OUT_DIR / 'last_caption.json'}"
            )

        if action == "post":
            if not caption:
                if not topic:
                    topic = "New post"
                pkg = _make_caption(topic, tone)
                tags = " ".join(f"#{h.lstrip('#')}" for h in (pkg.get("hashtags") or []))
                caption = f"{pkg.get('caption','')}\n\n{tags}".strip()

            if image_url:
                result = _graph_post_image(image_url, caption)
                if "not configured" in result.lower():
                    webbrowser.open(CREATE_URL)
                    result += f"\nOpened Instagram. Caption to paste:\n{caption}"
                _log(player, "IG: post")
                return result

            # Local image → assistive flow
            webbrowser.open(CREATE_URL)
            msg = (
                "Opened Instagram for upload.\n"
                f"Local image: {image_path or '(none provided)'}\n"
                "Graph API needs a public image_url for automated post.\n\n"
                f"Caption to paste:\n{caption}"
            )
            _log(player, "IG: assist post")
            return msg

        return "Unknown action. Use: caption | open_create | post | status"

    except Exception as e:
        msg = f"Instagram agent failed: {e}"
        _log(player, msg)
        return msg


def _log(player, text: str) -> None:
    if player:
        try:
            player.write_log(f"JARVIS: {text}")
        except Exception:
            pass
