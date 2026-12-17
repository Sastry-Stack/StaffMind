
from __future__ import annotations

import re
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src"
PROVIDERS = SRC / "notifications" / "providers"

FORBIDDEN = (
    re.compile(r"\bazure\.communication\b"),
    re.compile(r"\bimport smtplib\b"),
    re.compile(r"\bimport resend\b"),
    re.compile(r"boto3.*\bses\b", re.I),
)

SEND_PATH = re.compile(r"\bsend_email\b|\bSendEmailParams\b")


def _modules() -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
    for path in SRC.rglob("*.py"):
        if PROVIDERS in path.parents:
            continue
        rel = path.relative_to(SRC).as_posix()
        out.append((rel, path.read_text(encoding="utf-8", errors="ignore")))
    return out


def test_no_provider_sdk_outside_providers():
    offenders = [
        f"{rel}: {pattern.pattern}"
        for rel, text in _modules()
        for pattern in FORBIDDEN
        if pattern.search(text)
    ]
    assert not offenders, (
        "Provider SDK / raw transport imported outside "
        "src/notifications/providers/ - the abstraction has failed:\n  "
        + "\n  ".join(offenders)
    )


def test_single_egress_only_the_notification_service_can_send():
    allowed = {"services/email_service.py"}
    senders = {
        rel
        for rel, text in _modules()
        if not rel.startswith("notifications/")
        and "notifications.email" in text
        and SEND_PATH.search(text)
    }
    assert senders == allowed, (
        f"The email SEND path must have exactly one caller ({sorted(allowed)}); "
        f"found {sorted(senders)}. Route new senders through EmailService - it "
        "owns the recipient policy, the non-production guard and the audit row."
    )
