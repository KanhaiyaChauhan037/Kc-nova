from __future__ import annotations

from urllib.parse import quote_plus

from .base import PortalAdapter


class LinkedInAdapter(PortalAdapter):
    name = "linkedin"
    automation_allowed = False
    manual_assisted = True

    def search_url(self, query: str, location: str = "") -> str:
        q = quote_plus(query)
        url = f"https://www.linkedin.com/jobs/search/?keywords={q}"
        if location:
            url += f"&location={quote_plus(location)}"
        return url

    def notes(self) -> str:
        return (
            "LinkedIn is MANUAL-ASSISTED only: we open search results and guide you. "
            "No automated scraping or Easy Apply bots (ToS)."
        )
