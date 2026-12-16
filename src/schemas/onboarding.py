"""Schemas for the Day-0 onboarding checklist (org_admin surface)."""

from __future__ import annotations

from pydantic import BaseModel


class ChecklistItem(BaseModel):
    key: str
    label: str
    done: bool
    detail: str
    href: str
    action: str  # button verb, e.g. "Set targets", "Invite", "Review"
    # True when the item auto-resolves via provisioning (done means "defaults
    # seeded — review & customize"); False when it needs a human decision.
    auto: bool


class OnboardingChecklist(BaseModel):
    complete: bool
    done_count: int
    total: int
    items: list[ChecklistItem]
