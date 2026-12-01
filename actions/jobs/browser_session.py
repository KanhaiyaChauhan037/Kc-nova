"""
Job apply browser — YOUR logins, via a dedicated Chrome data dir.

Why you saw Logout every time
-----------------------------
Chrome 136+ refuses --remote-debugging-port on the normal profile path
(~/Library/Application Support/Google/Chrome). A second Chrome with that
path just joins your daily window and never opens port 9222.

Copying a few cookie files into a “side” profile also fails: Chrome cannot
decrypt them and deletes them → Naukri shows Login/Register.

What works
----------
1) One-time (or setup): quit Chrome → clone your Default profile into
   memory/jobs/chrome_debug_profile (custom user-data-dir → CDP allowed).
2) Leave that Jarvis Chrome open after login.
3) Later runs only reconnect to port 9222 — we never overwrite a logged-in
   profile with a half copy (that was logging you out).
"""

from __future__ import annotations

import asyncio
import json
import shutil
import socket
import subprocess
import tempfile
import time
from pathlib import Path

from .activity import log_activity
from .paths import BROWSER_PROFILE_DIR, JOB_DIR, SCREENSHOTS_DIR
from .portals import ADAPTERS
from .prefs import load_prefs, save_prefs


CDP_HOST = "127.0.0.1"
CDP_PORT = 9222
CDP_URL = f"http://{CDP_HOST}:{CDP_PORT}"
CHROME_MAC = Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")
DEBUG_USER_DATA = JOB_DIR / "chrome_debug_profile"
MARKER = DEBUG_USER_DATA / ".jarvis_profile_ready"


def profile_dir() -> Path:
    BROWSER_PROFILE_DIR.mkdir(parents=True, exist_ok=True)
    return BROWSER_PROFILE_DIR


def real_chrome_user_data() -> Path:
    return Path.home() / "Library/Application Support/Google/Chrome"


def list_chrome_profiles() -> list[dict]:
    local_state = real_chrome_user_data() / "Local State"
    out = []
    if not local_state.exists():
        return [{"id": "Default", "name": "Default"}]
    try:
        data = json.loads(local_state.read_text(encoding="utf-8"))
        cache = data.get("profile", {}).get("info_cache", {})
        last = data.get("profile", {}).get("last_used") or "Default"
        for pid, meta in cache.items():
            out.append(
                {
                    "id": pid,
                    "name": meta.get("name") or pid,
                    "last_used": pid == last,
                }
            )
        out.sort(key=lambda x: (not x["last_used"], x["id"]))
    except Exception:
        out = [{"id": "Default", "name": "Default", "last_used": True}]
    return out


def resolve_profile_directory() -> str:
    prefs = load_prefs()
    configured = (prefs.get("chrome_profile_directory") or "").strip()
    profiles = list_chrome_profiles()
    ids = {p["id"] for p in profiles}
    if configured and configured in ids:
        return configured
    for pid in ids:
        if _profile_has_naukri_cookie_rows(real_chrome_user_data() / pid):
            return pid
    for p in profiles:
        if p.get("last_used"):
            return p["id"]
    return "Default"


def _profile_has_naukri_cookie_rows(profile_path: Path) -> bool:
    import sqlite3

    for rel in ("Cookies", "Network/Cookies"):
        src = profile_path / rel
        if not src.exists():
            continue
        tmp = Path(tempfile.mktemp(suffix=".db"))
        try:
            shutil.copy2(src, tmp)
            con = sqlite3.connect(str(tmp))
            n = con.execute(
                "select count(*) from cookies where host_key like '%naukri%' "
                "and name in ('nauk_at','is_login','MYNAUKRI[UNID]','nauk_sid')"
            ).fetchone()[0]
            con.close()
            if n and int(n) > 0:
                return True
        except Exception:
            pass
        finally:
            tmp.unlink(missing_ok=True)
    return False


def _port_open(host: str = CDP_HOST, port: int = CDP_PORT) -> bool:
    try:
        with socket.create_connection((host, port), timeout=0.4):
            return True
    except OSError:
        return False


def _chrome_running() -> bool:
    try:
        return (
            subprocess.run(
                ["pgrep", "-x", "Google Chrome"],
                capture_output=True,
            ).returncode
            == 0
        )
    except Exception:
        return False


