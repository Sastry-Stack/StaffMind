"""Microsoft Graph integration — Teams channel + Outlook email.

Spec: §05.08, FR-OD-01 (Teams channel auto-create on entry to Developing),
      §09.01 microsoft-graph integration.

Dev mode (`GRAPH_DEV_MOCK=True`) returns deterministic synthetic IDs so the
end-to-end flow can be exercised without an Entra tenant. Prod mode performs
the real OAuth 2.0 client-credentials flow against
`https://login.microsoftonline.com/{tenant}/oauth2/v2.0/token` then calls
`POST https://graph.microsoft.com/v1.0/teams/{team-id}/channels`.

Iron Rule 8: this client raises on failure; the circuit breaker for
`microsoft_graph` is applied by the CALLER at the service layer (where a DB
session exists) — e.g. `NotificationService.dispatch_one` wraps these calls in
`circuit_breaker.guarded(...)`, records success/failure on `integration_health`,
and surfaces the banner via the standard 503 path. The client stays stateless
and session-free by design.
"""

from __future__ import annotations

import secrets
from dataclasses import dataclass

import httpx

from src.core.config import get_settings
from src.core.exceptions import DegradedMode
from src.core.logging import get_logger

log = get_logger(__name__)

_AUTH_URL = "https://login.microsoftonline.com/{tenant}/oauth2/v2.0/token"
_GRAPH = "https://graph.microsoft.com/v1.0"


@dataclass(frozen=True, slots=True)
class GraphChannel:
    channel_id: str
    channel_name: str
    web_url: str | None


@dataclass(frozen=True, slots=True)
class GraphEmailResult:
    message_id: str
    accepted: bool


# --- Auth --------------------------------------------------------------------

async def _get_access_token(client: httpx.AsyncClient) -> str:
    cfg = get_settings()
    if not all((cfg.GRAPH_TENANT_ID, cfg.GRAPH_CLIENT_ID, cfg.GRAPH_CLIENT_SECRET)):
        raise DegradedMode(
            "Microsoft Graph not configured.",
            details={"missing": "GRAPH_* env vars"},
        )
    resp = await client.post(
        _AUTH_URL.format(tenant=cfg.GRAPH_TENANT_ID),
        data={
            "client_id": cfg.GRAPH_CLIENT_ID,
            "client_secret": cfg.GRAPH_CLIENT_SECRET,
            "scope": "https://graph.microsoft.com/.default",
            "grant_type": "client_credentials",
        },
    )
    if resp.status_code != 200:
        raise DegradedMode(
            f"Graph token endpoint returned {resp.status_code}.",
            details={"body": resp.text[:500]},
        )
    return str(resp.json()["access_token"])


# --- Teams channel auto-create ----------------------------------------------

async def create_opportunity_channel(*, opportunity_short_id: str) -> GraphChannel:
    """Create an opportunity channel inside the configured Team.

    Channel name pattern: `opp-{short_id_lower}` (e.g. `opp-a3f2bc`).
    Mock mode returns deterministic synthetic IDs derived from the short id.
    """
    cfg = get_settings()
    channel_name = f"opp-{opportunity_short_id.lower()}"

    if cfg.GRAPH_DEV_MOCK:
        # Deterministic mock — derived from the short id, so re-creates are
        # idempotent in dev.
        mock_id = f"19:mock-{opportunity_short_id.lower()}@thread.tacv2"
        log.info(
            "graph.create_channel.mock", channel_name=channel_name, channel_id=mock_id
        )
        return GraphChannel(channel_id=mock_id, channel_name=channel_name, web_url=None)

    if not cfg.GRAPH_OPPORTUNITY_TEAM_ID:
        raise DegradedMode("GRAPH_OPPORTUNITY_TEAM_ID is not configured.")

    async with httpx.AsyncClient(timeout=15.0) as client:
        token = await _get_access_token(client)
        resp = await client.post(
            f"{_GRAPH}/teams/{cfg.GRAPH_OPPORTUNITY_TEAM_ID}/channels",
            headers={"Authorization": f"Bearer {token}"},
            json={
                "displayName": channel_name,
                "description": f"StaffMind auto-channel for opportunity {opportunity_short_id}",
                "membershipType": "standard",
            },
        )
        if resp.status_code not in (200, 201):
            raise DegradedMode(
                f"Graph channel create returned {resp.status_code}.",
                details={"body": resp.text[:500]},
            )
        data = resp.json()
        return GraphChannel(
            channel_id=str(data["id"]),
            channel_name=str(data.get("displayName", channel_name)),
            web_url=data.get("webUrl"),
        )


