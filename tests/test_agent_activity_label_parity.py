"""The approval labels in the export must match the ones on screen.

`hitl_status` is an enum; a reader must never see the raw value. The words live
twice by necessity — the backend needs them so an exported file is readable, and
the frontend needs them plus a colour per state for the chips and filter tabs.

Two lists in two languages drift. They already had, in this very section: the
Activity filter tab said "Autonomous" for `not_required` while the chip on the
rows it filtered said "No approval" — one state, two names, on one page. This
test fails the build the moment the two copies disagree again, in either
direction. It is the same guard `test_currency_list_parity.py` puts on the
region currency lists.
"""

from __future__ import annotations

import re
from pathlib import Path

from src.models.agent_decision import HitlStatus
from src.services.export_rules import HITL_STATUS_LABELS, hitl_status_label

_FRONTEND = (
    Path(__file__).resolve().parents[1]
    / "frontend" / "src" / "pages" / "agent-ops" / "shared.tsx"
)


def _frontend_labels() -> dict[str, str]:
    """Parse HITL_META's `key: { label: '...' }` entries out of the source."""
    src = _FRONTEND.read_text(encoding="utf-8")
    block = re.search(
        r"HITL_META:\s*Record<[^>]*>\s*=\s*\{(.*?)\n\};", src, re.S
    )
    assert block, "HITL_META not found — did the map move or get renamed?"
    return {
        m.group(1): m.group(2)
        for m in re.finditer(r"(\w+):\s*\{\s*label:\s*'([^']+)'", block.group(1))
    }


def test_every_enum_member_has_a_backend_label() -> None:
    for member in HitlStatus:
        assert member.value in HITL_STATUS_LABELS, (
            f"{member.value} has no export label — it would land in a "
            f"spreadsheet cell as a raw enum value"
        )


def test_backend_and_frontend_labels_agree() -> None:
    assert _frontend_labels() == HITL_STATUS_LABELS


def test_no_label_says_autonomous() -> None:
    """`not_required` means the output needed no approval, NOT that the agent
    decided to act by itself. The distinction is the whole point of the L0/L1
    policy, so the word must not appear here."""
    for label in HITL_STATUS_LABELS.values():
        assert "utonomous" not in label


def test_an_unknown_status_still_reads_as_words() -> None:
    assert hitl_status_label("some_new_state") == "Some new state"
    assert hitl_status_label(None) == ""
    assert hitl_status_label("not_required") == "No approval"
