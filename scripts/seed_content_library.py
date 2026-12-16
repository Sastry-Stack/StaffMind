"""Seed the Email Hub + Knowledge Base with enterprise content.

Authors a curated, workflow-grounded content library into the live app via
the REST API (as an author/admin), so the records carry a real org_id and
author_user_id through the normal service layer — no direct DB writes.

Idempotent: skips any email template / KB article whose name/title already
exists in the org (case-insensitive), so it is safe to re-run.

Usage (host):
    python scripts/seed_content_library.py

Env overrides:
    API_BASE        default http://localhost:8700/api/v1
    SEED_EMAIL      default org.admin.dev@pinacca.com
    SEED_PASSWORD   default dev

Scope note: DevOps/repository email templates are included as reusable
copy/send boilerplate. There are deliberately NO Knowledge Base articles for
Azure DevOps / pull-request / branch workflows, because this StaffMind has no such
feature and KB articles document the product — fabricating them would mislead.
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request

API_BASE = os.environ.get("API_BASE", "http://localhost:8700/api/v1")
SEED_EMAIL = os.environ.get("SEED_EMAIL", "org.admin.dev@pinacca.com")
SEED_PASSWORD = os.environ.get("SEED_PASSWORD", "dev")

FOOTER = (
    "StaffMind · Pinacca — AI-native StaffMind & sales-intelligence platform.\n"
    "You are receiving this because you collaborate on this record. "
    "Manage preferences in Settings → Notifications."
)


def email_body(style, header, greeting, paras, cta_label, cta_link, footer=FOOTER):
    """Assemble a structured enterprise email: header · greeting · body · CTA · footer."""
    out = [f"[{style}]   {header}", "=" * 56, "", greeting, ""]
    for p in paras:
        out += [p, ""]
    out += [f"ACTION  →  {cta_label}", f"           {cta_link}", "", "-" * 56, footer]
    return "\n".join(out)


# ─── EMAIL TEMPLATES ─────────────────────────────────────────────────────────
# (name, category, subject, style, header, greeting, [paras], cta_label, cta_link)

_EMAILS_RAW = [
    # ---- Lead Management ----
    ("New Lead Assignment", "Lead Management",
     "New lead assigned to you: {{lead_name}}", "ACTION REQUIRED",
     "A new lead is now in your queue",
     "Hi {{user_name}},",
     ["You have been assigned a new lead — {{lead_name}} from {{account_name}}, sourced via {{lead_source}}.",
      "Our MQL scoring agent rated this lead {{score}}/100. First-touch SLA starts now — log your first activity to move it from New to Attempting Contact.",
      "Tip: open the lead, review the AI enrichment summary, and use the call-prep brief before reaching out."],
     "Open the lead", "{{dashboard_link}}"),

    ("Lead Status Updated", "Lead Management",
     "Lead status changed: {{lead_name}} is now {{stage_name}}", "FYI",
     "Lead status update",
     "Hi {{user_name}},",
     ["{{lead_name}} has moved to the {{stage_name}} stage in the lead lifecycle (New → Attempting Contact → Engaged).",
      "Keep the trail current — every logged call, email, or meeting feeds the AI scoring and at-risk signals."],
     "View lead activity", "{{dashboard_link}}"),

    ("Lead Qualification Completed", "Lead Management",
     "{{lead_name}} is qualified — ready to promote", "SUCCESS",
     "Qualification complete",
     "Hi {{user_name}},",
     ["{{lead_name}} has cleared both qualification gates: the MQL gate (marketing-qualified) and the SQL gate (sales-qualified, with a documented rationale).",
      "This lead is now eligible to be promoted to an opportunity. Confirm the account, service offering, and region, then convert."],
     "Promote to opportunity", "{{dashboard_link}}"),

    ("Lead Follow-up Reminder", "Lead Management",
     "Follow-up due: {{lead_name}}", "REMINDER",
     "This lead is going quiet",
     "Hi {{user_name}},",
     ["{{lead_name}} hasn't had a logged activity recently and is approaching its first-touch / follow-up SLA.",
      "Stale leads decay fast. Log a call or email now to keep momentum and protect your conversion rate."],
     "Work the lead", "{{dashboard_link}}"),

    ("Lead Converted to Opportunity", "Lead Management",
     "Promoted: {{lead_name}} → {{opportunity_name}}", "SUCCESS",
     "Lead promoted to opportunity",
     "Hi {{user_name}},",
     ["{{lead_name}} has been promoted to a new opportunity: {{opportunity_name}}.",
      "The deal enters the pipeline at the Qualifying stage. Set the expected close date, TCV, and primary contact to unlock accurate forecasting."],
     "Open the opportunity", "{{dashboard_link}}"),

    ("Lead Rejected / Closed", "Lead Management",
     "Lead disqualified: {{lead_name}}", "FYI",
     "Lead closed without conversion",
     "Hi {{user_name}},",
     ["{{lead_name}} has been disqualified. Reason on file: {{reason}}.",
      "The lead is retained for reporting and win/loss learning — the AI win/loss-mining agent uses closed leads to sharpen future scoring."],
     "Review closed lead", "{{dashboard_link}}"),

    # ---- Opportunity Management ----
    ("Opportunity Created", "Opportunity Management",
     "New opportunity: {{opportunity_name}}", "FYI",
     "A new deal is in the pipeline",
     "Hi {{user_name}},",
     ["{{opportunity_name}} has been created for {{account_name}} with an estimated TCV of {{deal_value}}.",
      "It starts at the Qualifying stage. Add stakeholders, tag the relevant goal, and log your first activity in the Deal Room to start the collaboration trail."],
     "Open the Deal Room", "{{dashboard_link}}"),

    ("Opportunity Stage Updated", "Opportunity Management",
     "{{opportunity_name}} advanced to {{stage_name}}", "FYI",
     "Pipeline stage updated",
     "Hi {{user_name}},",
     ["{{opportunity_name}} has advanced to the {{stage_name}} stage (Qualifying → Developing → Proposing → Closing).",
      "Probability and forecast weighting update automatically with the stage. Confirm the close date and proposal status are current."],
     "View the deal", "{{dashboard_link}}"),

    ("Opportunity Approval Request", "Opportunity Management",
     "Approval needed: {{opportunity_name}}", "APPROVAL REQUIRED",
     "Your sign-off is requested",
     "Hi {{user_name}},",
     ["{{opportunity_name}} requires your approval before it can proceed (discount, down-size, or close action).",
      "Deal value: {{deal_value}}. Please review the supporting notes and the AI deal-health read, then approve or decline."],
     "Review & approve", "{{approval_link}}"),

    ("Opportunity Won", "Opportunity Management",
     "Closed-Won: {{opportunity_name}}", "SUCCESS",
     "Deal won — congratulations",
     "Hi {{user_name}},",
     ["{{opportunity_name}} has been marked Closed-Won at {{deal_value}}. Outstanding work.",
      "The win is now feeding Book-of-Business and forecast actuals. A delivery hand-off has been triggered — confirm the provisional-vs-final TCV so revenue recognition stays clean."],
     "View the won deal", "{{dashboard_link}}"),

    ("Opportunity Lost", "Opportunity Management",
     "Closed-Lost: {{opportunity_name}}", "FYI",
     "Deal closed-lost",
     "Hi {{user_name}},",
     ["{{opportunity_name}} has been marked Closed-Lost. Reason: {{reason}}.",
      "Capturing the loss reason and competitor matters — the win/loss-mining agent turns these into pattern insights that improve future qualification and positioning."],
     "Review loss details", "{{dashboard_link}}"),

    ("Revenue Forecast Alert", "Opportunity Management",
     "Forecast alert: gap to target this quarter", "ALERT",
     "Quarterly forecast needs attention",
     "Hi {{user_name}},",
     ["Your committed forecast is tracking behind target for the current quarter based on weighted pipeline and Book-of-Business commitments.",
      "Review at-risk deals and closing-stage opportunities — the forecasting view shows the Target / BoB / Forecast / Gap picture in one place."],
     "Open Forecasting", "{{dashboard_link}}"),

    ("Opportunity Follow-up Reminder", "Opportunity Management",
     "Follow-up due: {{opportunity_name}}", "REMINDER",
     "This deal is stalling",
     "Hi {{user_name}},",
     ["{{opportunity_name}} has been sitting in the {{stage_name}} stage longer than expected with no recent activity.",
      "Deals that stall lose momentum and slip. Log a next step or schedule the next stakeholder touch from the Deal Room."],
     "Open the Deal Room", "{{dashboard_link}}"),

    # ---- Pipeline & Workflow ----
    ("Pipeline Stage Transition", "Pipeline & Workflow",
     "Stage transition: {{opportunity_name}} → {{stage_name}}", "FYI",
     "Pipeline movement recorded",
     "Hi {{user_name}},",
     ["{{opportunity_name}} has transitioned into the {{stage_name}} stage. Days-in-stage has reset and forecast weighting has been recalculated.",
      "Use the Pipeline board to see how this changes your stage distribution and weighted value."],
     "Open the Pipeline board", "{{dashboard_link}}"),

    ("Workflow Pending Approval", "Pipeline & Workflow",
     "Pending approval in your queue", "APPROVAL REQUIRED",
     "An item is awaiting your decision",
     "Hi {{user_name}},",
     ["An item has entered your approval queue and is blocked until you act — this may be an MQL/SQL gate, a hand-off, or a deal action.",
      "Approvals route to leadership/ops/admin roles. Please clear the queue so the workflow can continue."],
     "Open Approvals", "{{approval_link}}"),

    ("SLA / Risk Alert", "Pipeline & Workflow",
     "SLA at risk: {{opportunity_name}}", "ALERT",
     "An SLA threshold is about to breach",
     "Hi {{user_name}},",
     ["{{opportunity_name}} is approaching an SLA threshold (response time / days-in-stage / follow-up cadence).",
      "Acting before the breach protects the customer experience and keeps the deal off the escalation list."],
     "Take action now", "{{dashboard_link}}"),

    ("Escalation Notification", "Pipeline & Workflow",
     "Escalation: {{opportunity_name}}", "ALERT",
     "A record has been escalated to you",
     "Hi {{user_name}},",
     ["{{opportunity_name}} has been escalated for leadership attention due to risk, stall, or a blocked approval.",
      "Please review the deal history and AI risk signals, then unblock or reassign as appropriate."],
     "Review escalation", "{{dashboard_link}}"),

    ("AI Risk Detection Alert", "Pipeline & Workflow",
     "AI flagged a deal at risk: {{opportunity_name}}", "AI INSIGHT",
     "Risk detected by the AT-RISK agent",
     "Hi {{user_name}},",
     ["The AT-RISK agent has flagged {{opportunity_name}} based on signals such as cooling engagement, days-in-stage, and value-at-stake.",
      "This is a predictive heads-up, not a verdict. Open the deal to see the contributing signals and decide the next best action."],
     "Investigate the deal", "{{dashboard_link}}"),

    # ---- User Management ----
    ("New User Registration", "User Management",
     "New user registered: {{user_name}}", "FYI",
     "A new user has signed up",
     "Hello,",
     ["{{user_name}} has registered for StaffMind and is awaiting administrator approval before they can sign in.",
      "Accounts remain inactive until approved — this is the tenant security gate that keeps access controlled."],
     "Review registrations", "{{approval_link}}"),

    ("Pending Approval Notification", "User Management",
     "Approval needed: activate {{user_name}}", "APPROVAL REQUIRED",
     "A user account needs your approval",
     "Hi {{user_name}},",
     ["A pending account is waiting for activation. Approving it grants sign-in access; assigning the right role controls what they can see and do.",
      "Please confirm the person is legitimate and scope their role to least privilege."],
     "Approve the user", "{{approval_link}}"),

    ("User Approved", "User Management",
     "Your StaffMind account is active", "SUCCESS",
     "Welcome aboard — you're in",
     "Hi {{user_name}},",
     ["Your account has been approved and activated with the role {{role_name}}. You can now sign in.",
      "New here? Start with the Knowledge Base 'Getting Started' guide to learn the lead-to-won lifecycle and the AI features available to your role."],
     "Sign in to StaffMind", "{{dashboard_link}}"),

    ("Password Reset", "User Management",
     "Reset your StaffMind password", "SECURITY",
     "Password reset requested",
     "Hi {{user_name}},",
     ["We received a request to reset your password. Use the secure link below — it expires shortly for your protection.",
      "If you did not request this, you can safely ignore this message; your password will remain unchanged."],
     "Reset password", "{{reset_link}}"),

    ("Role Assignment", "User Management",
     "Your role has been updated to {{role_name}}", "FYI",
     "Role and permissions updated",
     "Hi {{user_name}},",
     ["Your role in StaffMind is now {{role_name}}. Role-based access controls which modules, reports, and approvals you can use.",
      "Some navigation items may appear or disappear to match your new permissions."],
     "Explore your dashboard", "{{dashboard_link}}"),

    ("Access Revoked", "User Management",
     "Your StaffMind access has changed", "SECURITY",
     "Access has been revoked",
     "Hi {{user_name}},",
     ["Your access to StaffMind (or to specific modules) has been revoked by an administrator.",
      "If you believe this is in error, contact your administrator or sales-operations team."],
     "Contact an administrator", "{{dashboard_link}}"),

    # ---- DevOps & Repository (reusable boilerplate; not app-triggered) ----
    ("Repo Access Granted", "DevOps & Repository",
     "Access granted: {{repo_name}}", "FYI",
     "You now have repository access",
     "Hi {{user_name}},",
     ["You have been granted access to the {{repo_name}} repository. Clone it and review the contribution guidelines before your first commit.",
      "Follow branch-naming and pull-request conventions so reviews stay fast and clean."],
     "Open the repository", "{{repo_name}}"),

    ("Branch Created", "DevOps & Repository",
     "Branch created in {{repo_name}}: {{branch_name}}", "FYI",
     "A new branch is ready",
     "Hi {{user_name}},",
     ["The branch {{branch_name}} has been created in {{repo_name}}. Base your work here and keep commits scoped and descriptive.",
      "Open a pull request early for visibility — small, frequent reviews beat one large merge."],
     "View the branch", "{{repo_name}}"),

    ("Pull Request Raised", "DevOps & Repository",
     "Review requested: PR in {{repo_name}}", "ACTION REQUIRED",
     "A pull request needs your review",
     "Hi {{user_name}},",
     ["A pull request has been raised in {{repo_name}} on branch {{branch_name}} and you've been added as a reviewer.",
      "Please review the diff, leave comments, and approve or request changes so the author can keep moving."],
     "Review the pull request", "{{pr_link}}"),

    ("Merge Approval Required", "DevOps & Repository",
     "Merge approval required: {{repo_name}}", "APPROVAL REQUIRED",
     "A merge is blocked on your approval",
     "Hi {{user_name}},",
     ["A pull request in {{repo_name}} is ready to merge but requires your sign-off to satisfy branch protection.",
      "Confirm checks have passed and the change is sound, then approve to unblock the merge."],
     "Approve the merge", "{{pr_link}}"),

    ("PR Approved", "DevOps & Repository",
     "Your pull request was approved", "SUCCESS",
     "Pull request approved",
     "Hi {{user_name}},",
     ["Your pull request in {{repo_name}} (branch {{branch_name}}) has been approved.",
      "You're clear to merge once all required checks are green."],
     "Open the pull request", "{{pr_link}}"),

    ("Merge Completed", "DevOps & Repository",
     "Merged into {{branch_name}}: {{repo_name}}", "SUCCESS",
     "Merge completed",
     "Hi {{user_name}},",
     ["Your changes in {{repo_name}} have been merged into {{branch_name}}. Nicely done.",
      "Delete the source branch if it's no longer needed, and watch the pipeline for the resulting build."],
     "View the merge", "{{repo_name}}"),

    ("Build / Deployment Alert", "DevOps & Repository",
     "Pipeline status: {{repo_name}}", "ALERT",
     "Build / deployment status update",
     "Hi {{user_name}},",
     ["The build/deployment pipeline for {{repo_name}} on {{branch_name}} has reported a status change.",
      "If it failed, check the logs and the most recent merge; if it deployed, verify the target environment is healthy."],
     "Open the pipeline run", "{{repo_name}}"),

    # ---- AI Notifications ----
    ("AI Recommendation Generated", "AI Notifications",
     "AI next-best-action for you", "AI INSIGHT",
     "A recommendation is ready",
     "Hi {{user_name}},",
     ["StaffMind AI has generated a next-best-action recommendation based on your pipeline, recent activity, and engagement signals.",
      "Recommendations are decision support — you stay in control. Review the reasoning before you act."],
     "View recommendation", "{{dashboard_link}}"),

    ("AI Opportunity Insight", "AI Notifications",
     "AI insight on {{opportunity_name}}", "AI INSIGHT",
     "Deal intelligence update",
     "Hi {{user_name}},",
     ["StaffMind AI has refreshed the deal-health read on {{opportunity_name}}, weighing probability, days-in-stage, value, and stage progression.",
      "Use it to prioritise: where to spend time, which stakeholders to engage, and what's threatening the close."],
     "Open deal insights", "{{dashboard_link}}"),

    ("AI Lead Score Alert", "AI Notifications",
     "AI scored {{lead_name}}: {{score}}/100", "AI INSIGHT",
     "Lead score update",
     "Hi {{user_name}},",
     ["The MQL-scoring agent has scored {{lead_name}} at {{score}}/100 based on firmographics, source, and engagement.",
      "High scores warrant a fast first touch. The score is a recommendation that feeds the MQL gate — final qualification stays a human decision."],
     "Open the lead", "{{dashboard_link}}"),

    ("AI Forecast Warning", "AI Notifications",
     "AI forecast warning for this quarter", "AI INSIGHT",
     "Forecast confidence has shifted",
     "Hi {{user_name}},",
     ["StaffMind AI has detected a drop in forecast confidence driven by at-risk deals, slipping close dates, or stalling pipeline.",
      "Review the contributing deals early — small corrections now are cheaper than a quarter-end surprise."],
     "Open Forecasting", "{{dashboard_link}}"),
]

EMAILS = [
    {
        "name": r[0], "category": r[1], "subject": r[2],
        "body": email_body(r[3], r[4], r[5], r[6], r[7], r[8]),
        "is_shared": True,
    }
    for r in _EMAILS_RAW
]


# ─── KNOWLEDGE BASE ARTICLES (real features only) ────────────────────────────
# (title, category, tags, body)

ARTICLES = [
    ("Welcome to StaffMind", "Getting Started", "onboarding,overview,getting-started",
     """# Welcome to StaffMind

