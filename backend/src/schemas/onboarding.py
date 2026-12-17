
from __future__ import annotations

from pydantic import BaseModel


class ChecklistItem(BaseModel):
    key: str
    label: str
    done: bool
    detail: str
    href: str
    action: str
    auto: bool


class OnboardingChecklist(BaseModel):
    complete: bool
    done_count: int
    total: int
    items: list[ChecklistItem]
