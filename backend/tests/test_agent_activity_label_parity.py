
from __future__ import annotations

import re
from pathlib import Path

from src.models.agent_decision import HitlStatus
from src.services.export_rules import HITL_STATUS_LABELS, hitl_status_label

_FRONTEND = (
    Path(__file__).resolve().parents[2]
    / "frontend" / "src" / "pages" / "agent-ops" / "shared.tsx"
)


def _frontend_labels() -> dict[str, str]:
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
    for label in HITL_STATUS_LABELS.values():
        assert "utonomous" not in label


def test_an_unknown_status_still_reads_as_words() -> None:
    assert hitl_status_label("some_new_state") == "Some new state"
    assert hitl_status_label(None) == ""
    assert hitl_status_label("not_required") == "No approval"