# --- Teams chat message (notifications channel = TEAMS) ---------------------

async def fetch_transcript_text(transcript_url: str) -> str:
    """Phase 2b — Teams-native transcript fetcher.

    Real path: Graph returns VTT or DOCX from the meeting recording.
    Mock path: returns a deterministic synthetic transcript so the
    processing pipeline can run without an Entra tenant.
    """
    cfg = get_settings()
    if cfg.GRAPH_DEV_MOCK:
        log.info("graph.fetch_transcript.mock", url=transcript_url)
        return (
            "[mock teams transcript]\n"
            "Hema (Pinacca): Welcome everyone, let's review where we are on "
            "the Acme application-modernization pilot.\n\n"
            "Jane Doe (Acme): We've got board sign-off on $200k for Q2.\n\n"
            "Hema: Action — I'll send the tailored proposal by Friday.\n"
            "Jane: Sounds good. Risk — competing vendor pitch on Tuesday.\n"
        )
    async with httpx.AsyncClient(timeout=30.0) as client:
        token = await _get_access_token(client)
        resp = await client.get(
            transcript_url,
            headers={"Authorization": f"Bearer {token}"},
        )
        if resp.status_code != 200:
            raise DegradedMode(
                f"Graph transcript fetch returned {resp.status_code}.",
                details={"body": resp.text[:300]},
            )
        return resp.text


async def post_channel_message(
    *,
    team_id: str,
    channel_id: str,
    content: str,
) -> dict:
    """Post a message to a Teams CHANNEL.

    Distinct from `post_chat_message` (1:1 DM): this targets
    `POST /teams/{team-id}/channels/{channel-id}/messages` which is the
    correct Graph endpoint for broadcasts (e.g. FR-N-06 public-shame).

    Dev-mock returns a deterministic OK payload so the FR-N-06 flow can
    be exercised without an Entra tenant.
    """
    cfg = get_settings()
    if cfg.GRAPH_DEV_MOCK:
        mock_id = f"mock-msg-{secrets.token_hex(4)}"
        log.info(
            "graph.channel_post.mock",
            team=team_id, channel=channel_id, msg_id=mock_id,
        )
        return {"id": mock_id, "status": "sent"}

    async with httpx.AsyncClient(timeout=15.0) as client:
        token = await _get_access_token(client)
        resp = await client.post(
            f"{_GRAPH}/teams/{team_id}/channels/{channel_id}/messages",
            headers={"Authorization": f"Bearer {token}"},
            json={
                "body": {
                    "contentType": "html",
                    "content": content,
                }
            },
        )
        if resp.status_code not in (200, 201):
            raise DegradedMode(
                f"Graph channel message failed: {resp.status_code}.",
                details={"body": resp.text[:300]},
            )
        data = resp.json()
        return {"id": str(data.get("id", "")), "status": "sent"}


async def post_chat_message(
    *,
    user_principal_name: str,
    title: str,
    body: str,
) -> GraphEmailResult:
    """Send a 1:1 Teams chat message to a user. Used by the notification
    dispatcher when channel=TEAMS. Returns the Graph message id.

    Note: a true 1:1 chat requires a chat resource bound to the caller
    application identity; we use the `/chats` endpoint with type=`oneOnOne`.
    """
    cfg = get_settings()

    if cfg.GRAPH_DEV_MOCK:
        mock_id = f"chat-mock-{secrets.token_hex(6)}"
        log.info("graph.chat_message.mock", recipient=user_principal_name, title=title)
        return GraphEmailResult(message_id=mock_id, accepted=True)

    async with httpx.AsyncClient(timeout=15.0) as client:
        token = await _get_access_token(client)
        # Look up the user
        u = await client.get(
            f"{_GRAPH}/users/{user_principal_name}",
            headers={"Authorization": f"Bearer {token}"},
        )
        if u.status_code != 200:
            raise DegradedMode(
                f"Graph user lookup failed: {u.status_code}.",
                details={"body": u.text[:300]},
            )
        user_id = u.json()["id"]

        # Create / fetch the 1:1 chat
        chat = await client.post(
            f"{_GRAPH}/chats",
            headers={"Authorization": f"Bearer {token}"},
            json={
                "chatType": "oneOnOne",
                "members": [
                    {
                        "@odata.type": "#microsoft.graph.aadUserConversationMember",
                        "roles": ["owner"],
                        "user@odata.bind": f"{_GRAPH}/users('{user_id}')",
                    }
                ],
            },
        )
        if chat.status_code not in (200, 201):
            raise DegradedMode(
                f"Graph chat create failed: {chat.status_code}.",
                details={"body": chat.text[:300]},
            )
        chat_id = chat.json()["id"]
        msg = await client.post(
            f"{_GRAPH}/chats/{chat_id}/messages",
            headers={"Authorization": f"Bearer {token}"},
            json={
                "body": {
                    "contentType": "html",
                    "content": f"<strong>{title}</strong><br/>{body}",
                }
            },
        )
        if msg.status_code not in (200, 201):
            raise DegradedMode(
                f"Graph chat message failed: {msg.status_code}.",
                details={"body": msg.text[:300]},
            )
        return GraphEmailResult(message_id=str(msg.json()["id"]), accepted=True)


