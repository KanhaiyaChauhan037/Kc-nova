from __future__ import annotations

from .indeed import IndeedAdapter
from .instahyre import InstahyreAdapter
from .linkedin import LinkedInAdapter
from .naukri import NaukriAdapter
from .wellfound import WellfoundAdapter

ADAPTERS = {
    "linkedin": LinkedInAdapter(),
    "naukri": NaukriAdapter(),
    "instahyre": InstahyreAdapter(),
    "indeed": IndeedAdapter(),
    "wellfound": WellfoundAdapter(),
}


def get_adapter(name: str):
    return ADAPTERS.get((name or "").lower().strip())


def all_adapters():
    return list(ADAPTERS.values())
