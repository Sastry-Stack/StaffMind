# Mudila — Teams Bot

Phase 2a deliverable. The bot is the Teams-side surface for AGT-02
(capture) and AGT-MUDILA (NL Q&A). Every conversation lands at the
StaffMind API's webhook endpoints, never at a side-channel.

## How it fits

```
User in Teams ──▶ Bot Framework ──▶ POST /api/v1/webhooks/teams-message
                                         │
                                         ├─▶ AGT-MUDILA (NL Q&A)         ── query → reply card
                                         └─▶ AGT-02      (NL capture)    ── mutation → HITL → /ai-decisions
```

## Deploy (ops)

1. Provision an Entra ID app registration with `BotChannel.Manage.All`,
   `Chat.ReadWrite`, `User.Read` permissions.
2. Replace `REPLACE_WITH_ENTRA_APP_ID` in `manifest.json` with that app id.
3. Replace icon files (`icon-color.png` 192×192, `icon-outline.png` 32×32).
4. Zip the folder → upload to Teams App Catalog → "Upload a custom app".
5. Set StaffMind env:
   ```
   GRAPH_TEAMS_BOT_APP_ID=<entra-app-id>
   GRAPH_TEAMS_BOT_APP_SECRET=<entra-app-secret>
   GRAPH_TEAMS_BOT_WEBHOOK_SECRET=<32-byte hex; rotate quarterly>
   ```
6. Subscribe to Graph change-notifications for `/chats/{chat-id}/messages`
   pointing the `notificationUrl` at
   `https://staffmind.<env>.pinacca.com/api/v1/webhooks/teams-message`.

## Probe

```
python3 scripts/probe_teams_webhook.py \
    --api-url https://staffmind-staging.pinacca.com \
    --user-text "How is SRG?" \
    --teams-user-id <upn>
```

(Probe sends a synthetic notification payload signed with the configured
webhook secret; asserts a 200 and a non-empty reply.)

## Iron Rule alignment

* **IR-5 HITL:** capture intents emit an `AgentDecision` with
  `hitl_status=PENDING`. The bot replies with an adaptive card
  containing an "Approve in StaffMind" link to `/ai-decisions`. Nothing
  mutates until the user clicks approve in the StaffMind UI.
* **IR-8 Degraded mode:** webhook handler verifies the shared-secret
  header; mismatched signatures return 401 (no DegradedMode — that's
  a security boundary, not an integration outage). LLM failures inside
  the agent propagate as DegradedMode → user sees a "service unavailable"
  reply card.
* **IR-9 No premature completion:** this bot manifest + handler ship in
  Phase 2a, but the bot is NOT considered "live" until the Entra
  registration + Graph subscription complete in staging. See
  `devils-advocate/wave-2a-followups-pass.md` §"What I have NOT proven".