def _clear_stale_asyncio_loop() -> None:
    try:
        asyncio._set_running_loop(None)  # type: ignore[attr-defined]
    except Exception:
        pass


def _quit_all_chrome() -> None:
    try:
        subprocess.run(
            ["osascript", "-e", 'tell application "Google Chrome" to quit'],
            capture_output=True,
            timeout=15,
        )
    except Exception:
        pass
    time.sleep(0.6)
    for sig in ("-15", "-9"):
        subprocess.run(["killall", sig, "Google Chrome"], capture_output=True)
        subprocess.run(["pkill", sig, "-f", "Google Chrome"], capture_output=True)
        for _ in range(20):
            if not _chrome_running():
                break
            time.sleep(0.2)
        if not _chrome_running():
            break
    # Clear locks on BOTH dirs
    for root in (real_chrome_user_data(), DEBUG_USER_DATA):
        for name in ("SingletonLock", "SingletonCookie", "SingletonSocket"):
            p = root / name
            try:
                if p.exists() or p.is_symlink():
                    p.unlink(missing_ok=True)
            except Exception:
                pass
    time.sleep(1.0)


def _kill_jarvis_chrome_only() -> None:
    subprocess.run(
        ["pkill", "-f", str(DEBUG_USER_DATA)],
        capture_output=True,
    )
    for _ in range(20):
        if not _port_open():
            break
        time.sleep(0.2)
    time.sleep(0.3)


def _rsync_profile(src: Path, dst: Path) -> None:
    """Clone profile; skip bulky caches. Do NOT rewrite Local State (keeps encryption)."""
    dst.mkdir(parents=True, exist_ok=True)
    exclude = [
        "--exclude=Cache/",
        "--exclude=Code Cache/",
        "--exclude=GPUCache/",
        "--exclude=GrShaderCache/",
        "--exclude=ShaderCache/",
        "--exclude=Service Worker/CacheStorage/",
        "--exclude=Service Worker/ScriptCache/",
        "--exclude=DawnCache/",
        "--exclude=GraphiteDawnCache/",
        "--exclude=Media Cache/",
        "--exclude=VideoDecodeStats/",
        "--exclude=Crashpad/",
        "--exclude=BrowserMetrics/",
        "--exclude=optimization_guide_model_store/",
        "--exclude=*.log",
        "--exclude=*.old",
    ]
    cmd = ["rsync", "-a", "--delete", *exclude, f"{src}/", f"{dst}/"]
    subprocess.run(cmd, check=False, capture_output=True)


def clone_real_profile_into_jarvis(source_profile: str | None = None, force: bool = False) -> str:
    """
    Full profile clone for CDP. Only when forced or side profile has no Naukri session.
    Requires Chrome quit so cookie DB is not locked.
    """
    source_profile = source_profile or resolve_profile_directory()
    src = real_chrome_user_data() / source_profile
    if not src.exists():
        raise RuntimeError(f"Chrome profile not found: {source_profile}")

    if not force and MARKER.exists() and _profile_has_naukri_cookie_rows(DEBUG_USER_DATA / "Default"):
        return f"Jarvis profile already ready (keeping logins). Source was {source_profile}."

    if _chrome_running() or _port_open():
        log_activity(
            "Quitting Chrome once to copy your logged-in profile safely…",
            level="warn",
        )
        _quit_all_chrome()

    DEBUG_USER_DATA.mkdir(parents=True, exist_ok=True)
    dst = DEBUG_USER_DATA / "Default"
    log_activity(f"Copying your Chrome “{source_profile}” → Jarvis profile (one-time)…")
    _rsync_profile(src, dst)

    # Copy Local State AS-IS (binary-safe) so os_crypt key stays valid
    src_ls = real_chrome_user_data() / "Local State"
    if src_ls.exists():
        shutil.copy2(src_ls, DEBUG_USER_DATA / "Local State")

    MARKER.write_text(
        json.dumps(
            {
                "source_profile": source_profile,
                "cloned_at": time.time(),
            }
        ),
        encoding="utf-8",
    )
    return f"Cloned “{source_profile}” into Jarvis Chrome profile"


