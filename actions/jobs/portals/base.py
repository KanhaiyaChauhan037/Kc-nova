"""Portal adapter interface."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any
from urllib.parse import quote_plus


@dataclass
class JobListing:
    title: str
    company: str
    url: str
    portal: str
    location: str = ""
    salary: str = ""
    experience: str = ""
    description: str = ""
    raw: dict[str, Any] = field(default_factory=dict)


class PortalAdapter:
    name: str = "base"
    automation_allowed: bool = False
    manual_assisted: bool = False

    def search_url(self, query: str, location: str = "") -> str:
        raise NotImplementedError

    def notes(self) -> str:
        return ""


def slugify_naukri(query: str) -> str:
    import re

    return re.sub(r"[^a-z0-9]+", "-", query.lower()).strip("-")