StaffMind is an **AI-native** sales platform for Pinacca — it pairs a classic StaffMind lifecycle (Leads → Opportunities → Pipeline → Forecast) with AI agents that score, enrich, and flag risk so your team spends time where it matters.

## The big picture
1. **Leads** are captured and qualified through two gates (MQL, then SQL).
2. Qualified leads are **promoted to Opportunities**.
3. Opportunities move through four **pipeline stages** to a Won/Lost close.
4. **Forecasting & Book-of-Business** roll your committed deals up against target.
5. **AI agents** assist at every step — scoring leads, prepping calls, flagging at-risk deals, and mining win/loss patterns.

## Find your way around
- **Dashboard** — your role-aware home: KPIs, quick actions, and AI insights.
- **Sales** — Pipeline board, Leads, Opportunities, and the Deal Room.
- **Intelligence** — Reports, Forecasting, AI Assistant/Agents, Knowledge Base.
- **Engagement** — Activities and the Email Hub.

## First steps
- Set your profile and confirm your role with an admin.
- Read **The StaffMind Lifecycle: Lead to Closed-Won** for the end-to-end flow.
- Skim **AI Insights & Recommendations Explained** to understand what the agents do (and don't) decide for you.

> What you see is gated by your role. If a menu item is missing, your role doesn't include it — that's by design, not a bug."""),

    ("The StaffMind Lifecycle: Lead to Closed-Won", "Getting Started", "lifecycle,leads,opportunities,pipeline,overview",
     """# The StaffMind Lifecycle: Lead to Closed-Won

This is the spine of StaffMind. Every record travels this path.

## 1. Lead capture
Leads enter from inbound channels or manual entry, each tagged with a **source**. The MQL-scoring agent rates new leads to help you prioritise.

## 2. Lead lifecycle
A lead moves through: **New → Attempting Contact → Engaged**. Log every call, email, and meeting — activity drives both SLAs and AI signals.

## 3. Qualification (two gates)
- **MQL gate** — is this marketing-qualified? The AI score is a recommendation; a human approves or rejects.
- **SQL gate** — is this sales-qualified? Approval requires a documented rationale.

## 4. Promotion
A fully-qualified lead is **Promoted to an Opportunity** (the action formerly called "convert"). The deal enters the pipeline at **Qualifying**.

## 5. Opportunity & pipeline
The deal advances **Qualifying → Developing → Proposing → Closing**, accumulating stakeholders, partners, goals, and activity in the **Deal Room**.

## 6. Close
- **Closed-Won** (optionally provisional) triggers a delivery hand-off and feeds Book-of-Business.
- **Closed-Lost** captures a reason and competitor for win/loss learning.

## 7. Forecast & learning
Won/lost outcomes feed Forecasting and the win/loss-mining agent, which sharpens future scoring and positioning."""),

    ("Email Hub: Templates for Every Workflow", "Getting Started", "email,templates,engagement,notifications",
     """# Email Hub: Templates for Every Workflow

The **Email Hub** is a shared library of reusable email templates aligned to StaffMind workflows — lead assignment, stage updates, approvals, AI alerts, and more.

## How it works
Templates are **content you copy or open in your mail client** — StaffMind does not send mail on your behalf. This keeps you in control of every outbound message.

## Using a template
1. Open **Engagement → Email Hub**.
2. Search or filter by category (Lead Management, Opportunity Management, Pipeline & Workflow, etc.).
3. Open a template to preview the subject and body.
4. **Copy** it to your clipboard, or **Open in mail client** to start a pre-filled draft.
5. Replace the `{{placeholders}}` (e.g. `{{user_name}}`, `{{opportunity_name}}`, `{{dashboard_link}}`) with real values.

## Authoring (author roles only)
Managers, sales-ops, marketing, exec, and admins can **create, edit, and delete** templates, and choose whether each is shared org-wide or kept private. Everyone can read and use shared templates.

## Placeholders
Templates use double-brace tokens like `{{lead_name}}` and `{{approval_link}}`. Fill them in before sending — they are intentionally generic so one template serves many situations."""),

    ("Working Leads: Capture to Qualification", "Sales StaffMind Workflows", "leads,mql,sql,qualification,activities",
     """# Working Leads: Capture to Qualification

## Capture
New leads carry a **source channel**, an optional estimated value, and (once scored) an **MQL score** from the AI agent. Assign an owner so SLAs start.

## Move the lead
Progress the status as you engage:
- **New** — untouched; first-touch SLA is running.
- **Attempting Contact** — outreach started.
- **Engaged** — two-way conversation underway.

Log activities as you go — they're the evidence trail behind scoring, at-risk signals, and reporting.

## Qualify through the gates
1. **MQL gate.** Review the AI recommendation and firmographics, then **approve** or **reject**.
2. **SQL gate.** Confirm sales-readiness and record a **rationale** on approval — this is required and audited.

## Outcomes
- **Promote** a qualified lead to an opportunity.
- **Disqualify / close** with a reason if it isn't a fit — closed leads still feed win/loss learning.

## Tips
- Don't let leads go stale; the follow-up reminder exists for a reason.
- A high AI score is a prompt to move fast, not a guarantee — you make the call."""),

    ("Lead Qualification: The MQL & SQL Gates", "Sales StaffMind Workflows", "mql,sql,approvals,qualification,gates",
     """# Lead Qualification: The MQL & SQL Gates

StaffMind qualifies leads through **two explicit gates**. Both are human decisions; AI assists but never auto-qualifies.

## MQL — Marketing Qualified Lead
Asks: *is this worth sales' time?* The MQL-scoring agent produces a recommendation and a score; an authorised user **approves** (advance) or **rejects** (disqualify).

MQL statuses you'll see: `pending`, `agent_recommended`, `approved`, `rejected`, `not_applicable`.

## SQL — Sales Qualified Lead
Asks: *is this a real sales opportunity?* Approval requires a **documented rationale** captured against the lead for audit and coaching.

SQL statuses: `pending`, `approved`, `rejected`.

## Why two gates?
Separating marketing fit from sales readiness keeps the pipeline clean and forecasts honest — only twice-qualified leads become opportunities.

## Who can approve?
Qualification approvals are gated to leadership / sales-ops / admin roles via the **Approvals** queue. Reps work the lead; approvers clear the gates."""),

    ("The Opportunity Lifecycle", "Opportunity Lifecycle", "opportunities,stages,close,won,lost,deal-room",
     """# The Opportunity Lifecycle

An opportunity is a qualified deal moving toward a close.

## The four stages
1. **Qualifying** — confirm fit, budget, and stakeholders.
2. **Developing** — build the solution and business case.
3. **Proposing** — proposal issued; negotiation underway.
4. **Closing** — final approvals and signature.

Probability and forecast weighting track the stage. **Days-in-stage** is watched — long stalls draw an at-risk flag.

## Key fields
- **TCV** (total contract value) and currency
- **Expected close date**
- **Primary contact** and account stakeholders
- **Heat** (hot / warm / cold), **sub-status**, tagged **goals**, and **partners**

## Closing a deal
- **Closed-Won** — optionally *provisional* until final TCV is confirmed; triggers a delivery hand-off and updates Book-of-Business.
- **Closed-Lost** — record a **reason** and optional **competitor** for win/loss mining.
- **Down-size** — reduce TCV on a won deal with a reason; the delivery feed is retrofitted.

## The Deal Room
Use the **Deal Room** to collaborate on a single deal — live activity timeline, inline activity logging, shared notes, stakeholders, and partners in one place."""),

    ("Using the Deal Room", "Opportunity Lifecycle", "deal-room,collaboration,activities,notes,stakeholders",
     """# Using the Deal Room

The **Deal Room** is the collaboration workspace for your open deals.

## The hub
Open **Sales → Deal Room** to see your open opportunities as room cards, grouped by attention:
- **Needs attention** — AI at-risk flag, stalled (>21 days in stage), or cold heat.
- **Closing ≤30 days** — deals with a near-term expected close.
- **All open** — everything still in play.

Search and filter by stage to narrow the view.

## Inside a room
Click **Enter room** to open the deal's workspace:
- **Activity timeline** — every logged touch, newest first.
- **Log activity** — record a call, email, meeting, note, or task inline; it's saved against the deal immediately.
- **Deal notes** — shared context that persists on the opportunity.
- **Stakeholders** — contacts on the deal's account, with their role.
- **Partners** — solution and technology partners attached to the deal.

Need the full record (stage controls, close actions, down-size)? Use **Full detail** to jump to the deal page."""),

    ("Managing Your Sales Pipeline", "Pipeline Management", "pipeline,stages,board,forecast,bulk-move",
     """# Managing Your Sales Pipeline

The **Pipeline** board visualises every open opportunity by stage so you can see — and shape — your weighted value.

## The board
Columns map to the four real stages: **Qualifying, Developing, Proposing, Closing**. Each deck shows a clear count; a **Total** deck is selected by default.

## Working the board
- Click a **stage deck** to filter the board to that stage.
- Use the **date filters** to focus a period.
- **Bulk-move** deals between stages — the current stage is hidden from the move options so you only pick a real destination.
- Filter to **at-risk** deals to triage what the AI has flagged.

## Reading the signals
- **Days-in-stage** highlights stalls.
- **Heat** (hot/warm/cold) reflects engagement.
- The **at-risk** flag comes from the AT-RISK agent — a predictive heads-up, not a verdict.

## From board to action
Open any deal to advance its stage, or jump into the **Deal Room** to collaborate. Pipeline health flows straight into **Forecasting**."""),

    ("AI Insights & Recommendations Explained", "AI Insights & Recommendations", "ai,recommendations,scoring,at-risk,human-in-the-loop",
     """# AI Insights & Recommendations Explained

StaffMind is AI-native, but **decision support, not autopilot** — agents recommend; people decide.

## The agents
- **MQL scoring** — rates new leads 0–100 to help you prioritise; feeds the MQL gate.
- **Lead enrichment** — fills in firmographic context on a lead/account.
- **Call-prep** — generates a briefing before an outreach.
- **AT-RISK detection** — flags deals likely to slip, using engagement, days-in-stage, and value-at-stake.
- **Win/loss mining** — turns closed deals into pattern insights.
- **Sentiment** — reads engagement tone from captured conversations.

## How to use them
1. Treat scores and flags as **prompts**, not conclusions.
2. Open the record to see the **contributing signals**.
3. Make the human call — approve, act, or override.

## Human-in-the-loop
Qualification gates, approvals, and closes always require a person. AI never silently changes a record's outcome. This keeps the pipeline trustworthy and your forecast defensible."""),

    ("AI Agents & Workflow Automation", "AI Insights & Recommendations", "ai,agents,automation,cockpit,telemetry",
     """# AI Agents & Workflow Automation

The **AI Agents** cockpit is where leadership/ops configure and monitor the agents that assist your team.

## What you can see
- **Registry** — which agents are available and enabled.
- **Telemetry** — how often agents run and their impact.
- **Budget & thresholds** — guardrails on AI usage.

## What agents automate
Agents handle the *toil* around the workflow — scoring inbound leads, enriching records, prepping calls, scanning for at-risk deals, and mining win/loss patterns — so reps focus on selling and managers on coaching.

## What stays manual
- Qualifying a lead (MQL/SQL gates)
- Approving deal actions
- Closing won/lost
- Reassigning or escalating

## Governance
Agent activity is gated by role and bounded by configured thresholds and budget. Telemetry gives leadership a clear view of where AI is — and isn't — moving the needle."""),

    ("Navigating Your Dashboard", "Dashboard Analytics", "dashboard,kpis,quick-actions,personas",
     """# Navigating Your Dashboard

Your dashboard is **role-aware** — what you see reflects your role and persona.

## Layout
- **KPI decks** — headline numbers (pipeline, won, at-risk) in AI-native styling, backed by real data.
- **Quick actions** — one-click routes to the things your role does most.
- **AI insight strip** — surfaced recommendations and risk flags.
- **Fiscal-period chip** — switch the reporting period; the dashboard recomputes.

## Personas
Leadership can switch the persona view (CEO / Manager / AE / RevOps) to see the dashboard as that role would. Non-admins are locked to their own role's view — by design.

## Honest data
Every figure is sourced from the backend. If a section has no data yet, it says so rather than inventing numbers."""),

    ("Reports & Forecasting", "Dashboard Analytics", "reports,forecasting,book-of-business,analytics",
     """# Reports & Forecasting

## Reports
The **Reports** area (leadership/ops/admin) covers win/loss, aging, goal roll-up, leaderboard, multi-currency roll-up, and a Power-BI parity matrix — all live from the backend.

## Forecasting
**Forecasting** shows the leadership picture: quarterly **Target**, **Book-of-Business** committed, weighted **Forecast**, and the **Gap** — plus a per-salesperson roll-up.

## Book of Business
The **BoB cockpit** tracks the Target / BoB / Forecast / Gap triad per fiscal year, and supports manual BoB CSV upload for reconciliation.

## Tips
- Use the fiscal-year/quarter controls to scope the view.
- Watch the **Gap** early — the AI forecast warning fires when confidence drops.
- These views are role-gated; if you can't see them, your role doesn't include reporting access."""),

    ("User Registration & Approval", "User & Role Management", "users,registration,approval,security,onboarding",
     """# User Registration & Approval

## Registration
New users register and land in a **pending** state. They **cannot sign in** until an administrator approves the account — this is the tenant security gate.

## Approval
Admins review pending registrations in the **Approvals / Users** area and:
1. Confirm the person is legitimate.
2. Assign the appropriate **role** (least privilege).
3. Approve to activate sign-in.

## After approval
The user can sign in and sees a dashboard scoped to their role. Point new joiners at **Welcome to StaffMind** and the **StaffMind Lifecycle** guide.

## Offboarding
Admins can revoke access or change a role at any time; navigation and permissions update immediately."""),

    ("Roles & Role-Based Access", "User & Role Management", "roles,permissions,rbac,access,security",
     """# Roles & Role-Based Access

StaffMind uses **role-based access control** — your role decides what you can see and do.

## The roles
- **sales_rep** — works leads and deals they own.
- **pre_sales** — supports solutioning.
- **marketing_lead** — lead sources, MQL context, content authoring.
- **sales_manager** — team oversight, approvals, reporting.
- **sales_ops** — process, data quality, configuration.
- **exec** — leadership reporting and forecast.
- **org_admin / super_admin** — full administration, user approval, deletes.

## How gating works
- **Navigation** hides items your role can't use (no dead "access restricted" walls).
- **Approvals & reporting** are limited to leadership/ops/admin.
- **Authoring** (Email Hub, Knowledge Base) is limited to manager/ops/marketing/exec/admin.
- **Destructive actions** (deleting leads/opportunities) are admin-only.

## Tenant isolation
Every record is scoped to your organisation. You never see another tenant's data — enforced at the data layer, not just the UI."""),

    ("Activities & the Engagement Trail", "Sales StaffMind Workflows", "activities,timeline,calls,meetings,notes",
     """# Activities & the Engagement Trail

Activities are the **system of record** for every touch on a lead or deal.

## Types
Call, Email, Meeting, Chat, Note, Task — each stamped with when it occurred and who was involved.

## Where to log
- From the **Activities** page (cross-record view and action items).
- Inline in the **Deal Room** for an opportunity.

## Why it matters
- Drives **SLAs** (first-touch, follow-up cadence).
- Feeds **AI signals** (engagement, at-risk, sentiment).
- Powers **reporting** (leaderboard, aging, adoption telemetry).

## Action items
Capture next steps as action items against a deal or lead, assign an owner and due date, and complete them as you go. A clean activity trail is the difference between a defensible forecast and a guess."""),

    ("Notifications & Staying Informed", "Getting Started", "notifications,email-hub,alerts,reminders",
     """# Notifications & Staying Informed

StaffMind keeps you informed through in-app signals and a templated email library.

## In-app
- **AI insight strip** and **at-risk flags** on the dashboard and deals.
- **Approvals queue** for items awaiting your decision.
- **Notification centre** in the top bar.

## Email templates
The **Email Hub** provides ready-to-use templates for common moments — new lead assignment, stage updates, approval requests, AI alerts, and more. You copy or open them in your mail client; you control what's sent.

## Reminders
Follow-up reminders and SLA/risk alerts exist as templates so managers and reps can nudge consistently. Pair them with the at-risk filter on the pipeline to triage quickly.

> StaffMind never sends email automatically on your behalf — templates put a polished message one click away while keeping you in control."""),

    ("Troubleshooting & FAQs", "Troubleshooting & FAQs", "faq,troubleshooting,help,access,roles",
     """# Troubleshooting & FAQs

**A menu item disappeared / I get "access restricted".**
Your role doesn't include that area. Navigation hides what you can't use; reporting, approvals, and admin are role-gated. Ask an admin if you need access.

**I can't create an email template or KB article.**
Authoring is limited to manager, sales-ops, marketing, exec, and admin roles. Reps can read and use shared content but not author it.

**The Email Hub / Knowledge Base looks empty.**
There may be no content yet. Authors create the first item with the **New** button (visible even on an empty page). Reps will see content once an author publishes it.

**Why didn't the system email my customer automatically?**
By design — StaffMind gives you templates to copy or open in your mail client, but never sends on your behalf. You stay in control of outbound mail.

**The Deal Room is empty but I have deals.**
The Deal Room shows **open** opportunities. If all your deals are closed, or you're on a stale browser tab, refresh (Ctrl+Shift+R). Deals are created from the pipeline, not the Deal Room.

**An AI score/flag looks wrong.**
AI is decision support — scores and at-risk flags are recommendations. Open the record to see the signals and make the human call; qualification and closes always require a person.

**I'm in the wrong fiscal period.**
Use the fiscal-period chip on the dashboard (and the year/quarter controls in Forecasting) to switch."""),
]