def _start_jarvis_chrome() -> None:
    if not CHROME_MAC.exists():
        raise RuntimeError("Google Chrome not found")

    DEBUG_USER_DATA.mkdir(parents=True, exist_ok=True)
    if _port_open():
        return

    # Only kill our instance, not daily Chrome — but if daily Chrome holds nothing on 9222 we're fine
    _kill_jarvis_chrome_only()

    err_log = Path(tempfile.gettempdir()) / "jarvis_chrome_cdp.log"
    args = [
        str(CHROME_MAC),
        f"--remote-debugging-port={CDP_PORT}",
        f"--remote-debugging-address={CDP_HOST}",
        "--remote-allow-origins=*",
        f"--user-data-dir={DEBUG_USER_DATA}",
        "--profile-directory=Default",
        "--no-first-run",
        "--no-default-browser-check",
        "--disable-popup-blocking",
        "https://www.naukri.com/",
    ]
    with open(err_log, "wb") as errf:
        subprocess.Popen(
            args,
            stdout=subprocess.DEVNULL,
            stderr=errf,
            start_new_session=True,
        )
    for _ in range(70):
        if _port_open():
            return
        time.sleep(0.25)
    hint = ""
    try:
        hint = err_log.read_text(encoding="utf-8", errors="ignore")[-500:]
    except Exception:
        pass
    raise RuntimeError(
        "Jarvis Chrome did not open port 9222. "
        "Quit Chrome (Cmd+Q) and say “setup browser”."
        + (f" {hint}" if hint.strip() else "")
    )


def ensure_jarvis_chrome(force_reclone: bool = False) -> str:
    src = resolve_profile_directory()
    # Reclone only when asked, or first time / no session cookies in Jarvis profile
    need_clone = force_reclone or not MARKER.exists()
    if not need_clone and not _profile_has_naukri_cookie_rows(DEBUG_USER_DATA / "Default"):
        need_clone = True

    msg = "Using existing Jarvis Chrome profile"
    if need_clone:
        msg = clone_real_profile_into_jarvis(src, force=True)

    if not _port_open():
        log_activity("Starting Jarvis Chrome (your cloned profile)…")
        _start_jarvis_chrome()
    else:
        msg += " — reconnected (staying logged in)"
    return msg


class JobBrowser:
    def __init__(self):
        self._pw_cm = None
        self._pw = None
        self.browser = None
        self.context = None
        self.mode = "jarvis_cloned_profile"
        self.profile_directory = "Default"
        self.source_profile = "Default"
        self._page = None

    def _cleanup_pw(self):
        try:
            if self.browser:
                self.browser.close()
        except Exception:
            pass
        self.browser = None
        try:
            if self._pw_cm:
                self._pw_cm.__exit__(None, None, None)
        except Exception:
            pass
        self._pw_cm = None
        self._pw = None
        self.context = None
        self._page = None
        _clear_stale_asyncio_loop()

    def __enter__(self):
        from playwright.sync_api import sync_playwright

        _clear_stale_asyncio_loop()
        self.source_profile = resolve_profile_directory()
        self.profile_directory = self.source_profile

        try:
            # Never force-reclone on normal apply — that was wiping logins
            ensure_jarvis_chrome(force_reclone=False)

            self._pw_cm = sync_playwright()
            self._pw = self._pw_cm.__enter__()
            self.browser = self._pw.chromium.connect_over_cdp(CDP_URL)
            if not self.browser.contexts:
                raise RuntimeError("No browser context after CDP connect")
            self.context = self.browser.contexts[0]

            self._page = None
            for p in self.context.pages:
                try:
                    if "naukri.com" in (p.url or "").lower():
                        self._page = p
                        break
                except Exception:
                    pass
            if self._page is None:
                self._page = (
                    self.context.pages[0]
                    if self.context.pages
                    else self.context.new_page()
                )

            log_activity(
                f"Attached to Jarvis Chrome (cloned from {self.source_profile}) — same tab reuse",
            )
            save_prefs(
                {
                    "browser_mode": "my_chrome",
                    "chrome_profile_directory": self.source_profile,
                }
            )
            return self
        except Exception:
            self._cleanup_pw()
            raise

    def page(self):
        if self._page is None or self._page.is_closed():
            if self.context.pages:
                self._page = self.context.pages[0]
            else:
                self._page = self.context.new_page()
        return self._page

    def goto(self, url: str, **kwargs):
        page = self.page()
        page.goto(url, **kwargs)
        return page

    def __exit__(self, exc_type, exc, tb):
        self._cleanup_pw()
        return False


