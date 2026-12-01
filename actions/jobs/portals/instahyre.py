from __future__ import annotations

from urllib.parse import quote_plus

from .base import PortalAdapter


class InstahyreAdapter(PortalAdapter):
    name = "instahyre"
    automation_allowed = True
    manual_assisted = False

    def search_url(self, query: str, location: str = "") -> str:
        return f"https://www.instahyre.com/search-jobs/?q={quote_plus(query)}"

    def notes(self) -> str:
        return "Assistive mode after manual login in Jarvis browser profile."
