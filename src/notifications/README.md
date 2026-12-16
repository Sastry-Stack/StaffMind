# Outbound email — the port and its adapters

Every email this platform sends leaves through **one** function, and no calling
code knows which provider carried it.

```
UI actions ─┐
background  ├──▶  EmailService  ──▶  notifications/email.py  ──▶  adapter  ──▶  provider
webhooks    │   (who / what / whether)      (the port)        (acs|graph|smtp)
jobs, CLI ──┘        audit row                 transport
```

## How to send an email

You almost certainly should **not** call the port. Call the notification
service, which owns the recipient policy, the test-mode guard and the audit
row:

```python
from src.services.email_service import EmailService

await EmailService(session, actor).send(
    to_address=contact.email,
    subject="Your proposal",
    text_body=text,
    html_body=html,
    purpose="send_proposal",          # lands in the audit row
    reply_to=owner.email,             # a customer reply reaches a human
    attachments=[Attachment(filename="proposal.pdf", content=pdf_bytes)],
    entity_type="opportunity", entity_id=opp.id,
)
```

`EmailService.send` raises on refusal or failure. A caller whose business state
depends on delivery (a proposal that flips a quote to SENT) **must not** catch;
a best-effort caller may.

The architecture test (`tests/test_email_architecture.py`) fails the build if a
second module imports the port directly.

## How to switch provider

Configuration only — no code change, no redeploy of a different build:

```bash
EMAIL_PROVIDER=acs        # acs | graph | smtp | resend
EMAIL_SENDER=staffmind-dev@<your-verified-domain>.azurecomm.net
AZURE_COMMUNICATION_CONNECTION_STRING=endpoint=https://…;accesskey=…
EMAIL_ENABLED=true        # false → every send logs its intent and returns success
EMAIL_MAX_RETRIES=2       # transient failures only; the adapter classifies
```

Two selections are made per message and override the config default, because
they are business decisions rather than deployment ones:

| Situation | Provider used | Why |
|---|---|---|
| `send_as` resolved + Graph enabled | `graph` | The mail must come **from the salesperson's mailbox** — their Sent Items, replies to them. ACS sends from a verified *domain*, so it cannot do this. |
| Org configured its own relay in Settings → Email Integration | `smtp` | Their credentials, their relay. |
| Everything else | `EMAIL_PROVIDER` | The deployment default (ACS). |

## How to add a provider

1. Add `src/notifications/providers/<name>.py` with a class exposing
   `name`, `configured`, `max_message_bytes`, `is_permanent_error(exc)` and
   `async send(OutboundMessage) -> ProviderSendResult`.
2. Add one branch to `_build_provider` in `email.py` and one entry to
   `_KNOWN_PROVIDERS`.

That is the whole change. `providers/resend.py` is a deliberate stub showing
the shape.

## What lives where — and why

**The port** owns everything that must be true for *every* provider:

- **the disabled switch** — `EMAIL_ENABLED=false` logs the intent and returns
  success, so a silenced channel never explodes inside a business flow;
- **the size budget** — trimmed against the *adapter's* declared ceiling, with
  the dropped filenames appended to the body. A recipient must never get a
  message referring to an attachment that silently vanished;
- **retries with exponential backoff** — only for failures the adapter calls
  transient. A rejected address cannot become valid inside a backoff window;
- **redacted logging** — provider, message id, recipient *count*, byte totals.
  Never a full address, never a body, never an attachment filename.

**The adapter** owns its provider's quirks, and nothing else may know them:

| Adapter | Raw budget | Notes |
|---|---|---|
| `acs` | 7 MB | ACS caps the *encoded* message at 10 MB; base64 costs ~33%, so 7 MB raw is the honest ceiling. |
| `graph` | 3 MB | Simple `sendMail` carries attachments inline and rejects ~4 MB+. Larger needs an upload session (not implemented). |
| `smtp` | 18 MB | Most relays cap ~25 MB encoded. |
| `resend` | — | Stub. |

## Secrets

`AZURE_COMMUNICATION_CONNECTION_STRING` comes from the environment (Key Vault
in Azure) and is never stored in the database, never returned by an API, and
never editable in the admin UI. `provider_status()` reports **configured
yes/no** and nothing else — no value, no masked prefix.

**One documented deviation:** an org may store its *own* SMTP relay credentials
(host/username/password, encrypted at rest) via Settings → Email Integration.
That path predates this port; removing it would break every org already using
its own relay. Those credentials are still never returned by any API — the
response carries `smtp_auth_configured: true` and nothing more.

## SMTP has an expiry date

Microsoft is retiring Basic authentication for Exchange Online SMTP AUTH client
submission: unchanged through December 2026, disabled by default for existing
tenants at the end of December 2026, final removal to be announced in H2 2027.
The SMTP adapter is for on-prem or customer-mandated relays; if it is still
pointed at Exchange Online after that, it must move to **OAuth, not Basic
auth**.

## Templates

Phase 1 (today): templates are code — functions returning subject + html with
typed variables (`src/services/email_rules.py` and the template services).
No editor, no provider-hosted template system: a vendor's template engine is
lock-in that no adapter layer can undo.

Phase 2, only if business users must edit copy without a developer: constrained
block/Markdown editing rendered into a developer-owned, Outlook-safe HTML
shell — never a free-form HTML WYSIWYG. Outlook renders with the Word engine
(no flexbox, no grid, unreliable `<div>` layout), so a generic rich-text editor
produces HTML that previews perfectly in a browser and breaks where enterprise
recipients actually read it.
