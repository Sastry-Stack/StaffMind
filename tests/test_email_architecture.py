"""Architecture guards for the email port.

These fail the BUILD, not a review. Both rules exist because a single bypass
makes every control on the send path decorative at once: the admin disable
switch, the non-production recipient guard, retries, the audit row and the
redaction all live at the one exit.

Running the suite in a container? Mount the working tree over the image's
/app. With the repo somewhere else (say /w) there are two copies of src/ and
these guards scan the baked one, passing while the real code fails.
"""

from __future__ import annotations

import re
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src"
PROVIDERS = SRC / "notifications" / "providers"

#: SDKs and raw transports that may appear ONLY inside providers/.
FORBIDDEN = (
    re.compile(r"\bazure\.communication\b"),
    re.compile(r"\bimport smtplib\b"),
    re.compile(r"\bimport resend\b"),
    re.compile(r"boto3.*\bses\b", re.I),
)

#: Importing any of these names means the module can SEND.
SEND_PATH = re.compile(r"\bsend_email\b|\bSendEmailParams\b")


def _modules() -> list[tuple[str, str]]:
    """(relative path, source) for every module outside providers/."""
    out: list[tuple[str, str]] = []
    for path in SRC.rglob("*.py"):
        if PROVIDERS in path.parents:
            continue
        rel = path.relative_to(SRC).as_posix()
        out.append((rel, path.read_text(encoding="utf-8", errors="ignore")))
    return out


def test_no_provider_sdk_outside_providers():
    """grep -r '@azure/communication-email' --exclude-dir=providers -> nothing."""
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
    """Exactly ONE module may reach the port's SEND path.

    Every UI action, job, webhook and script reaches email through
    EmailService, which owns the recipient policy, the test-mode guard and the
    audit row. A second sender would bypass all three at once.

    Read-only status (provider_status, used by the health check and the admin
    panel) is deliberately NOT an egress: it cannot deliver a message and
    exposes no secret, so it is allowed anywhere.
    """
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