def launch_job_context(playwright):
    ensure_jarvis_chrome(force_reclone=False)
    browser = playwright.chromium.connect_over_cdp(CDP_URL)
    if not browser.contexts:
        raise RuntimeError("No Chrome context")
    return browser.contexts[0]


def naukri_is_logged_in(page, context=None) -> bool:
    """Strict check — Login+Register buttons mean guest (ignore marketing 'mynaukri' text)."""
    try:
        login_n = page.locator(
            "a:has-text('Login'), button:has-text('Login'), .nI-gNb-lg-nuser"
        ).count()
        register_n = page.locator(
            "a:has-text('Register'), button:has-text('Register')"
        ).count()
        if login_n > 0 and register_n > 0:
            return False
    except Exception:
        pass
    try:
        if context is not None:
            names_c = {c["name"] for c in context.cookies("https://www.naukri.com")}
            if names_c & {"nauk_at", "is_login", "nauk_sid"}:
                return True
    except Exception:
        pass
    try:
        html = (page.content() or "")[:12000].lower()
        if "ni-gnb-user" in html or "nI-gNb-drawer".lower() in html:
            return True
        if "logout" in html:
            return True
    except Exception:
        pass
    return False


def setup_login(portals: list[str] | None = None, player=None, speak=None) -> str:
    """
    Start Jarvis Chrome for job apply.

    Chrome 136+ blocks debugging on your daily profile, so we use a dedicated
    window. Log in to Naukri ONCE there — we keep that session (no re-clone on apply).
    """
    portals = portals or ["naukri"]
    profiles = list_chrome_profiles()
    names = ", ".join(f"{p['id']} ({p['name']})" for p in profiles)
    src = resolve_profile_directory()
    log_activity(
        f"Opening Jarvis job Chrome. (Chrome blocks debug on daily profile; "
        f"this window keeps your Naukri login.) Profiles: {names}",
        player=player,
        speak=speak,
    )
    try:
        # Keep existing Jarvis session if already logged in — do NOT wipe it
        if MARKER.exists() and _port_open():
            force = False
        elif MARKER.exists() and _profile_has_naukri_cookie_rows(DEBUG_USER_DATA / "Default"):
            force = False
        else:
            force = not MARKER.exists()

        if force:
            _kill_jarvis_chrome_only()
            ensure_jarvis_chrome(force_reclone=True)
        else:
            ensure_jarvis_chrome(force_reclone=False)

        with JobBrowser() as jb:
            page = jb.page()
            page.goto(
                "https://www.naukri.com/nlogin/login",
                wait_until="domcontentloaded",
                timeout=60000,
            )
            time.sleep(2)
            page.goto(
                "https://www.naukri.com/",
                wait_until="domcontentloaded",
                timeout=60000,
            )
            time.sleep(2)

            if naukri_is_logged_in(page, jb.context):
                return (
                    "OK — Naukri is logged in on Jarvis Chrome. "
                    "Leave this window open. Job search will reuse it (won’t log you out)."
                )

            msg = (
                "ACTION NEEDED: In the Jarvis Chrome window, click Login and sign in to Naukri "
                "(Google login is fine). Do this ONCE, then leave that window open. "
                "Chrome’s security blocks using your daily profile with automation — "
                "this separate window is what keeps you logged in for applies. "
                "After login, say “Start my job search”."
            )
            log_activity(msg, level="warn", player=player, speak=speak)
            return msg
    except Exception as e:
        return f"Failed to setup browser: {e}"


def open_urls(urls: list[str], player=None) -> str:
    if not urls:
        return "No URLs."
    with JobBrowser() as jb:
        page = jb.page()
        for u in urls:
            page.goto(u, wait_until="domcontentloaded")
            time.sleep(0.8)
    return "Opened in Jarvis Chrome."


def screenshot(name: str = "step") -> str:
    SCREENSHOTS_DIR.mkdir(parents=True, exist_ok=True)
    path = SCREENSHOTS_DIR / f"{name}.txt"
    path.write_text("See Jarvis Chrome window.", encoding="utf-8")
    return str(path)


def portal_policy(portal: str) -> str:
    ad = ADAPTERS.get((portal or "").lower())
    if not ad:
        return "Unknown portal."
    if ad.manual_assisted:
        return f"{ad.name}: MANUAL-ASSISTED — {ad.notes()}"
    return f"{ad.name}: assistive — {ad.notes()}"