# --- Outlook mail (send AS the salesperson) -----------------------------------

@dataclass(frozen=True, slots=True)
class GraphAttachment:
    filename: str
    content: bytes
    content_type: str = "application/pdf"


async def send_mail(
    *,
    send_as: str,
    to_addresses: list[str],
    subject: str,
    text_body: str,
    html_body: str | None = None,
    reply_to: str | None = None,
    attachments: list[GraphAttachment] | None = None,
    headers: dict[str, str] | None = None,
) -> GraphEmailResult:
    """Send one email AS `send_as` (a mailbox UPN) via Graph.

    Why this exists next to the SMTP path: a proposal sent through a relay
    arrives From `no-reply@`, never appears in the seller's Sent Items, and
    its reply thread is invisible to the StaffMind. Sent through Graph it is the
    seller's own mail — replies come back to them, and the thread can later be
    ingested as deal history (the reason Mail.Read is requested alongside
    Mail.Send).

    App-only permissions: `Mail.Send` with admin consent, restricted to the
    sales mailboxes by an Application Access Policy. Without that policy the
    app could send as ANY mailbox in the tenant, so the policy — not this code
    — is the real control, and the admin request asks for it explicitly.

    `saveToSentItems` is true on purpose: a customer send the seller cannot
    find in their own mailbox is a support call waiting to happen.

    Iron Rule 8: raises DegradedMode on any failure. The caller decides whether
    that is fatal (a customer-facing proposal: yes) or degradable.
    """
    import base64

    cfg = get_settings()
    if cfg.GRAPH_DEV_MOCK:
        mock_id = f"mail-mock-{secrets.token_hex(6)}"
        log.info(
            "graph.send_mail.mock", send_as=send_as, to=",".join(to_addresses),
            subject=subject, attachments=len(attachments or []),
        )
        return GraphEmailResult(message_id=mock_id, accepted=True)

    message: dict = {
        "subject": subject,
        "body": {
            "contentType": "HTML" if html_body else "Text",
            "content": html_body or text_body,
        },
        "toRecipients": [
            {"emailAddress": {"address": a}} for a in to_addresses
        ],
    }
    if reply_to:
        message["replyTo"] = [{"emailAddress": {"address": reply_to}}]
    if attachments:
        message["attachments"] = [
            {
                "@odata.type": "#microsoft.graph.fileAttachment",
                "name": a.filename,
                "contentType": a.content_type,
                "contentBytes": base64.b64encode(a.content).decode("ascii"),
            }
            for a in attachments
        ]
    if headers:
        # Internet headers must be x-prefixed; Graph rejects arbitrary names.
        message["internetMessageHeaders"] = [
            {"name": k if k.lower().startswith("x-") else f"x-{k}", "value": v}
            for k, v in headers.items()
        ]

    async with httpx.AsyncClient(timeout=30.0) as client:
        token = await _get_access_token(client)
        resp = await client.post(
            f"{_GRAPH}/users/{send_as}/sendMail",
            headers={"Authorization": f"Bearer {token}"},
            json={"message": message, "saveToSentItems": True},
        )
    if resp.status_code not in (200, 202):
        # 403 here is almost always the Application Access Policy or missing
        # Mail.Send consent — say so, because the generic message sends people
        # hunting through code instead of the tenant.
        hint = ""
        if resp.status_code == 403:
            hint = (
                " (403 usually means Mail.Send consent is missing, or the "
                f"Application Access Policy does not include {send_as})"
            )
        raise DegradedMode(
            f"Graph sendMail returned {resp.status_code}.{hint}",
            details={"body": resp.text[:300], "send_as": send_as},
        )
    # sendMail returns 202 with an empty body — Graph assigns the id internally.
    return GraphEmailResult(
        message_id=resp.headers.get("request-id", "<graph-accepted>"), accepted=True
    )
