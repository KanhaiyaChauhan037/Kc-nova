"""
YouTube channel publisher.

- prepare / caption: generate title, description, tags, chapters from a video idea or file
- open_studio: open YouTube Studio upload page
- upload: upload via YouTube Data API v3 when OAuth client secrets + token are configured

Config keys in config/api_keys.json (optional):
  youtube_client_secrets: path to Google OAuth client_secret.json
  youtube_token: path to saved token.json (created after first auth)
"""

from __future__ import annotations

import json
import sys
import webbrowser
from pathlib import Path


def _base_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).parent
    return Path(__file__).resolve().parent.parent


BASE_DIR = _base_dir()
API_FILE = BASE_DIR / "config" / "api_keys.json"
OUT_DIR = BASE_DIR / "memory" / "youtube"
OUT_DIR.mkdir(parents=True, exist_ok=True)
STUDIO_UPLOAD = "https://studio.youtube.com/channel/upload"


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
        system="You are a YouTube packaging expert. Be concrete and CTR-aware.",
        max_tokens=1200,
        temperature=0.5,
    )


def _prepare_package(title_hint: str, description_hint: str, tags: list[str] | None = None) -> dict:
    prompt = (
        "Create a YouTube upload package as JSON with keys:\n"
        "title (max ~70 chars), description (with CTA + hashtags), "
        "tags (array up to 15), thumbnail_text (3-4 words), "
        "pinned_comment, category (string).\n\n"
        f"Idea/title hint: {title_hint}\n"
        f"Extra notes: {description_hint}\n"
        f"Preferred tags: {tags or []}"
    )
    raw = _llm(prompt).strip()
    raw = raw.removeprefix("```json").removeprefix("```").removesuffix("```").strip()
    try:
        data = json.loads(raw)
    except Exception:
        data = {
            "title": title_hint[:70],
            "description": description_hint or raw[:2000],
            "tags": tags or [],
            "thumbnail_text": "",
            "pinned_comment": "",
            "category": "Science & Technology",
            "raw": raw,
        }
    path = OUT_DIR / "last_package.json"
    path.write_text(json.dumps(data, indent=2), encoding="utf-8")
    return data


def _upload_api(video_path: Path, package: dict, privacy: str = "private") -> str:
    """Upload with google-api-python-client if OAuth files exist."""
    cfg = _config()
    secrets = cfg.get("youtube_client_secrets") or str(BASE_DIR / "config" / "youtube_client_secrets.json")
    token = cfg.get("youtube_token") or str(BASE_DIR / "config" / "youtube_token.json")
    secrets_p, token_p = Path(secrets), Path(token)

    if not secrets_p.exists():
        return (
            "YouTube API upload not configured. Add OAuth client secrets path as "
            "`youtube_client_secrets` in config/api_keys.json, or use action=open_studio.\n"
            f"Expected secrets file: {secrets_p}"
        )

    try:
        from google.oauth2.credentials import Credentials
        from google_auth_oauthlib.flow import InstalledAppFlow
        from google.auth.transport.requests import Request
        from googleapiclient.discovery import build
        from googleapiclient.http import MediaFileUpload
    except ImportError:
        return (
            "Missing packages for YouTube upload. Run:\n"
            "pip install google-api-python-client google-auth-oauthlib google-auth-httplib2"
        )

    scopes = ["https://www.googleapis.com/auth/youtube.upload"]
    creds = None
    if token_p.exists():
        creds = Credentials.from_authorized_user_file(str(token_p), scopes)
    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            creds.refresh(Request())
        else:
            flow = InstalledAppFlow.from_client_secrets_file(str(secrets_p), scopes)
            creds = flow.run_local_server(port=0)
        token_p.write_text(creds.to_json(), encoding="utf-8")

    youtube = build("youtube", "v3", credentials=creds)
    body = {
        "snippet": {
            "title": package.get("title") or video_path.stem,
            "description": package.get("description") or "",
            "tags": package.get("tags") or [],
            "categoryId": "28",
        },
        "status": {
            "privacyStatus": privacy if privacy in {"public", "private", "unlisted"} else "private",
            "selfDeclaredMadeForKids": False,
        },
    }
    media = MediaFileUpload(str(video_path), chunksize=-1, resumable=True)
    req = youtube.videos().insert(part="snippet,status", body=body, media_body=media)
    response = None
    while response is None:
        _, response = req.next_chunk()
    vid = response.get("id")
    return f"Uploaded to YouTube. Video ID: {vid} — https://youtu.be/{vid} (privacy={privacy})"


def youtube_publisher(
    parameters: dict,
    response=None,
    player=None,
    speak=None,
) -> str:
    """
    Actions: prepare | open_studio | upload | status
    """
    action = (parameters.get("action") or "prepare").strip().lower()
    title = (parameters.get("title") or parameters.get("idea") or "").strip()
    description = (parameters.get("description") or "").strip()
    video_path = (parameters.get("video_path") or parameters.get("file_path") or "").strip()
    privacy = (parameters.get("privacy") or "private").strip().lower()
    tags = parameters.get("tags") or []
    if isinstance(tags, str):
        tags = [t.strip() for t in tags.split(",") if t.strip()]

    try:
        if action == "open_studio":
            webbrowser.open(STUDIO_UPLOAD)
            pkg = None
            if title or description:
                pkg = _prepare_package(title or "Untitled upload", description, tags)
                msg = (
                    f"Opened YouTube Studio upload.\n"
                    f"Suggested title: {pkg.get('title')}\n"
                    f"Package saved: {OUT_DIR / 'last_package.json'}"
                )
            else:
                msg = "Opened YouTube Studio upload page."
            _log(player, msg)
            return msg

        if action == "prepare":
            if not title and video_path:
                title = Path(video_path).stem
            if not title:
                return "Provide title/idea for packaging."
            pkg = _prepare_package(title, description, tags)
            return json.dumps(pkg, indent=2)

        if action == "upload":
            if not video_path:
                return "Provide video_path to upload."
            vp = Path(video_path).expanduser()
            if not vp.exists():
                return f"Video not found: {vp}"
            pkg = _prepare_package(title or vp.stem, description, tags)
            # Prefer API; if not configured, open studio + save package
            result = _upload_api(vp, pkg, privacy=privacy)
            if "not configured" in result.lower() or "missing packages" in result.lower():
                webbrowser.open(STUDIO_UPLOAD)
                result += (
                    f"\nOpened Studio instead. Use this package while uploading:\n"
                    f"{json.dumps(pkg, indent=2)}"
                )
            _log(player, "YT: upload flow")
            return result

        if action == "status":
            last = OUT_DIR / "last_package.json"
            cfg = _config()
            return json.dumps({
                "last_package": str(last) if last.exists() else None,
                "youtube_client_secrets_set": bool(cfg.get("youtube_client_secrets")),
                "studio_url": STUDIO_UPLOAD,
            }, indent=2)

        return "Unknown action. Use: prepare | open_studio | upload | status"

    except Exception as e:
        msg = f"YouTube publisher failed: {e}"
        _log(player, msg)
        return msg


def _log(player, text: str) -> None:
    if player:
        try:
            player.write_log(f"JARVIS: {text}")
        except Exception:
            pass
