"""Who the demo users are and which memory each of them may use.

The persona selector stands in for authentication: the ``X-User`` header names one of
these users. Everything else (tenant, readable datasets, where a correction may be
written) is derived here, on the server, from that user. No request field and no model
output ever names a dataset.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from deskrelay.memory import PUBLIC_FILINGS, firm_dataset, user_dataset

# The firm whose analysts may promote a correction to their company brain in this demo.
SHARING_ORG = "Northstar"

_PRIVATE_PREFIX = "user_"
_PRIVATE_SUFFIX = "_private"


@dataclass(frozen=True)
class User:
    id: str
    name: str
    org: str
    role: str
    avatar: str

    @property
    def firm_dataset(self) -> str:
        return firm_dataset(self.org)

    @property
    def private_dataset(self) -> str:
        return user_dataset(self.id)

    @property
    def datasets(self) -> list[str]:
        """Every dataset this user may read: public base, own firm, own private."""
        return [PUBLIC_FILINGS, self.firm_dataset, self.private_dataset]

    def public(self) -> dict[str, str]:
        return {
            "id": self.id,
            "name": self.name,
            "org": self.org,
            "role": self.role,
            "avatar": self.avatar,
        }


USERS: dict[str, User] = {
    user.id: user
    for user in (
        User("maya", "Maya Chen", "Northstar", "Analyst", "MC"),
        User("ben", "Ben Carter", "Northstar", "Analyst", "BC"),
        User("omar", "Omar Haddad", "Meridian", "Analyst", "OH"),
    )
}


def dataset_label(internal: str) -> str:
    """The contract's name for a dataset: ``user_maya`` is shown as ``maya_private``."""
    if internal.startswith(_PRIVATE_PREFIX):
        return f"{internal[len(_PRIVATE_PREFIX):]}{_PRIVATE_SUFFIX}"
    return internal


_INTERNAL_PRIVATE = re.compile(
    rf"\b{_PRIVATE_PREFIX}(?:{'|'.join(re.escape(user_id) for user_id in USERS)})\b"
)


def public_text(text: str) -> str:
    """``text`` with internal private dataset names shown as their contract labels."""
    return _INTERNAL_PRIVATE.sub(lambda found: dataset_label(found.group(0)), text)


def visible_to(user: User, share: str) -> str:
    """Who can recall a correction that ``user`` saved with ``share``."""
    return f"{user.org} analysts" if share == "org" else f"Only {user.name}"
