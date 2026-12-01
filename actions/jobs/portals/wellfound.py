from __future__ import annotations

from urllib.parse import quote_plus

from .base import PortalAdapter


class WellfoundAdapter(PortalAdapter):
    name = "wellfound"
    automation_allowed = True
    manual_assisted = False

    def search_url(self, query: str, location: str = "") -> str:
        return f"https://wellfound.com/jobs?query={quote_plus(query)}"

    def notes(self) -> str:
        return "Assistive mode. Prefer manual submit confirmation."