# ─── SEEDING ─────────────────────────────────────────────────────────────────

def _post(path, token, payload):
    req = urllib.request.Request(
        f"{API_BASE}{path}",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {token}"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        return resp.status, resp.read()


def _get(path, token):
    req = urllib.request.Request(
        f"{API_BASE}{path}",
        headers={"Authorization": f"Bearer {token}"},
        method="GET",
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read())


def _login():
    req = urllib.request.Request(
        f"{API_BASE}/auth/local-login",
        data=json.dumps({"email": SEED_EMAIL, "password": SEED_PASSWORD}).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read())["access_token"]


def main():
    token = _login()
    print(f"Authenticated as {SEED_EMAIL}")

    # Email templates
    existing = {str(t.get("name", "")).lower() for t in _get("/email-templates", token)}
    created = skipped = 0
    for e in EMAILS:
        if e["name"].lower() in existing:
            skipped += 1
            continue
        try:
            _post("/email-templates", token, e)
            created += 1
        except urllib.error.HTTPError as ex:
            print(f"  ! template '{e['name']}' failed: {ex.code} {ex.read()[:200]}")
    print(f"Email templates: {created} created, {skipped} skipped (already existed)")

    # Knowledge base
    existing_kb = {str(a.get("title", "")).lower() for a in _get("/knowledge", token)}
    created_kb = skipped_kb = 0
    for (title, category, tags, body) in ARTICLES:
        if title.lower() in existing_kb:
            skipped_kb += 1
            continue
        try:
            _post("/knowledge", token, {
                "title": title, "category": category, "tags": tags,
                "body": body, "is_published": True,
            })
            created_kb += 1
        except urllib.error.HTTPError as ex:
            print(f"  ! article '{title}' failed: {ex.code} {ex.read()[:200]}")
    print(f"KB articles: {created_kb} created, {skipped_kb} skipped (already existed)")


if __name__ == "__main__":
    main()
