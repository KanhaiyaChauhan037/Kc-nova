from __future__ import annotations

from urllib.parse import quote_plus

from .base import PortalAdapter, slugify_naukri


class NaukriAdapter(PortalAdapter):
    name = "naukri"
    automation_allowed = True  # assistive fill only; no CAPTCHA bypass
    manual_assisted = False

    def search_url(self, query: str, location: str = "") -> str:
        q = query
        if location:
            q = f"{query} {location}"
        return f"https://www.naukri.com/{slugify_naukri(q)}-jobs"

    def notes(self) -> str:
        return "Assistive Playwright may fill fields after you are logged in. CAPTCHA/OTP must be done manually."
