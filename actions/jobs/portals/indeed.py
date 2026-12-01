from __future__ import annotations

from urllib.parse import quote_plus

from .base import PortalAdapter


class IndeedAdapter(PortalAdapter):
    name = "indeed"
    automation_allowed = True
    manual_assisted = False

    def search_url(self, query: str, location: str = "") -> str:
        url = f"https://www.indeed.com/jobs?q={quote_plus(query)}"
        if location:
            url += f"&l={quote_plus(location)}"
        return url

    def notes(self) -> str:
        return "Assistive fill only. Respect rate limits; complete CAPTCHA manually."
