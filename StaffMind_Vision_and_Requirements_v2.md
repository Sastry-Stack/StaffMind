# StaffMind

## Vision, Business Requirements, Functional Requirements & Product Requirements Document
### Replacement of existing third-party SaaS with a Pinacca-customized, agent-augmented platform

**Version 2.0 (Implementation-Ready)**
**Date: 2026-06-05**
**Status: Approved for build — Engineering, UX, QA, AI, Architecture, and Product may begin Phase 0**

> **v2 changelog.** This revision converts the v1.0 draft into an implementation-ready specification. Every existing requirement is preserved with its original ID. Sections marked **(New)** were added in v2 to close gaps identified in architecture review: measurable KPIs, acceptance criteria per requirement, missing platform capabilities (User Admin, MFA, audit, notification preferences, email templates, global search, saved views, attachments, bulk import/export, monitoring, backup/DR), strengthened security and AI governance, expanded reporting, and an explicit traceability matrix. Scope boundaries (StaffMind ↔ Claim ↔ Delivery PMO) are preserved — no new ownership taken from those systems.

---

## 1. Executive Summary

Pinacca today operates its sales process on a third-party SaaS StaffMind (Microsoft Dynamics 365). The platform is generic, expensive, under-utilized, and does not reflect how Pinacca actually sells — particularly the tight coupling between sales and pre-sales, the multi-region operating model, the sister-company referral pipeline, and the hands-on involvement of leadership in every deal. The team incurs cost for a product whose 80% of features are unused and whose 20% that matter are awkward to access.

This document captures the consolidated vision and business requirements for a Pinacca-customized StaffMind that will replace the existing SaaS. The replacement is intentionally not a feature-for-feature clone of competitor divisions. It is a focused, opinionated platform that does the things Pinacca cares about extremely well, removes the friction the team currently fights every day, and adds an agentic intelligence layer that turns the system from a passive record-keeper into an active partner in the sales process.

The system is structured around four canonical opportunity stages — **Qualifying, Developing, Proposing, Closing** — with a clean Lead-to-Close lifecycle, real-time alignment to Book of Business (BoB) targets, loose-coupled integration with the existing Claim (CLM) platform for contract artifacts, and a Microsoft Teams-first interaction surface. The agentic layer auto-enriches accounts, drafts call-prep, lifts notes and action items from recorded conversations, qualifies leads with confidence scoring, and answers natural-language queries about the pipeline.

### 1.1 Architectural Boundaries (preserved) **(New)**

The StaffMind owns the **Lead-to-Close** lifecycle. It explicitly does NOT replace:

| System | Owns | StaffMind's relationship |
|---|---|---|
| **Claim (CLM)** | NDA, MSA, SOW, redlines, clause library, signature workflow | StaffMind surfaces a read-only view via opportunity ID; never duplicates |
| **Delivery PMO MIS** | Actual billed revenue, milestones, project execution, BoB ledger maintenance | StaffMind pushes closed-won projections and consumes actuals back for reconciliation |
| **Finance / ERP** | Invoicing, AR/AP, GL, payroll | StaffMind has no write path; no shadow accounting |
| **HR / Procurement / ITSM / Asset Mgmt** | Their respective domains | StaffMind consumes identity only (Entra ID) |

Every requirement in this document MUST respect these boundaries. Any feature request that crosses a boundary is rejected during design review unless the corresponding boundary is renegotiated with the owning system's leadership.

---

## 2. Vision

Replace the existing third-party SaaS StaffMind with a Pinacca-native, agent-augmented platform that turns the StaffMind from a system of record into a **system of action** — one that knows our targets, prepares our calls, captures our conversations, drives our follow-ups, and reports our progress automatically — while integrating cleanly with our existing Claim (CLM) platform and our Microsoft Teams-first way of working.

### 2.1 Vision Pillars

| Pillar | Statement |
|---|---|
| **From GTM Vision to Quarterly Tracking** | The StaffMind begins where the GTM strategy meeting ends. The annual revenue ambition (e.g., "shoot for $10M") is apportioned across Lines of Business inside the system, then automatically broken down per salesperson and per service offering/platform (Integration, Architecture, Cloud, AI, etc.). From day one of Q1, the StaffMind can answer "where am I against my target?" without anyone touching a spreadsheet. |
| **Targets-First** | Every lead, opportunity, and pipeline number is tracked back to an explicit Book of Business (BoB) target by Line of Business and by salesperson, so we always know how we are tracking against the year. Shortfall against target is surfaced proactively, not discovered after the fact. |
| **Sales + Pre-Sales Aligned** | Sales and Pre-Sales are tied at the hip on every deal. They share the number, share the artefacts, share the prep, and share the credit. Each LoB practice carries a common number that flows to both the salesperson and their pre-sales counterpart. |
| **Friction-Free Capture** | Adding a lead, an opportunity, a contact, or a note must be doable from where the work happens — Microsoft Teams, email, or a quick voice prompt — without forcing anyone to "open the app". |
| **Knowledge that Stays** | Pinacca today loses institutional memory whenever a salesperson walks out the door — the "hit-by-truck" problem. The StaffMind is the place where customer relationships, conversation history, decision rationale, win/loss lessons, and competitive context are durably captured. |
| **Agent-Augmented** | An intelligent agent layer enriches data, qualifies leads, drafts prep, summarizes meetings, surfaces stale items, scores deal sentiment, and answers natural-language questions on the pipeline. |
| **Loose-Coupled with Claim** | Claim (CLM) remains the source of truth for NDA, MSA, SOW, redlines, and signature. StaffMind surfaces a read-only view of contract status linked to opportunities — never duplicates it. |
| **Reporting that Runs the Business** | A dashboard that sales leadership can run their meetings off — pipeline by GTM bucket, optimistic/pessimistic projections, win/loss, salesperson scorecards, account heat maps, regional roll-ups, monthly/quarterly run-rate snapshots. |
| **One System, Not Five** | Replace the patchwork of Dynamics 365, Excel BoB ledgers, ad-hoc Teams threads, scattered ZoomInfo lookups, and manual reconciliations with a single Pinacca-native system. |
| **Customized for Pinacca** | We deliberately leave out features competitor divisions offer that we will not use, and deliberately add features that fit how Pinacca actually sells — sister-company referrals, small-team intimacy, leadership-in-every-deal culture, multi-region operating model. |

### 2.2 Guiding Design Principles

1. **Defaults over configuration.** Pre-fill everything that can be inferred (account, contact, LinkedIn, ZoomInfo, prior context) so users only enter what is genuinely net-new.
2. **Human-in-the-loop where it matters.** Agents act with confidence scores; humans confirm at qualification, before broadcast, before contract execution, and at close.
3. **One system per concern.** StaffMind owns the deal lifecycle. Claim owns the contract lifecycle. Delivery PMO owns billed revenue. They reconcile via a shared opportunity ID, not by overlapping scope.
4. **Aging is everywhere.** If a lead, opportunity, or stage has been sitting too long, the system says so — visibly, and on the team channel.
5. **Teams is the front door.** The natural-language interface and notifications live in Microsoft Teams. The web/desktop StaffMind is where deeper editing and reporting happen.
6. **Fewer fields, but enforced.** Mandatory fields are mandatory. Optional fields are pre-populated by agent.
7. **Transparency over opacity. (New)** When an agent recommendation, derived number, or partial data is shown, the UI must indicate it (confidence chip, "as-of" timestamp, source link). No fabricated values.
8. **Reversible by default. (New)** Any state-changing user action (delete, stage move, bulk assign) is reversible for at least 60 seconds via a one-click Undo affordance.
9. **Audit-first. (New)** Every state transition, ownership change, and agent decision writes an audit row. Audit is non-deletable.
10. **Region-respect by construction. (New)** Region scope is enforced at the data layer, not in the UI. A bug in the UI must not be able to leak cross-region data.

---

## 3. Business Goals and Success Criteria

### 3.1 Business Goals

1. **G-1.** Eliminate the recurring SaaS subscription cost by retiring the existing third-party StaffMind (Microsoft Dynamics 365), 80% of whose features Pinacca does not use.
2. **G-2.** Operationalize the GTM annual planning cycle inside the StaffMind — the targets agreed in the October/December GTM strategy meetings flow directly into the StaffMind as Book of Business (BoB) for the year, by Line of Business, by salesperson, and by sales+pre-sales practice pair.
3. **G-3.** Provide leadership with always-on, real-time visibility of pipeline vs. target — at company, region, LoB, and individual level — and surface the shortfall proactively rather than reactively.
4. **G-4.** Increase salesperson and pre-sales productivity by removing data-entry friction (Teams-first capture, agent enrichment) and replacing manual prep with auto-generated prep.
5. **G-5.** Make estimated revenue from closed-won opportunities visible at any point in time as a monthly and quarterly run-rate snapshot — explicitly distinct from billed/build revenue, which remains a Delivery PMO concern.
6. **G-6.** Capture institutional knowledge that today walks out the door with individual salespeople (the "hit-by-truck" problem) — contacts, conversation history, decision rationale, action items, lessons learned, competitive context.
7. **G-7.** Build a durable lessons-learned base from every closed-lost and every closed-won so QBR conversations are evidence-led, not anecdote-led.
8. **G-8.** Replace the patchwork of fragmented tooling — Dynamics, Excel BoB ledgers, ad-hoc Teams threads, separate ZoomInfo lookups, and manual delivery reconciliations — with a single Pinacca-native system.
9. **G-9.** Standardize the way Pinacca sells across regions (USA, Australia, India, Middle East) without losing regional autonomy or violating partner/sister-company access boundaries.
10. **G-10.** Cleanly delineate the boundary between StaffMind, Claim (CLM), and Delivery PMO — no overlapping ownership, but seamless reconciliation via shared opportunity ID.

### 3.2 Success Criteria — Measurable KPIs **(rewritten for v2)**

Each KPI carries a baseline (where known), a Phase 1 target (6 months post-launch), and a Phase 4 target (18 months post-launch). Baselines are filled at end of parallel-run period.

| KPI ID | KPI | Baseline | Phase 1 target | Phase 4 target | Goal link |
|---|---|---|---|---|---|
| **KPI-01** | Active SaaS license cost (USD/yr) | Dynamics 365 cost | ≤30% of baseline | $0 (Dynamics retired) | G-1 |
| **KPI-02** | Q1 BoB loaded into StaffMind by Jan 5 of fiscal year | Manual (Excel) | 100% of LoBs loaded by Jan 5 | Same | G-2 |
| **KPI-03** | Time from GTM meeting close → BoB live in StaffMind | Weeks | ≤5 business days | ≤2 business days | G-2 |
| **KPI-04** | Sales leadership weekly meeting run from StaffMind dashboard | 0% | ≥80% of weeks | 100% | G-3 |
| **KPI-05** | Time to capture a Teams-originated lead (median) | Not measured | ≤30 seconds | ≤20 seconds | G-4 |
| **KPI-06** | Daily Active Users / total seated users | Not measured | ≥70% | ≥85% | G-4, G-8 |
| **KPI-07** | Median data-entry minutes per opportunity per week | Not measured | ≤8 min | ≤5 min | G-4 |
| **KPI-08** | Closed-lost reason populated | <40% | ≥95% | ≥98% | G-7 |
| **KPI-09** | Pipeline forecast accuracy (forecast vs. actual closed-won, 1-quarter horizon) | Not measured | ±25% | ±15% | G-3, G-5 |
| **KPI-10** | Run-rate variance vs. Delivery PMO actuals | Not measured | ±10% | ±5% | G-5, G-10 |
| **KPI-11** | Lead → Opportunity conversion rate (informational, not target) | Not measured | Measured & published | Measured & published | G-4 |
| **KPI-12** | Opportunity → Closed-Won win rate | Not measured | Measured & published | Measured & published | G-7 |
| **KPI-13** | Account duplicate rate (after dedup at write) | Not measured | <2% | <1% | G-8 |
| **KPI-14** | AI agent acceptance rate (HITL approve / total agent suggestions) | n/a | ≥60% | ≥80% | G-4 |
| **KPI-15** | Stale-lead alert response within SLA | n/a | ≥80% | ≥95% | G-3 |
| **KPI-16** | Median page load — opportunity detail | n/a | ≤2.0s (p95) | ≤1.5s (p95) | NFR-02 |
| **KPI-17** | Mudila NLP query response (p95) | n/a | ≤6.0s | ≤4.0s | NFR-02 |
| **KPI-18** | User-reported NPS (quarterly) | Dynamics NPS | ≥+20 above baseline | ≥+30 above baseline | G-1, G-4 |
| **KPI-19** | Time to onboard a new salesperson to productive use | Days | ≤2 business days | ≤1 business day | G-4, G-6 |
| **KPI-20** | Cross-region/restricted-partner data-leak incidents | n/a | 0 | 0 | G-9, security |

Every dashboard in §8.12 must surface the KPIs relevant to its audience. Telemetry events (see §22 — Observability, New) populate KPIs automatically.

---

## 4. Scope

### 4.1 In Scope

- **Sc-01.** Account, Contact, Lead, Opportunity entities and the workflow that connects them.
- **Sc-02.** Lead lifecycle including marketing-qualification (MQL) and sales-qualification (SQL).
- **Sc-03.** Opportunity lifecycle through the four stages: Qualifying → Developing → Proposing → Closing.
- **Sc-04.** Goals / Aspirations as account-level tags that group multiple opportunities under a single business outcome.
- **Sc-05.** Activity capture, including meeting recording ingestion, note extraction, and action-item dispatch.
- **Sc-06.** Notifications and alerts (Teams-first, email fallback).
- **Sc-07.** Reporting and dashboards (pipeline, BoB, salesperson scorecards, win/loss, quarterly forecast by salesperson and cumulative, account health, aging).
- **Sc-08.** Natural-language query and update interface ("Mudila Agent") via Microsoft Teams.
- **Sc-09.** Region-aware access control (Country / Region / Global).
- **Sc-10.** Multi-currency support for opportunities and roll-ups.
- **Sc-11.** Read-only view of Claim (CLM) artifacts (NDA / MSA / SOW status, redline state) tied to opportunity.
- **Sc-12.** Loose-coupled reconciliation surface for Delivery PMO actuals.
- **Sc-13.** Data migration from the existing Dynamics 365 CRM.
- **Sc-14. (New)** Org administration: users, roles, regions, organization settings, AI configuration.
- **Sc-15. (New)** Authentication (SSO via Entra ID), MFA, session management, password fallback for break-glass.
- **Sc-16. (New)** Audit log (read-only by all admins, retained per §16).
- **Sc-17. (New)** Bulk import / export (CSV) of Accounts, Contacts, Leads, Opportunities with dedup queue.
- **Sc-18. (New)** Global search across Account / Contact / Lead / Opportunity / Activity.
- **Sc-19. (New)** Saved filters / personal views per page (Contacts, Leads, Opportunities, Accounts).
- **Sc-20. (New)** Attachments on Accounts, Contacts, Opportunities (size + retention policy in NFR).
- **Sc-21. (New)** Notification preferences per user; email-template library for system notifications.
- **Sc-22. (New)** Backup & DR; data retention policy; monitoring & operational health dashboard.

### 4.2 Out of Scope (deliberately, in this release)

- **Os-01.** Tight coupling with Claim — Claim remains the source of truth for contracts; StaffMind does not duplicate clause libraries, signature workflows, or red-line authoring.
- **Os-02.** Detailed milestone-level payment scheduling and invoicing — these stay with Delivery PMO and Finance.
- **Os-03.** Build-revenue actuals (the BMO/PMO MIS function) — only estimated/projected revenue is computed inside StaffMind.
- **Os-04.** A formal Buying Committee modeling feature — deferred; multiple contacts per account suffices for now.
- **Os-05.** A template-driven, automated estimation engine — long-term aspiration; current release supports manual estimates and references to existing collateral.
- **Os-06.** A dedicated Rate Card / pricing engine — outcome-based and engagement-type pricing remains manual until a future release.
- **Os-07.** A negotiation-detail editor — negotiation activity is captured at sub-status level inside Closing; details remain in Claim.
- **Os-08. (New)** ERP, Finance, Billing, Payroll, HR, Procurement, Customer Support, ITSM, Asset Management capabilities. StaffMind consumes Entra ID identity only.
- **Os-09. (New)** Marketing campaign authoring (StaffMind consumes campaign metadata for source attribution but does not author or send campaigns).
- **Os-10. (New)** Customer-facing portal (StaffMind is internal-only).

Any item in 4.2 that re-enters scope MUST be promoted to 4.1 via a formal change request signed by Sales Leadership + Executive Sponsor.

---

## 5. Personas, Roles and Responsibilities

### 5.1 Personas

| Persona | Example | Primary Use of StaffMind |
|---|---|---|
| **Sales Leader** | Kannan Virdhagiri | Owns regional pipeline; runs sales reviews; closes large deals personally; needs always-on visibility. BoB owned by Delivery — Sales Leader uses it to know run-rates and forecast. |
| **Salesperson / Account Executive** | Hema, regional reps | Captures and progresses leads and opportunities; runs customer conversations; closes deals. |
| **Pre-Sales Engineer** | Mohanraj, Nithin, Raghu | Joins from Developing stage; produces proposals, demos, POCs; co-owns the deal number with sales. |
| **Marketing Lead** | Shishir Vahia | Captures inbound and outbound leads; assigns marketing source; marks marketing-qualified. |
| **Sales Operations / Data Steward** | Bala (offshore) | Adds and de-duplicates accounts and contacts; maintains data hygiene; resolves merge queue. |
| **Executive Sponsor / Leadership** | Satya P Govindu | Consumes dashboards; runs sales meetings; reviews QBR; approves discounts and exceptions. |
| **Delivery PMO** | Aditya / PMO team | Read-only consumer of closed-won data for reconciliation against billed revenue (loose coupling). Runs BoB. |
| **Channel Partner / Sister-Co Liaison** | Sagar / partner reps | Submits referrals that propagate as leads; tracked separately for partner attribution. |
| **Restricted Partner User** | App-Stack / Mano-class users | Sees only the subset of opportunities relevant to their entity; cannot see global pipeline. |
| **Org Admin (New)** | Designated IT/Sales-Ops admin | Manages users, roles, regions, integrations, AI configuration, lead-source/status catalogs. |
| **Super Admin (New)** | Pinacca internal platform owner | Cross-org operations (in multi-tenant future), feature flags, break-glass actions. |

### 5.2 RACI for the Deal Lifecycle

Legend: R — Responsible, A — Accountable, C — Consulted, I — Informed.

| Activity | Salesperson | Pre-Sales | Marketing | Sales Leader | Delivery PMO |
|---|---|---|---|---|---|
| Lead Capture | A/R | C | R | I | — |
| MQL | C | — | A/R | I | — |
| SQL | A/R | C | I | I | — |
| Qualifying → Developing | A/R | C | I | I | — |
| Developing → Proposing | A | R | I | I | — |
| Proposing → Closing | A/R | R | I | C | C |
| Closed-Won | A/R | C | I | A | I |
| Closed-Lost reason capture | A/R | C | I | I | — |
| Revenue reconciliation | C | — | — | A | R |

---

## 6. Conceptual Data Model

### 6.1 Core Entities

| Entity | Purpose & Key Attributes |
|---|---|
| **Account** | Customer / prospect logo. Attributes: legal name (with normalized aliases for de-dup — "Pinacca" vs "Pinacca Space IT" vs "PINACCA INC"), revenue band, location/country, industry, region tag, parent / sister-company linkage, account status, owning salesperson(s), creation source. |
| **Contact** | Person within an Account. Attributes: name, title, email (mandatory), phone (recommended), LinkedIn URL (preferred), influence/decision role (optional), connected internal champion, contact owner, lifecycle stage, lead status, preferred communication channel, last interaction date. Multiple contacts per account supported. Auto-enriched from LinkedIn / ZoomInfo / Copilot on creation. |
| **Lead** | A potential opportunity not yet qualified into pursuit. Attributes: subject, source channel + sub-channel, MQL status + score, SQL status, owner, account, contact, first-contact date, stale flag, soft-delete flag, region, closure reason. |
| **Opportunity** | A qualified pursuit. Attributes: name, account, primary contact(s), TCV (with currency), expected close date, line-of-business, engagement type (T&M / Fixed-Bid / Managed Services), RFP/RFI/Direct flag, POC-required flag, partner needs (solution + technology partners), stage, sub-status, heat, probability %, owner, pre-sales co-owner, region, lost-reason (drop-down) and lost-notes (free text), competitor, goal/aspiration tag, originating lead, hand-off package status. |
| **Goal / Aspiration** | A named business outcome that aggregates one or more opportunities under an account. Carries a target TCV, timeline, and acts as a tag. |
| **Activity / Note** | Record of a customer interaction. Attributes: type (call/meeting/email/chat/note/task), participants, transcript reference, AI-extracted summary, action items, linked opportunity or lead, sentiment score. |
| **Action Item** | Discrete task derived from an Activity or assigned by a user. Attributes: owner, due date, status, source activity, linked opportunity, completion timestamp. |
| **Quota / Target** | Per-salesperson and per-LoB targets for a fiscal period. Drives BoB calculations and shortfall views. |
| **SOW Reference** | Read-only link to a Claim SOW (or a directly-uploaded signed SOW PDF) attached to a closed-won opportunity. Carries derived payment terms used for revenue projection. |
| **Region** | USA, Australia, India/Asia, Middle East. Drives access control and currency defaults. |
| **User (New)** | Pinacca employee or partner user. Attributes: name, email, role, region, manager, restricted-partner flag, is_active, last_login, MFA enrolled. |
| **AuditLog (New)** | Append-only record of every state-changing action. Attributes: actor_user_id, action, entity_type, entity_id, prior, new, request_id, timestamp, IP, user_agent. |
| **Attachment (New)** | File reference on Account / Contact / Opportunity. Attributes: filename, mime, size, uploader, scan_status, retention_until. |
| **AgentDecision (New)** | Record of every AI agent recommendation. Attributes: agent_id, input_hash, output, confidence, hitl_required, hitl_decision, hitl_decided_by, hitl_decided_at, model, prompt_version. |
| **EmailTemplate (New)** | Reusable system template (welcome, stale-lead nudge, weekly digest). Attributes: code, subject, body (Liquid), locale, version, active. |
| **OrgEmailIntegration (New)** | Per-org email-provider configuration that powers outbound mail (provider, from-address, SMTP/OAuth metadata, connected_by, connected_at). See [src/routers/email_integration.py](src/routers/email_integration.py). |
| **SavedView (New)** | Per-user named bundle of filters + sort + column visibility for a list page. |
| **NotificationPreference (New)** | Per-user toggles per notification type (channel: teams/email/none; quiet hours). |

### 6.2 Lead Source Taxonomy

Source must be captured at lead creation. The taxonomy is two-level (channel → sub-channel). The catalog is admin-managed at runtime — see FR-CFG-02 **(New)**.

| Channel | Sub-Channels |
|---|---|
| Inbound Marketing | Search Engine (Google / Bing / LLM-driven), Social Media (LinkedIn / X / others), Website Form, Webinar, Event |
| Outbound Marketing | Email Campaign, Cadence/Sequence, Cold Outreach |
| Sister Company Referral | Specific sister-company name |
| Salesperson Contact | Personal network of named salesperson |
| Partner Referral | Channel partner name (e.g., ByteEdge, Cognitive) |
| Internal Referral | Named internal source (e.g., Sagar) |
| Account Farming | Existing account expansion |
| RFP/RFI Inbound | Procurement portal, direct submission |

### 6.3 Heat and Probability

| Dimension | Definition |
|---|---|
| **Heat** | Urgency / momentum on the deal: Sizzling, Hot, Warm, Cold, Comatose. Driven by activity recency and customer responsiveness. |
| **Win Probability** | Numeric % chance of winning, considering competition, fit, budget, decision-maker engagement. Editable by salesperson; AI may suggest a value. |

Decision: Keep both dimensions independent (workshop consensus, OQ-01 in v1).

### 6.4 Contact Lifecycle & Lead-Status Mapping **(New)**

Contact lifecycle and lead status are persistable, settable contact properties (independent of the read-only `latest_lead_status` derived from related leads). The cascading map below defines which lead-status values are valid for each lifecycle stage. Enforced server-side; UI dropdowns reflect this.

| Lifecycle stage | Maps to (existing taxonomy) | Allowed Lead Status values |
|---|---|---|
| Prospect | `AccountStatus.PROSPECT` | new, outreach_pending, cold_outreach |
| Lead | `LeadStatus` workflow | new, attempting_contact, engaged, qualified, disqualified |
| Opportunity | `OpportunityStage` | qualifying, developing, proposing, closing |
| Customer | `AccountStatus.ACTIVE_CUSTOMER` | onboarding, active, at_risk, renewal_due |
| Inactive | `AccountStatus.INACTIVE` | nurture, re_engagement |
| Lost | `AccountStatus.LOST` / `DO_NOT_PURSUE` | lost_no_decision, lost_competitor, lost_bad_fit, do_not_pursue |

---

## 7. End-to-End Sales Lifecycle

### 7.1 Stage Naming

Stage names are present-continuous to make the "in-flight" nature explicit.

| Stage | Old name | Meaning |
|---|---|---|
| **Qualifying** | Qualify | Lead has just become an opportunity; we are establishing budget, intent, decision-makers, fit, RFP/Direct/POC nature, partner needs. |
| **Developing** | Develop | Multi-touch development of the deal — discovery, demos, vision alignment — pre-sales is engaged; we are not yet writing the proposal. |
| **Proposing** | Propose | Proposal is being drafted, reviewed, sent, iterated. NDA may be active. SOW drafting may begin in parallel. |
| **Closing** | Close | Customer has accepted the proposal in principle; negotiation, redlining, MSA, SOW are in flight via Claim. Final outcome: Closed-Won or Closed-Lost. Sub-status: Negotiation/BAFO. |

### 7.2 Lifecycle Diagram (textual)

```
Lead → (MQL / discard) → SQL → Opportunity
       → Qualifying → Developing → Proposing → Closing
       → Closed-Won  /  Closed-Lost
```

**Variations:**
- **Direct Opportunity:** Created without a lead (RFP arrives ready-to-respond, sister-company referral with confirmed scope, walk-in opportunity).
- **Auto-Closed Won:** Sister-company deployments — opportunity is logged and immediately closed-won to capture revenue attribution.
- **Lead Closed Without Conversion:** Soft-deleted but retained for analytics.
- **Closed-Lost from Proposing:** Customer declines before proposal acceptance.
- **Down-Sized Closed-Won:** Customer reduces an active engagement post-close. System retrofits projection without creating a negative opportunity.
- **Re-opened Closed-Lost (New):** Within 90 days, sales leader (sales_manager+) can re-open a closed-lost opportunity by setting stage back to Closing. Audit captures the re-open event.

### 7.3 State Transition Matrix **(New)**

Allowed transitions are enforced server-side. Anything not listed is rejected with HTTP 409.

| From | Allowed To | Required Conditions | Required Role |
|---|---|---|---|
| Qualifying | Developing | At least 1 contact with role = decision-maker OR influencer; TCV set | Owner or sales_manager+ |
| Qualifying | Closed-Lost | Closed-lost reason captured | Owner or sales_manager+ |
| Developing | Proposing | At least 1 customer-facing activity in last 21 days | Owner or sales_manager+ |
| Developing | Qualifying | Allowed (regression) — captures rationale in audit | Owner or sales_manager+ |
| Developing | Closed-Lost | Closed-lost reason captured | Owner or sales_manager+ |
| Proposing | Closing | Proposal version state = "sent to customer" OR later | Owner or sales_manager+ |
| Proposing | Closed-Lost | Closed-lost reason captured | Owner or sales_manager+ |
| Closing | Closed-Won | Signed SOW attached OR Claim SOW status = "countersigned" | Owner + Sales Leader approval (HITL gate) |
| Closing | Closed-Lost | Closed-lost reason captured | Owner or sales_manager+ |
| Closed-Lost | Closing | Within 90 days of close; rationale captured | sales_manager+ |
| Closed-Won | (none — terminal) | — | — |

---

## 8. Functional Requirements

Each requirement has a reference ID, a description, business rules, validation rules, acceptance criteria, error handling, and audit/notification expectations. Priority: **M** = Must, **S** = Should, **C** = Could, **W** = Won't (this release).

### 8.1 GTM Target Setting and Book of Business (BoB)

| ID | Area | Requirement | Pri |
|---|---|---|---|
| **FR-T-01** | Annual Plan Capture | A sales leader can capture the annual revenue ambition for the company and apportion it across Lines of Business. Apportionment editable through the year. | M |
| **FR-T-02** | Per-Salesperson Quota | For each salesperson, the leader assigns a quota by LoB and by fiscal period (year, quarter optional). Quotas can be re-balanced. | M |
| **FR-T-03** | Sales+Pre-Sales Pairing | A pre-sales person can be paired to a salesperson at the LoB level so the LoB practice number is shared. | M |
| **FR-T-04** | BoB Live View | At any point in time, the system computes and displays target, signed (closed-won), pipeline-weighted, projected, and gap — at company, region, LoB, salesperson, and pre-sales pair levels. | M |
| **FR-T-05** | Run-Rate Snapshot | Monthly and quarterly run-rate projections derived from closed-won opportunities and their SOW-derived payment terms. | M |
| **FR-T-06** | Shortfall Surfacing | Proactively surface shortfall against target by salesperson and by LoB — surfaced in the dashboard and in periodic Teams nudges. | M |
| **FR-T-07** | Down-Size Adjustment | When a closed-won engagement is downsized post-close, the run-rate and gap are automatically retrofitted. | M |
| **FR-T-08** | Plan Versioning | Annual plan revisions are versioned. Reports can be run against any snapshot. | S |
| **FR-T-09** | GTM Strategy Carry-Over | Targets from the prior fiscal can be cloned and edited as the starting point for the new fiscal. | S |
| **FR-T-10 (New)** | Approval Workflow for Target Edits | Any reduction of a salesperson's quota or a regional LoB target after Jan 5 of fiscal year requires Executive Sponsor approval. Pending approvals visible on Approvals page. | M |
| **FR-T-11 (New)** | Audit Trail for Quota Changes | Every quota change (create, edit, delete, rebalance) writes an audit row with actor, prior, new, rationale. | M |

**Business rules (FR-T-01..11):**
- BR-T-01. Sum of per-salesperson LoB quotas SHOULD reconcile to the company-LoB target ±5%. System surfaces variance as a banner.
- BR-T-02. Fiscal year start is configurable per org (default month = January).
- BR-T-03. Quota currency is the org's base reporting currency; cross-currency conversion uses the FX rate as-of fiscal year start.
- BR-T-04. Plan version becomes immutable after Q1 close; mid-year re-forecast creates a new version.

**Validation rules:**
- VR-T-01. Annual target must be a positive number ≤ $10B.
- VR-T-02. LoB target must be ≥0 and ≤ annual target.
- VR-T-03. Per-salesperson quota must be ≥0 and ≤ regional LoB target.
- VR-T-04. Cannot delete a quota row that has at least one closed-won opportunity recorded against it; must be marked inactive instead.

**Acceptance criteria:**
- AC-T-01. Given a sales leader navigates to BoB Setup, when they enter $10M annual target and apportion to 4 LoBs (Integration $3M, AI $2.5M, Modernization $2M, Managed Services $2.5M), then the system saves all 4 rows atomically and shows them in the BoB Live View.
- AC-T-02. Given a closed-won opportunity in Q2 with TCV $500K and 6-month payment terms starting Q2-M1, when the user opens BoB Live View, then $250K appears in Q2 booked and $250K in Q3 booked.
- AC-T-03. Given a sales leader reduces a rep's quota mid-year, when the change is submitted, then an approval task lands on Executive Sponsor's Approvals page and the change is NOT applied until approved.

### 8.2 Account & Contact Management

| ID | Area | Requirement | Pri |
|---|---|---|---|
| **FR-AC-01** | Account Create | User can create an Account with minimum fields: legal name, country/location, revenue band. Other fields auto-enriched. | M |
| **FR-AC-02** | Dedup | On account creation, system fuzzy-matches existing accounts and prompts the user to merge or pick the existing record. | M |
| **FR-AC-03** | Enrich | Auto-enrich account from LinkedIn / ZoomInfo / Copilot on save: industry, employee count, public revenue, HQ. User confirms before persisting. | S |
| **FR-AC-04** | Contact Create | User can create one or many contacts under an Account. Email is mandatory; phone and LinkedIn recommended. | M |
| **FR-AC-05** | Contact Enrich | Auto-fetch LinkedIn profile and surface first-degree connections from inside Pinacca. | S |
| **FR-AC-06** | Multiple Contacts | Support multiple contacts per account; one or more may be flagged as primary, decision-maker, or influencer. | M |
| **FR-AC-07** | Account Hierarchy | Support parent-child account linkage and sister-company linkage for roll-up reporting. | S |
| **FR-AC-08** | Buying-Committee Lite | Allow flagging multiple contacts as part of a "buying committee" view for account-mining purposes. | S |
| **FR-AC-09 (New)** | Contact Lifecycle & Lead Status | Each contact can have a lifecycle stage and (conditional) lead status per §6.4. Cascade enforced server-side. | M |
| **FR-AC-10 (New)** | Contact Owner | Each contact has an explicit owner_user_id. Reassignable by sales_manager+ only. Bulk reassign supported. | M |
| **FR-AC-11 (New)** | Preferred Channel & Last Interaction | Contact captures preferred communication channel (email/phone/SMS/WhatsApp/Teams/Slack/LinkedIn/other) and a settable Last Interaction Date (defaults to today on create). | M |
| **FR-AC-12 (New)** | Account Merge | Data steward can merge two account records. All child contacts/leads/opportunities/activities reparent atomically. Audit captures the merge. Cannot be undone past 24 hours. | M |
| **FR-AC-13 (New)** | Soft-Delete and Restore | Accounts and Contacts soft-delete on user delete. Org admin can restore within 30 days. | M |

**Business rules:**
- BR-AC-01. Account dedup uses pg_trgm similarity. Auto-merge threshold default 0.92 (configurable per org via OrgSettings); suggest threshold default 0.60.
- BR-AC-02. Contact email must be unique within an account (case-insensitive).
- BR-AC-03. Account region defaults from country; editable by sales_manager+ only.

**Validation rules:**
- VR-AC-01. Account legal name: required, 2–255 chars, unique within org after normalization.
- VR-AC-02. Contact email: RFC 5322 valid; ≤255 chars.
- VR-AC-03. Contact phone (optional): E.164 format recommended; warning (not error) if free-text.

**Acceptance criteria:**
- AC-AC-01. Given two accounts "Pinacca" and "Pinacca Space IT" with similarity 0.93, when a user attempts to create "PINACCA INC", then the system surfaces both as candidate matches with similarity scores and offers Merge / Use existing / Create anyway (admin-only override).
- AC-AC-02. Given a sales rep attempts to create a contact on an account in another region, when the create is submitted, then the request is rejected with PermissionDenied and the audit log records the attempt.

### 8.3 Lead Management

| ID | Area | Requirement | Pri |
|---|---|---|---|
| **FR-L-01** | Lead Capture (Web) | User can create a Lead in the web app with: account, primary contact, source (channel + sub-channel), subject/description, owner. | M |
| **FR-L-02** | Lead Capture (Teams) | User can create a Lead from a Teams chat / command using natural language. | M |
| **FR-L-03** | Lead Capture (Email) | Lead can be created from a designated mailbox. Inbound emails are parsed; account/contact matched or created; source defaults to Inbound Marketing. | S |
| **FR-L-04** | Required Fields on Save | A Lead cannot be saved without: account, contact, source, subject, owner. | M |
| **FR-L-05** | Auto Enrichment | On lead save, agent enriches account and contact and pre-populates remaining fields. User confirms. | S |
| **FR-L-06** | Source Granularity | For inbound channel, sub-channel must capture which search engine / social platform brought the lead. For outbound, the campaign must be selectable. Sub-channel catalog admin-managed (see FR-CFG-02). | M |
| **FR-L-07** | Owner Lock | Once a lead is owned by a salesperson, no other salesperson can claim or convert it without explicit reassignment by the lead's region leader. | M |
| **FR-L-08** | Notification on Create | Notify lead creator, marketing lead (if marketing-sourced), assigned salesperson, and (optionally) a region channel. | M |
| **FR-L-09** | Stale Lead Alert | If a lead has not been actioned in N days (default 7), alert raised to owner; escalates to region leader at 2N days. SLA configurable per org. | M |
| **FR-L-10** | First-Contact Date | When the lead is first picked up by the salesperson, capture the first-contact date automatically. | M |
| **FR-L-11** | Lead Soft-Delete | Leads can be closed without conversion (reason captured) and are soft-deleted — retained for analytics, removed from active lists. | M |
| **FR-L-12** | Direct Opportunity | A user can skip the lead step and create an opportunity directly. | M |
| **FR-L-13 (New)** | Lead Reassignment Audit | Reassignment captures: prior_owner, new_owner, reason, actor, timestamp. | M |
| **FR-L-14 (New)** | Bulk Lead Import | Org admin can import a CSV of leads. The system runs dedup against existing leads/accounts/contacts; non-conforming rows go to a review queue. | M |

### 8.4 Lead Qualification (MQL / SQL) and Lead Nourishment

| ID | Area | Requirement | Pri |
|---|---|---|---|
| **FR-Q-01** | MQL Criteria | Configurable MQL criteria: account revenue threshold, offering fit, decision-maker presence/influence indicator, geography. Each contributes to an MQL score. | M |
| **FR-Q-02** | Agentic MQL | An agent computes an MQL confidence score and recommends MQL pass/hold. Marketing lead confirms with a single click. | M |
| **FR-Q-03** | SQL Gate | SQL is human-decided by the salesperson after the first qualifying conversation. System records rationale. | M |
| **FR-Q-04** | Qualification Notes | On SQL approval, the system surfaces enriched intelligence as call prep — see AGT-04. | M |
| **FR-Q-05** | Qualification Audit Trail | All qualification events logged with timestamps and actor. | M |
| **FR-Q-06** | Lead Nourishment | Between MQL and SQL, the agent runs a nourishment pipeline — enrich, surface decision-maker indicators, surface similar past wins, present a percentage-confidence MQL score with rationale that a human can approve in one click. | M |
| **FR-Q-07** | Stakeholder Sentiment Score | Where a lead has had recorded interactions, agent computes a sentiment score (positive/neutral/negative). Informational, not a gate. | S |
| **FR-Q-08 (New)** | MQL Override | Marketing lead can override the agent's MQL recommendation. Override captured in AgentDecision.hitl_decision with rationale. | M |
| **FR-Q-09 (New)** | Confidence Threshold Configuration | MQL agent's auto-pass threshold and auto-hold threshold are admin-configurable. Default auto-pass ≥0.80; auto-hold ≤0.20; middle band requires human decision. | M |

### 8.5 Opportunity — Stage Qualifying

| ID | Area | Requirement | Pri |
|---|---|---|---|
| **FR-OQ-01** | Convert | A SQL'd lead converts into a Qualifying opportunity. Lead is soft-deleted. | M |
| **FR-OQ-02** | Mandatory Fields | TCV (currency), expected close date, primary contact, line-of-business, engagement type, RFP/RFI/Direct flag, POC-required flag. | M |
| **FR-OQ-03** | Partner Capture | Capture solution partner and technology partner (multiple values). | M |
| **FR-OQ-04** | Goal Tagging | Optionally associate the opportunity with a Goal/Aspiration tag at the account level. | M |
| **FR-OQ-05** | Heat & Probability | Heat and Probability % both captured. | M |
| **FR-OQ-06** | Region & Currency | Region defaults from account; currency defaults from region; both editable. | M |

### 8.6 Opportunity — Stage Developing

| ID | Area | Requirement | Pri |
|---|---|---|---|
| **FR-OD-01** | Pre-Sales Engagement | On entry to Developing, system auto-creates / activates a Microsoft Teams channel for the opportunity and adds salesperson, pre-sales lead, and stakeholders by role. | M |
| **FR-OD-02** | Conversation Capture | Each subsequent conversation can be recorded (with consent) and an AI summary + action items auto-attached to the opportunity. | M |
| **FR-OD-03** | Action-Item Dispatch | Action items auto-routed to the responsible owner with due dates and a confirmation step before broadcast. | M |
| **FR-OD-04** | Similar-Work Surface | On entry to Developing, agent surfaces similar past closed-won engagements, relevant case studies, reusable collateral. | S |
| **FR-OD-05** | Stage Aging | Time-in-stage tracked. If Developing exceeds a configurable SLA, alert raised. | M |

### 8.7 Opportunity — Stage Proposing

| ID | Area | Requirement | Pri |
|---|---|---|---|
| **FR-OP-01** | Proposal Status | Capture proposal version state (drafting / under internal review / sent to customer / under customer review / accepted in principle). | M |
| **FR-OP-02** | NDA Check | Surface NDA status from Claim (read-only). Provide a quick action to initiate NDA in Claim. | M |
| **FR-OP-03** | SOW Drafting (parallel) | Allow SOW drafting to begin during Proposing where the engagement model demands it. | M |
| **FR-OP-04** | POC Flag | POC-required flag and POC effort/scope can be captured. POC opportunities may have $0 TCV but consume effort. | S |
| **FR-OP-05** | Proposal Repository Link | Link to the proposal artifact (SharePoint / OneDrive / Claim) — StaffMind does not store the file itself. | S |

### 8.8 Opportunity — Stage Closing

| ID | Area | Requirement | Pri |
|---|---|---|---|
| **FR-OC-01** | Closing Sub-Status | Closing supports sub-statuses: Negotiation / BAFO. Default progression Negotiation → BAFO → Closed-Won / Closed-Lost. | M |
| **FR-OC-02** | NDA / MSA / SOW Surface | Surface from Claim (read-only): NDA, MSA, SOW status; whose desk; outstanding redlines; signature progress. | M |
| **FR-OC-03** | Closed-Won Validation | Mark Closed-Won is a HITL gate. Signed SOW must be attached. Derived payment terms surfaced for confirmation. | M |
| **FR-OC-04** | Closed-Won Revenue Projection | On confirmation, system computes projected booked revenue by month/quarter for the fiscal horizon. | M |
| **FR-OC-05** | Closed-Lost Reason | Mandatory drop-down (Price, Budget, Competition, Project Cancelled, Decision-Maker Change, Lack of Funding, Customer Doesn't Like Pinacca, Other) plus optional free-text notes. | M |
| **FR-OC-06** | Closed-Lost Competitor | If reason is Competition, capture competitor name. | M |
| **FR-OC-07** | Down-Size Adjustment | When a customer reduces an active engagement post-close, user records a "down-size" event. System retrofits the projection. Above 25% reduction (configurable) requires sales_manager+ approval. | M |
| **FR-OC-08** | Hand-Off to Delivery | On Closed-Won confirmation, a structured hand-off package is generated and pushed to the configured Delivery PMO channel. | S |
| **FR-OC-09 (New)** | Closed-Lost Re-open | Within 90 days, a sales_manager+ may re-open a closed-lost opportunity (returns to Closing). Audit captures rationale. | S |
| **FR-OC-10 (New)** | Won-Lost Reason Catalog | The closed-lost reason list is org-admin configurable. Default seeded list ships with FR-OC-05 values. Removed reasons remain valid on historical records. | M |

### 8.9 Goals / Aspirations and Tagging

| ID | Area | Requirement | Pri |
|---|---|---|---|
| **FR-G-01** | Goal Definition | A Goal is created at the account level with a name, target TCV, and timeline. | M |
| **FR-G-02** | Tag-Based Linkage | Opportunities link to a Goal by tag rather than parent-child hierarchy. | M |
| **FR-G-03** | Goal Roll-Up Reporting | Reports show, per Goal: target, signed, in-pipeline, won-to-date, gap-to-target. | M |
| **FR-G-04** | Multiple Goals per Account | An account can have multiple Goals. | M |

### 8.10 Activity, Note, and Action-Item Capture

| ID | Area | Requirement | Pri |
|---|---|---|---|
| **FR-AN-01** | Meeting Recording | Customer meetings can be recorded (with explicit consent) via a meeting bot. | M |
| **FR-AN-02** | Auto Note Extraction | AI extracts a structured summary, decisions, and action items. Full transcript retained at salesperson's discretion. | M |
| **FR-AN-03** | HITL Confirmation | Before broadcasting notes, salesperson sees a one-click "Looks good — broadcast" or "Hold — I want to amend" gate. | M |
| **FR-AN-04** | Channel Routing | Notes auto-published to the Win-Team or opportunity Teams channel after HITL approval. | M |
| **FR-AN-05** | Action-Item Reminders | Each action item has an owner and a due date; reminders 2 days, 1 day, and on the due date. | M |
| **FR-AN-06** | Manual Note | When customer declines recording, user can paste/type notes and trigger the same extraction pipeline. | M |
| **FR-AN-07 (New)** | Activity Timeline | Each Account / Contact / Lead / Opportunity has a chronological timeline of all activities, sortable and filterable. | M |
| **FR-AN-08 (New)** | Attachment to Activity | Activities support attachments (≤25 MB per file, ≤100 MB total per activity). Virus-scanned before persistence. | M |

### 8.11 Notifications & Alerts

| ID | Area | Requirement | Pri |
|---|---|---|---|
| **FR-N-01** | Channel Default | Default notification channel is Microsoft Teams; email is fallback. Per-user preferences supported. | M |
| **FR-N-02** | Per-Stage Channels | On opportunity entry to Developing, an opportunity-specific Teams channel is auto-created and stakeholders by role added. | M |
| **FR-N-03** | Stale-Stage Alert | Configurable per-stage SLAs trigger alerts to owner and (escalation) to leadership. | M |
| **FR-N-04** | Action-Item Alerts | Reminders for action items per FR-AN-05. | M |
| **FR-N-05** | Win-Team Broadcast | A "Win Team" Teams channel receives auto-broadcasts when an opportunity moves to Closing or Closed-Won. | S |
| **FR-N-06** | Public-Shame Mode | Configurable: list of leads/opportunities aged beyond SLA may be auto-published to a region channel as a weekly nudge. | C |
| **FR-N-07 (New)** | Notification Preferences | User can enable/disable each notification type per channel; quiet hours (timezone-aware) supported. Critical alerts (e.g., approvals) cannot be disabled. | M |
| **FR-N-08 (New)** | Email Template Library | System notifications use admin-editable templates (welcome, stale-lead, weekly digest, approval request, etc.) with variable substitution and per-locale variants. | M |
| **FR-N-09 (New)** | Notification Audit | Every notification dispatched logs target, channel, template, send-result. Retained 90 days. | M |

### 8.12 Reporting & Dashboards

| ID | Area | Requirement | Pri |
|---|---|---|---|
| **FR-R-01** | Sales Leader Dashboard | Single dashboard suitable for running the weekly sales meeting: pipeline value by GTM bucket, optimistic/pessimistic projections, top-N at-risk deals, stage aging hotspots, BoB attainment. | M |
| **FR-R-02** | BoB View | Annual BoB by Line of Business and by salesperson with quarterly drill-down: target, booked, projected, gap. | M |
| **FR-R-03** | Account Health | Per-anchor-account view: status of every active opportunity, time-in-stage, projected revenue, recent activity heat. | M |
| **FR-R-04** | Win/Loss Analysis | Win/loss rate by salesperson, by line-of-business, by source, by competitor, by region, with drill-down to closed-lost reason taxonomy. | M |
| **FR-R-05** | Salesperson Scorecard | Per-salesperson view: pipeline, conversion ratios, average sales-cycle length, BoB attainment. | M |
| **FR-R-06** | Aging & Sales-Cycle Length | Time in lead, time in each opportunity stage, total cycle length; comparable across periods. | M |
| **FR-R-07** | Date Filters | YTD, QTD, MTD, custom range. | M |
| **FR-R-08** | Carryover View | Carryover open opportunities from prior fiscal year are explicitly visualized. | M |
| **FR-R-09** | Goal Roll-Up | Per Goal/Aspiration: target vs. won vs. pipeline. | M |
| **FR-R-10** | Multi-Currency Roll-Up | Currency conversion to a base reporting currency with FX-rate refresh. | M |
| **FR-R-11** | Export | CSV / Excel export of any list view; PDF export of any dashboard. | M |
| **FR-R-12 (New)** | Forecast Accuracy Report | Per-quarter, per-salesperson: forecast at start of quarter vs. actual closed-won at end of quarter. Tracks KPI-09. | M |
| **FR-R-13 (New)** | AI Insights Dashboard | Aggregated agent activity: total recommendations, acceptance rate, false-positive examples, average confidence by agent. | S |
| **FR-R-14 (New)** | Executive Dashboard | One-page roll-up for the CEO/CXO: revenue YoY, top 3 risks, top 3 wins, pipeline coverage ratio, regional attainment heatmap. | M |
| **FR-R-15 (New)** | Regional Dashboard | Per-region pipeline, BoB attainment, top reps, stale opportunities, partner mix. | M |
| **FR-R-16 (New)** | Quota Dashboard | Per-rep quota vs. attainment, with traffic-light bands (red <70%, amber 70–90%, green ≥90%). | M |
| **FR-R-17 (New)** | Scheduled Email Digests | Sales Leader Dashboard can be scheduled to email each Monday 8:00 region-local time. | S |
| **FR-R-18 (New)** | Saved Views | Each list page (Contacts, Leads, Opportunities, Accounts) supports saving filter+sort+columns under a named view (per-user). | M |

### 8.13 Natural-Language Interaction ("Mudila Agent")

| ID | Area | Requirement | Pri |
|---|---|---|---|
| **FR-NLP-01** | Query Interface | In Microsoft Teams, user can ask: "What is the state of the SRG opportunity?", "How much TCV did Hema close this quarter?", etc. Agent answers with citations. | M |
| **FR-NLP-02** | Update Interface | In Teams, user can issue updates: "Mark Florence as closed-lost — budget", etc. | M |
| **FR-NLP-03** | Lead/Opportunity Creation | Create-lead and create-direct-opportunity commands supported in Teams as per FR-L-02. | M |
| **FR-NLP-04** | Citations | Agent responses cite the underlying data record and time of last update. | M |
| **FR-NLP-05** | Confidence Gate | For low-confidence interpretations, agent asks a single disambiguation question rather than guessing. | M |
| **FR-NLP-06 (New)** | Mutations Are HITL | Any natural-language command that creates / updates / deletes records pauses for one-click HITL confirmation in Teams. | M |
| **FR-NLP-07 (New)** | Read-Only Web Surface | The same NL Q&A is available on the web app (e.g., Contacts page assistant pane). | S |

### 8.14 Region, Currency, and Access Control

| ID | Area | Requirement | Pri |
|---|---|---|---|
| **FR-RC-01** | Region Levels | Three access levels: Country, Region, Global. | M |
| **FR-RC-02** | Region Set | Supported regions: USA, Australia, India/Asia, Middle East. Other countries map to a region. | M |
| **FR-RC-03** | Restricted Partner Access | Specific partner / sister-co users see only opportunities tied to their entity. Allow-list per user. | M |
| **FR-RC-04** | Currency Defaulting | Currency for an opportunity defaults from the account region; can be overridden per opportunity. | M |
| **FR-RC-05** | Leadership Override | Sales leader and executive sponsor have global visibility regardless of region. | M |
| **FR-RC-06 (New)** | Cross-Region Write Block | A region-scoped actor cannot create or update a record on an out-of-region account. Enforced at data layer. | M |
| **FR-RC-07 (New)** | Region Reassignment | Region of an account can be changed only by org_admin+. All cascaded records (contacts, opps) inherit the new region; cross-region write rules then apply. | M |

### 8.15 Sister-Company / Pass-Through Revenue

| ID | Area | Requirement | Pri |
|---|---|---|---|
| **FR-SC-01** | Auto-Won Opportunities | For sister-company deployments where Pinacca is providing resources, allow creating an opportunity that is immediately Closed-Won, attributing revenue to a designated owner. | M |
| **FR-SC-02** | Pass-Through Tag | A pass-through tag distinguishes these from primary-sales opportunities. | M |
| **FR-SC-03** | Attribution | Attribution of revenue is configurable so the right person (e.g., regional lead) gets credit. | M |

### 8.16 Data Migration

| ID | Area | Requirement | Pri |
|---|---|---|---|
| **FR-DM-01** | Migration Scope | Migrate accounts, contacts, open leads, open opportunities, last 24 months of closed opportunities, and active contracts (refs only) from Dynamics 365. | M |
| **FR-DM-02** | Dedup at Migration | Run dedup heuristics on accounts during migration; produce a merge-review queue for the data steward. | M |
| **FR-DM-03** | Stage Mapping | Map old stage names (Qualify/Develop/Propose/Close) to new present-continuous names. | M |
| **FR-DM-04** | Cutover Window | Plan a freeze-and-cutover with a shadow run period to validate parity. | M |
| **FR-DM-05 (New)** | Migration Audit | Each migrated record records source_id, migrated_at, migrated_by, dedup_decision (kept / merged / discarded). | M |
| **FR-DM-06 (New)** | Idempotent Re-run | Migration scripts are idempotent — a re-run does not duplicate rows already migrated. | M |
| **FR-DM-07 (New)** | Reconciliation Report | A migration reconciliation report shows source row counts, destination row counts, dedup-collapsed counts, and discrepancies. Signed off by Data Steward + Engineering Lead before cutover. | M |

### 8.17 User Administration **(New)**

| ID | Area | Requirement | Pri |
|---|---|---|---|
| **FR-U-01** | User Directory | org_admin can list, search, filter all users in the org. | M |
| **FR-U-02** | Create User | org_admin can create a user with email, name, role, region, manager. Welcome email sent via template (FR-N-08). | M |
| **FR-U-03** | Edit User | org_admin can edit role, region, manager, is_active. Self-edit limited to display name + notification preferences. | M |
| **FR-U-04** | Deactivate User | org_admin can deactivate a user. Owned records are bulk-reassignable in a single flow (assign to manager / pick new owner). | M |
| **FR-U-05** | Reactivate User | Deactivated users can be reactivated within 90 days; after 90 days, must be re-invited. | M |
| **FR-U-06** | Bulk Assign Owner | Selecting multiple records (contacts, leads, opps), org_admin / sales_manager+ can reassign ownership in one operation with optional Undo for 60 seconds. | M |
| **FR-U-07** | Role Catalog | The fixed role list lives in code (`UserRole` enum); org_admin cannot add new roles. Permission mappings see §12. | M |
| **FR-U-08** | Onboarding Checklist | New user landing page surfaces a checklist (verify profile, enable MFA, set notification preferences, complete 5-minute tour). | S |
| **FR-U-09** | Offboarding Workflow | Deactivation triggers: notification to manager, audit row, scheduled record-reassignment within 7 days, session revocation. | M |
| **FR-U-10** | Restricted Partner Allow-List | For restricted_partner users, org_admin maintains the per-user allow-list of accounts they may see. | M |

### 8.18 Configuration Management **(New)**

| ID | Area | Requirement | Pri |
|---|---|---|---|
| **FR-CFG-01** | Lead-Status Display Catalog | org_admin can rename, recolor, reorder, icon, and toggle KPI-card visibility for each lead status. The status code is locked to workflow. | M |
| **FR-CFG-02** | Lead-Source / Sub-Channel Catalog | org_admin can add/edit/disable lead sources and per-channel sub-channels. Existing data with disabled values remains valid; disabled values do not appear in new pickers. | M |
| **FR-CFG-03** | Closed-Lost Reason Catalog | org_admin can add/edit/disable closed-lost reasons. | M |
| **FR-CFG-04** | SLA Configuration | Per-stage SLA days, stale-lead SLA days, escalation thresholds — admin-editable. Effective on next evaluation cycle. | M |
| **FR-CFG-05** | FX Rates | Daily FX rate refresh schedule + manual override capability for org_admin. | M |
| **FR-CFG-06** | Org Settings | Single page surfaces: dedup thresholds, down-size approval threshold, fiscal year start, base reporting currency, default region, retention windows. | M |
| **FR-CFG-07** | Service Offerings Catalog | LoB / service offerings list managed by org_admin. Used by Opportunity LoB field. | M |
| **FR-CFG-08** | Regions Catalog | The fixed top-level regions ship seeded; org_admin can enable/disable but not add new regions. | M |

### 8.19 Search, Filters & Saved Views **(New)**

| ID | Area | Requirement | Pri |
|---|---|---|---|
| **FR-S-01** | Global Search | A top-bar global search returns hits across Accounts, Contacts, Leads, Opportunities, Activities. Results respect region scope. p95 ≤500ms. | M |
| **FR-S-02** | Keyboard Shortcut | Pressing "/" anywhere (outside text inputs) focuses the search field on the current page. | M |
| **FR-S-03** | Saved Views | List pages support saving filter+sort+columns as a named view per user. Up to 20 views per page per user. | M |
| **FR-S-04** | Shared Views | Org_admin can mark a view as "shared with org" or "shared with region". | S |
| **FR-S-05** | Recent Items | Each user's last 10 viewed records appear in a "Recent" panel. | S |

### 8.20 Bulk Operations **(New)**

| ID | Area | Requirement | Pri |
|---|---|---|---|
| **FR-B-01** | Bulk Select | List pages support multi-select via checkboxes + select-all-on-page. | M |
| **FR-B-02** | Bulk Assign Owner | Selected rows can be reassigned to a new owner in one operation. Returns prior assignments for one-click Undo (≤60s). | M |
| **FR-B-03** | Bulk Delete | Selected rows can be soft-deleted. org_admin+ only. Returns affected count; Undo restores. | M |
| **FR-B-04** | Bulk Export | Selected rows export to CSV with the same columns shown in the list view (respecting column visibility). | M |
| **FR-B-05** | Bulk Import | CSV import for Accounts / Contacts / Leads. Dedup-checked; conflicts route to a review queue. | M |
| **FR-B-06** | Bulk Limits | Bulk ops cap at 200 rows per request; UI surfaces "Selected 1,200 — first 200 will be processed; click again to process the next 200" UX. | M |

### 8.21 Audit Log **(New)**

| ID | Area | Requirement | Pri |
|---|---|---|---|
| **FR-A-01** | Audit Coverage | Every state-changing action writes an audit row: action, entity_type, entity_id, actor_user_id, prior, new, request_id, timestamp, IP, user_agent. | M |
| **FR-A-02** | Audit Read | org_admin / super_admin can search and filter the audit log by entity, actor, action, date range. | M |
| **FR-A-03** | Audit Retention | Retained for 7 years (regulatory floor). After retention, archived to cold storage; not deleted. | M |
| **FR-A-04** | Audit Tamper-Evidence | Audit rows are append-only at the database level (REVOKE UPDATE/DELETE on the table for the app role). | M |
| **FR-A-05** | Audit Export | Auditors / compliance can export a filtered audit slice to CSV. | M |
| **FR-A-06** | Per-Record Audit Trail | Each record's detail page shows its own audit trail (last 20 events) with "Show more" pagination. | S |

### 8.22 Attachments **(New)**

| ID | Area | Requirement | Pri |
|---|---|---|---|
| **FR-AT-01** | File Upload | Users can attach files to Accounts, Contacts, Opportunities, and Activities (≤25 MB per file). | M |
| **FR-AT-02** | Virus Scan | Uploaded files are scanned before becoming visible. Quarantine if positive; notify uploader. | M |
| **FR-AT-03** | Storage | Files stored in object storage (MinIO / S3) with org-scoped prefixes; metadata in DB. | M |
| **FR-AT-04** | Retention | Default retention 7 years for opportunity-attached files; configurable per attachment up to 10 years. | M |
| **FR-AT-05** | Access Control | File downloads honor record-level access. URL signed with short TTL (≤5 min). | M |
| **FR-AT-06** | Audit | Upload, download, and delete events audit-logged. | M |

### 8.23 Approvals **(New)**

| ID | Area | Requirement | Pri |
|---|---|---|---|
| **FR-AP-01** | Approval Inbox | Pending approvals (down-size > threshold, mid-year quota cut, closed-won validation) appear in an Approvals inbox for the relevant approver. | M |
| **FR-AP-02** | Approval Actions | Approve / Reject with required rationale. Both actions are audit-logged. | M |
| **FR-AP-03** | Delegation | Approver can delegate while OOO. Delegation is time-bounded. | S |
| **FR-AP-04** | Approval SLA | Pending > 5 business days escalates to the approver's manager. | M |

### 8.24 Email Integration (Org-Level) **(New)**

| ID | Area | Requirement | Pri |
|---|---|---|---|
| **FR-EI-01** | Provider Config | org_admin records the org's email-provider choice (Microsoft 365 / Google Workspace / SMTP relay / Other), from-address, SMTP host/port for the SMTP option, and free-form notes. | M |
| **FR-EI-02** | Connected State | The Contacts page banner reflects org-wide connected state; once configured, banner hides for everyone in the org. | M |
| **FR-EI-03** | Disconnect | org_admin can clear the configuration. Banner reappears org-wide. | M |
| **FR-EI-04** | Audit | Connect and disconnect events captured with actor + timestamp. | M |
| **FR-EI-05 (out of scope this release)** | Real OAuth with Microsoft 365 | Wired in a later phase; this release captures config only. Document this explicitly in the UI. | W |

---

## 9. Agentic / AI Features

The agentic layer differentiates this StaffMind. Each agentic capability runs with a confidence score and a human-in-the-loop checkpoint where it touches customer-visible or financially-material outputs.

### 9.1 Agent Catalog

| ID | Capability | Behavior | Pri |
|---|---|---|---|
| **AGT-01** | Account & Contact Enrichment | Fetch firmographics, employee count, public revenue, industry, HQ from LinkedIn / ZoomInfo / Copilot. Surface for one-click confirmation. | M |
| **AGT-02** | Lead Capture from Teams | Parse a Teams natural-language instruction into a Lead record; confirm fields inline. | M |
| **AGT-03** | Agentic MQL Scoring | Score lead against revenue threshold, fit, decision-maker presence; recommend MQL pass/hold with confidence; HITL approves. | M |
| **AGT-04** | Call Prep Brief | Before a salesperson's call, auto-generate a prep brief: account snapshot, contact bio, similar past projects, leading questions, talking points. | M |
| **AGT-05** | Meeting Note Extraction | Listen-in (with consent) on customer meetings; produce structured summary + action items; HITL confirm before broadcast. | M |
| **AGT-06** | Action-Item Routing | Detect action items in notes / chats / emails; route to the responsible role with a draft due date. | M |
| **AGT-07** | Stage Stuck Detection | Detect opportunities sitting too long in a stage; surface a "Why is this stuck?" rationale based on activity gaps and missing artefacts. | M |
| **AGT-08** | Win/Loss Pattern Mining | Across closed deals, identify recurring loss reasons, competitor patterns, and fix recommendations. | S |
| **AGT-09** | Estimation Assist | Given a closed-developing opportunity, suggest a baseline effort estimate using historical similar engagements; HITL refines. | C |
| **AGT-10** | Pipeline Q&A (Mudila Agent) | Natural-language pipeline Q&A and updates over Teams, with citations. | M |
| **AGT-11** | Contract Status Surfacing | Pull NDA / MSA / SOW state from Claim and present it inline on the opportunity, including bottlenecks. | M |
| **AGT-12** | Reminder Agent | Periodic nudges to the user with prioritized "what to work on next". | S |
| **AGT-13** | Sentiment Analysis | Across recorded customer interactions, classify stakeholder sentiment and trend it over time. | S |
| **AGT-14** | Shortfall-Against-Target Insight | Continuously compare booked + projected revenue against the BoB target and surface a narrative in the leader's morning brief. | S |
| **AGT-15** | Closed-Lost Pattern Brief | Periodically generate a 1-page "what we are losing on, and to whom" summary. | S |

### 9.2 AI Governance — Confidence, HITL, Feedback, Fallback **(New)**

Every agent listed above MUST comply with the following governance bands. These are enforced at the platform level (not per-agent code), via the `AgentDecision` envelope.

#### 9.2.1 Confidence Bands
| Confidence | Behavior |
|---|---|
| ≥0.80 (high) | Surface as recommendation; one-click HITL approval; bulk-approve allowed |
| 0.50–0.79 (medium) | Surface as draft; HITL approval required before any persistent or customer-visible effect |
| <0.50 (low) | Do NOT surface as a primary recommendation; offer as "possibility" only; require explicit user invocation |

Thresholds are admin-configurable per agent (`AgentConfig.confidence_high_threshold`, `confidence_low_threshold`). Defaults shown above.

#### 9.2.2 HITL Required For
- Any record mutation derived from an NL command (FR-NLP-06)
- Any external-facing message draft (email, Teams broadcast)
- Closed-Won finalization (FR-OC-03)
- MQL agent recommendation (FR-Q-02)
- Action-item dispatch (FR-OD-03)
- Down-size > configured threshold (FR-OC-07)

#### 9.2.3 Feedback Loop
- Every HITL decision (approve / reject / edit-and-approve) is captured on `AgentDecision`.
- Per-agent acceptance rate (KPI-14) is dashboarded.
- Rejection rationale (free text + structured taxonomy: "wrong intent / wrong values / out of policy / other") drives prompt/model iteration.

#### 9.2.4 Prompt & Model Governance
- All prompts are version-controlled in code; the active `prompt_version` is stamped on every `AgentDecision`.
- Model identifier (provider + model + version) is stamped on every `AgentDecision`. Examples: `anthropic/claude-opus-4-8`, `anthropic/claude-sonnet-4-6`.
- A new prompt version is shadow-evaluated against the last 30 days of decisions before promotion to live (offline replay).
- Prompt-injection defense: user input is fenced and never templated into a system role.

#### 9.2.5 Explainability
- Every recommendation surfaces a one-line rationale ("scored 0.82 because: account revenue $300M > $250M threshold, primary contact title contains 'VP', industry = Financial Services").
- Citations link to the underlying record IDs (FR-NLP-04).

#### 9.2.6 Failure Handling & Fallback
- Agent timeout: 30s soft, 60s hard. On timeout, surface "Agent unavailable — please try again or proceed manually."
- Provider 5xx: exponential backoff with jitter, max 3 retries, then graceful degradation (the action remains available; just no AI assist).
- Cost cap per org per month (configurable). On breach, low-priority agents pause until next month or admin lifts.
- All failures emit an `AgentDecision` row with `outcome=failed` and the error class.

#### 9.2.7 AI Audit Log
- Every agent invocation logs: `agent_id`, `input_hash` (SHA-256 of input), `prompt_version`, `model`, `confidence`, `output_summary`, `latency_ms`, `cost_estimate`, `hitl_outcome`.
- Retained 2 years.

#### 9.2.8 PII Handling
- PII in prompts is allowed when the user has the record's read permission.
- PII in transcripts redacted on retention (configurable: keep / redact / discard) per FR-DR-* (New).

---

## 10. Integration Requirements

| System | Direction | Scope |
|---|---|---|
| **Microsoft Teams** | Bidirectional | Lead/Opportunity creation, NLP queries and updates, opportunity-specific channel auto-creation, notifications, meeting recording with bot, action-item dispatch. |
| **Microsoft Outlook / Exchange** | Inbound | Marketing inbox parsing for inbound leads; calendar context for meeting prep. |
| **Claim (CLM)** | Read-mostly | NDA / MSA / SOW status, redline state, signature progress; opportunity → contract linkage by opportunity ID. Source of truth for contracts. |
| **ZoomInfo** | Inbound (API) | Account and contact enrichment, org charts, decision-maker indicators. |
| **LinkedIn / Sales Navigator** | Inbound | Contact profile enrichment, first-degree connections from Pinacca employees. |
| **Microsoft Copilot** | Bidirectional | Agentic enrichment, NLP, summarization layer where available. |
| **DocuSign** | Inbound | Drop a signed SOW PDF directly into StaffMind as an attachment to an opportunity. |
| **Power BI** | Outbound | Existing reports — phase out as the native dashboard reaches parity. Curated dataset exposed. |
| **Delivery PMO MIS** | Outbound (loose) | Push closed-won projection by opportunity ID; receive actuals back for reconciliation. |
| **Marketing Tools** | Inbound | Campaign source attribution; sub-source granularity. |
| **Identity Provider (Entra ID / Azure AD)** | SSO + SCIM | Single sign-on, role and region claim mapping. **(New)** SCIM provisioning for create/update/deactivate. |
| **Email (SMTP / Microsoft Graph) (New)** | Outbound | Sending system notifications via the org's chosen provider. |

### 10.1 Boundary Diagram (textual)

- **StaffMind owns:** lead-to-close lifecycle, account/contact, activity, dashboards, BoB projection.
- **Claim owns:** NDA, MSA, SOW, redlines, signature workflow. StaffMind surfaces a read-only view via opportunity ID.
- **Delivery PMO owns:** actual billed revenue, milestone tracking, project execution. StaffMind pushes closed-won projections; PMO returns actuals for reconciliation.

### 10.2 Integration NFRs **(New)**

| ID | Requirement |
|---|---|
| **INT-NFR-01** | All external API calls go through a typed gateway with retries, circuit breakers, and per-provider rate-limit awareness. |
| **INT-NFR-02** | Provider credentials stored only in a secrets vault (Azure Key Vault / Doppler / HashiCorp). Never in DB or config files. |
| **INT-NFR-03** | Integration health dashboard tracks per-provider: success rate, p95 latency, last error, rate-limit headroom. |
| **INT-NFR-04** | A failing external integration MUST NOT block StaffMind core flows; users see "Enrichment unavailable" rather than a hung page. |
| **INT-NFR-05** | Provider-side webhook deliveries verified by HMAC signature where supported. |

---

## 11. Non-Functional Requirements

| ID | Area | Requirement |
|---|---|---|
| **NFR-01** | Availability | 99.5% during business hours across regions; planned maintenance windows announced 5 business days in advance. |
| **NFR-02** | Performance | Page load under 2 seconds for opportunity views (p95); dashboard refresh under 5 seconds for the standard sales-leader view; NLP query response under 6 seconds (p95). |
| **NFR-03** | Scalability | Sized initially for ~30 internal users, ~10K accounts, ~3K active opportunities; design must accommodate 5× growth without re-architecture. |
| **NFR-04** | Security | SSO via Entra ID; role-based access control with region claims; encryption in transit (TLS 1.2+) and at rest (AES-256). |
| **NFR-05** | Data Privacy | Compliance with applicable regimes (GDPR for EU contacts where applicable; standard PII handling for US/IN/AU). |
| **NFR-06** | Auditability | Every state transition, qualification decision, and agentic recommendation logged with actor, timestamp, and rationale. |
| **NFR-07** | Mobile / Teams Reach | All capture flows usable from Teams mobile; full-screen editing optional in browser. |
| **NFR-08** | Localization | Multi-currency. UI in English. Date and number formats by user locale. |
| **NFR-09** | Backup & DR | Daily incremental, weekly full backup; RPO ≤ 24h, RTO ≤ 8h. |
| **NFR-10** | Observability | Application metrics, agent decision logs, and integration health surfaced to the platform team. |
| **NFR-11** | Extensibility | Lead source taxonomy, MQL criteria, stage SLAs, and closed-lost reason list are configuration, not code. |
| **NFR-12** | Rate-Limit Handling | External enrichment calls respect provider rate limits with backoff and caching. |
| **NFR-13 (New)** | Browser Support | Latest 2 versions of Chrome, Edge, Safari, Firefox. No IE. |
| **NFR-14 (New)** | Accessibility | WCAG 2.1 AA conformance for the web app. Keyboard navigation across all primary flows. Screen-reader-friendly labels on icon-only buttons. |
| **NFR-15 (New)** | API Versioning | All APIs under `/api/v1/`. Breaking changes require a new major prefix (`/api/v2/`) and 6-month overlap. |
| **NFR-16 (New)** | Telemetry Privacy | Telemetry events capture user_id (hashed for off-platform reporting), action, entity_type, timestamp. No customer PII in telemetry. |

### 11.1 Performance Service Levels **(New)**

| Page / Action | p50 | p95 | p99 |
|---|---|---|---|
| Opportunity detail load | 800ms | 2.0s | 3.5s |
| Contacts list (200 rows) | 600ms | 1.8s | 3.0s |
| Sales Leader Dashboard load | 1.5s | 5.0s | 8.0s |
| Global search response | 200ms | 500ms | 800ms |
| Mudila NLP Q&A response | 2.5s | 6.0s | 10.0s |
| Bulk assign owner (≤200 rows) | 1.5s | 4.0s | 7.0s |
| Activity timeline (50 items) | 500ms | 1.5s | 2.5s |
| Login → first interactive | 1.5s | 3.5s | 5.0s |

Targets validated by an automated synthetic-load suite running on every release candidate.

### 11.2 Data Retention **(New)**

| Data | Retention | Disposition |
|---|---|---|
| Active records (Account, Contact, Lead, Opportunity, Activity) | Indefinite while active | Soft-delete → 30 days grace → hard-delete |
| Audit log | 7 years | Archive to cold storage; no delete |
| Meeting transcripts | 12 months default, configurable per customer | Redact PII on expiry |
| Attachments | 7 years default, configurable up to 10 years | Hard-delete on expiry |
| Agent decision logs | 2 years | Archive to cold storage |
| Notification logs | 90 days | Hard-delete |
| Login / session logs | 12 months | Archive to cold storage |
| Telemetry events | 24 months | Aggregate after; raw archived |

### 11.3 Backup & Disaster Recovery **(New)**

- Daily incremental + weekly full DB backups; offsite copy in a different region.
- Backup integrity verified weekly via automated restore-and-checksum into a sandbox.
- RPO ≤ 24h, RTO ≤ 8h.
- DR drill quarterly.
- Application infrastructure deployable from infrastructure-as-code (Terraform); deployment runbook lives in `runbooks/`.

### 11.4 Monitoring & Operational Health **(New)**

- Application metrics: request rate, p95 latency, 4xx/5xx ratio, queue depth, agent latency, AI cost.
- Health check endpoints: `/api/v1/health` (liveness), `/api/v1/health/ready` (dependency probe).
- On-call rotation page-on-symptom thresholds: 5xx ratio >2% for 5 min, p95 >5s for 10 min, queue depth >1000 for 5 min.
- Operational dashboard accessible to org_admin showing: integration health, agent failure rate, queue depth, top errors of the last 24h.

---

## 12. Access Control and Security

### 12.1 Role Catalog

| Role | Default Access |
|---|---|
| **super_admin** | Cross-org operations; feature flags; break-glass. |
| **exec / Executive Leadership** | Global read; configurable write on closed-won validation and approvals. |
| **org_admin** | Org-wide configuration (users, roles, regions, integrations, AI config, catalogs). Read on all business data; write where explicit. |
| **sales_manager / Sales Leader** | Global read in own region; write on own-region opportunities; approval rights on stage transitions and discount thresholds. |
| **sales_rep / Salesperson** | Read/write on own opportunities; read on region pipeline; no access to other regions by default. |
| **pre_sales** | Read on opportunities they are tagged on; write on activities, action items, proposal status. |
| **marketing_lead** | Read/write on leads; read on opportunities for source-attribution analytics. |
| **sales_ops / Data Steward** | Read/write on accounts and contacts; read on leads/opportunities; merge/dedup authority. |
| **delivery_pmo_user** | Read on closed-won opportunities and SOW refs; no access to leads or active opportunities. |
| **delivery_pmo_system** | Service-only actor for PMO reconciliation; cannot human-auth (blocked at login path). |
| **restricted_partner** | Read on entity-scoped opportunities only, per FR-RC-03. |

### 12.2 Iron Rule 4 — Three-Layer Scope **(formalized in v2)**

Every read and write on a business entity MUST enforce three scope layers, in order:

1. **Tenancy**: `org_id = actor.org_id`.
2. **Region**: for region-scoped roles, the record's region must equal `actor.region_id` (region inherited via Account for child entities).
3. **Restricted-partner allow-list**: for restricted_partner role, the record's `account_id` must be in `actor.allowed_account_ids`.

Bug-class prevention: enforced in service base class. Routers cannot bypass.

### 12.3 Authentication **(New)**

| ID | Requirement |
|---|---|
| **AUTH-01** | Primary auth: SSO via Entra ID (OIDC). Role and region claims mapped from group membership. |
| **AUTH-02** | Local-password fallback for break-glass: org_admin can issue a one-time token; password must meet policy (AUTH-04). |
| **AUTH-03** | MFA required for org_admin, super_admin, sales_manager, exec roles. Strongly recommended for all. |
| **AUTH-04** | Password policy: ≥12 chars, complexity (3 of 4 categories), no reuse of last 12, rotate ≤180 days. |
| **AUTH-05** | Account lockout after 5 failed attempts within 15 minutes; unlock by admin or after 30 minutes. |
| **AUTH-06** | Sessions: access token 15 min, refresh token 7 days, sliding refresh; tokens invalidated on logout & on role change. |
| **AUTH-07** | Idle session timeout 30 min; absolute session 8h; configurable per org. |
| **AUTH-08** | All auth events (login, logout, MFA, lockout, password change) audit-logged. |
| **AUTH-09** | SCIM provisioning from Entra: create / update / deactivate users automatically. |
| **AUTH-10** | Single sign-out: when IdP sessions are revoked, StaffMind sessions invalidate on next request. |

### 12.4 Authorization **(strengthened)**

| ID | Requirement |
|---|---|
| **AUTHZ-01** | RBAC + region scoping enforced server-side; UI hiding is convenience only. |
| **AUTHZ-02** | Permission checks happen in service base class; routers compose. |
| **AUTHZ-03** | Bulk operations validate per-row permission; silently drop unauthorized rows from the affected count and surface to the user as "N of M processed; M−N skipped due to permissions." |
| **AUTHZ-04** | All cross-region write attempts logged as security events. |
| **AUTHZ-05** | Privilege escalation (role change) requires org_admin and writes an audit row including before/after roles. |

### 12.5 Data Protection **(strengthened)**

| ID | Requirement |
|---|---|
| **DP-01** | TLS 1.2+ everywhere; HSTS; certificate pinning where the client is fixed. |
| **DP-02** | DB encryption at rest with AES-256; key rotation annually. |
| **DP-03** | Secrets in a managed vault; never in code, env files committed to git, or DB. |
| **DP-04** | PII fields (email, phone, transcripts) flagged in the data model; redactable on export. |
| **DP-05** | Backups encrypted with separate keys; offsite copy in a different region. |
| **DP-06** | Customer commercial terms (price, discount) visible to deal team and leadership; redacted in cross-region or pass-through views by default. |
| **DP-07** | Meeting transcripts stored only with explicit consent; subject to retention configuration. |

### 12.6 API Security **(New)**

| ID | Requirement |
|---|---|
| **APISEC-01** | All API endpoints require a valid JWT; no anonymous endpoints other than health checks and login. |
| **APISEC-02** | Rate-limit per user: 600 req/min sustained, burst 1200; per-IP: 1200 req/min. |
| **APISEC-03** | Input validation via Pydantic; reject extra fields. |
| **APISEC-04** | OWASP Top-10 hardening: SQL injection (parameterized queries only), XSS (server-side escaping + CSP), CSRF (double-submit token or SameSite=Strict cookies), SSRF (egress allow-list), Authorization broken access (every endpoint runs through `apply_*_scope` helpers). |
| **APISEC-05** | CORS allow-list per environment. |
| **APISEC-06** | Response headers: `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Content-Security-Policy`, `Strict-Transport-Security`. |
| **APISEC-07** | Logs scrubbed of secrets and tokens before persistence. |

### 12.7 Security Logging & Monitoring **(New)**

| ID | Requirement |
|---|---|
| **SECLOG-01** | Log: every login (success/failure), MFA challenge, password change, role change, privilege use (bulk delete, audit export). |
| **SECLOG-02** | Alert on: 10+ failed logins for one account in 10 min; cross-region write attempts; sudden 5xx spike; new device for admin role. |
| **SECLOG-03** | Security-relevant logs forwarded to SIEM. |
| **SECLOG-04** | Quarterly access review by org_admin: list every user, their role, their last login. Inactive >90 days deactivated. |

### 12.8 Compliance **(New)**

| ID | Requirement |
|---|---|
| **CMPL-01** | GDPR-equivalent rights honored for EU contacts: right to access, right to erasure (subject to legal hold), data portability. |
| **CMPL-02** | A Data Processing Impact Assessment (DPIA) completed before launch. |
| **CMPL-03** | Annual security review including penetration test by a third party. |
| **CMPL-04** | Vendor risk review for every external integration (ZoomInfo, LinkedIn, meeting bot provider, etc.). |

---

## 13. Data Relationships (summary)

- Account 1 — N Contacts
- Account 1 — N Goals
- Account 1 — N Leads
- Lead 1 — 0..1 Opportunity (via conversion)
- Account 1 — N Opportunities
- Opportunity 1 — N Activities/Notes
- Opportunity 1 — N Action Items
- Opportunity 0..1 — 0..N SOW References (current release: one SOW per opportunity; multi-SOW captured as separate opportunities sharing a Goal tag)
- Opportunity N — 1 Region
- Goal 1 — N Opportunities (via tag)
- User 1 — N Quota / Target rows (per LoB, per fiscal period)
- **User 1 — N AuditLog rows (as actor) (New)**
- **Opportunity 1 — N Attachments (New)**
- **Opportunity 1 — N AgentDecisions (New)**

---

## 14. Assumptions and Dependencies

1. The Claim (CLM) platform exposes APIs for NDA, MSA, SOW status by opportunity / account / customer key — confirm endpoints with the Claim team.
2. Microsoft 365 / Teams / Entra ID is the standard collaboration and identity stack.
3. ZoomInfo and LinkedIn Sales Navigator licenses are available (or equivalent enrichment provider procured).
4. A meeting-bot / transcription provider with appropriate consent flows is available.
5. Delivery PMO will commit to publishing actuals against opportunity ID with monthly cadence.
6. Existing Dynamics 365 data is exportable for migration.
7. Pinacca is willing to standardize the lead source taxonomy across regions.
8. **(New)** A secrets vault is available (Azure Key Vault or equivalent).
9. **(New)** Anthropic Claude API (or contracted Copilot endpoint) available for the agent layer.
10. **(New)** Container hosting platform (Kubernetes / Container Apps / ECS) is available for deployment.

---

## 15. Constraints

1. Existing third-party StaffMind subscription will be retired only after a successful parallel-run period.
2. No additional headcount assumed for data entry; the platform itself must reduce data-entry load.
3. Region-specific data residency requirements (if any) must be honored — to be confirmed with Legal.
4. Build vs. buy: customization-on-top-of-a-platform is acceptable so long as recurring license cost is materially lower. Pure custom-build is acceptable if TCO is favorable over 3 years.
5. **(New)** All AI model calls must be billable to the org and capped per the AI cost budget (FR-CFG-06).
6. **(New)** No use of public LLMs with non-zero training-on-user-data retention.

---

## 16. Open Questions and Decisions Pending

| ID | Open Question | Owner / Next Step |
|---|---|---|
| OQ-01 | Heat vs. Probability — single or both? Decision: keep both. Reconfirm in stakeholder review. | Sales Leadership |
| OQ-02 | Multi-SOW modeling. Decision: Goal-tag approach for v1. | Sales Leadership + Pre-Sales |
| OQ-03 | Down-sized Closed-Won as event vs. negative opp. Decision: event. | Finance + Sales Leader |
| OQ-04 | Buying Committee — first-class entity or tag. Decision: light-weight tag for v1. | Sales Leadership |
| OQ-05 | Rate-card / pricing engine in Phase 1 — Decision: out; confirm. | Sales Leader + Pre-Sales |
| OQ-06 | Estimation templates in Phase 1 — Decision: out; confirm. | Pre-Sales Lead |
| OQ-07 | Public-shame mode opt-in by region channel. Decision: opt-in; confirm rollout. | Sales Leader |
| OQ-08 | Build vs. buy decision and tech stack. Decision: custom build on FastAPI + React + Postgres. | Engineering |
| OQ-09 | Specific Claim API endpoints and SLAs. | Claim Team + Engineering |
| OQ-10 | Definitive list of regions and country mapping (Middle East scope, Europe coverage). | Sales Leadership |
| OQ-11 **(New)** | Data residency by region — confirm whether US data may transit through India. | Legal + Engineering |
| OQ-12 **(New)** | LLM provider — single vendor (Anthropic) vs. multi-vendor abstraction. | AI Architect |
| OQ-13 **(New)** | Email-integration provider preference (Microsoft 365 OAuth vs. SMTP relay vs. both). | IT Operations |

---

## 17. Proposed Phasing / Roadmap

Phased so the team can retire the existing SaaS quickly while the agentic layer matures.

| Phase | Theme | Scope Highlights | Exit Criteria |
|---|---|---|---|
| **Phase 0** | Foundations & Migration | Identity & SSO; data model; account/contact/lead/opportunity CRUD; region & currency; Dynamics 365 data migration with dedup queue; basic Teams notification; audit log; user admin; org settings. | All entities CRUD usable end-to-end; SSO works; migration dry-run passes; basic dashboards stub up. |
| **Phase 1** | Lifecycle MVP | Full Lead → Opportunity lifecycle; Closed-Won validation with SOW attach; Closed-Lost reason capture; opportunity Teams channel auto-create; basic dashboard (pipeline, BoB, salesperson scorecard); approvals inbox; bulk operations. | KPI-02..KPI-08 measurable; weekly meeting can run from StaffMind. |
| **Phase 2** | Agentic Layer (Capture & Prep) | Account/contact enrichment (AGT-01); Teams NL lead/opp capture (AGT-02); meeting recording + auto-note extraction with HITL broadcast (AGT-05); action-item routing (AGT-06); call-prep brief (AGT-04). | KPI-14 ≥40%; meeting note pipeline live. |
| **Phase 3** | Agentic Layer (Insight & Intelligence) | Mudila Agent NLP Q&A on pipeline (AGT-10); agentic MQL scoring (AGT-03); stale-stage detection (AGT-07); similar-work surfacing; QBR-grade win/loss pattern mining (AGT-08). | KPI-09 within ±20%; AGT-10 satisfaction survey ≥4/5. |
| **Phase 4** | Reporting Polish & Claim Surface | Native dashboard reaches parity with Power BI; Claim status surfacing on opportunity (AGT-11); goal/aspiration roll-up reporting; mobile (Teams mobile) parity for capture flows; Executive + Regional + Quota dashboards. | KPI-04 = 100%; Power BI usage trends to zero. |
| **Phase 5** | Optional Extensions | Estimation assist (AGT-09); rate-card / pricing engine; deeper buying-committee modeling; advanced agent capabilities; pass-through revenue automation; full Microsoft 365 OAuth email integration; closed-lost re-open workflow. | — |

### 17.1 Phase Gate Reviews **(New)**

Each phase exits via a review meeting attended by Sales Leadership, Engineering Lead, QA Lead, AI Architect, Security Architect, and Product Manager. Sign-off is on:

- Functional acceptance against the in-phase FR list.
- KPIs to date.
- Security & accessibility regression tests pass.
- Migration reconciliation (where applicable).
- Documentation & runbooks updated.

---

## 18. Risks and Mitigations

| ID | Risk | Mitigation |
|---|---|---|
| **R-01** | User adoption — team may default back to "the old way". | Teams-first capture, agentic enrichment, and Mudila Agent ensure new system is faster. Sales-leader visibility creates accountability. Phase 2 lands the friction-reducing wins early. |
| **R-02** | Agentic mis-steps (wrong MQL score, wrong note extraction). | HITL gates at every customer-visible / financially-material output. Confidence scores exposed. Easy "this is wrong" feedback loop. |
| **R-03** | Data migration loss / duplication. | Dedup queue with data steward; parallel-run period; reconciliation report before cutover. |
| **R-04** | Claim integration scope creep. | Strict read-only surface; documented API boundary; no clause / signature workflow inside StaffMind. |
| **R-05** | Region / access misconfiguration exposes pass-through partner users to global pipeline. | Most-restrictive-wins access model; explicit pass-through tag; quarterly access review. Iron Rule 4 enforced in service base class. |
| **R-06** | Agent vendor / model lock-in. | Abstract the agent layer behind an internal interface; underlying model can be swapped. |
| **R-07** | Currency and FX-rate drift in roll-ups. | Daily FX-rate refresh; report watermark with rate-as-of timestamp; configurable base currency. |
| **R-08** | Recording / privacy non-compliance. | Explicit consent at meeting start; per-customer retention rules; standard PII redaction options. |
| **R-09 (New)** | LLM cost runaway. | Per-org monthly cost cap (FR-CFG-06); cost-per-decision logging; low-priority agents auto-pause when cap breached. |
| **R-10 (New)** | Vendor outage cascades to user-facing pages. | Graceful degradation everywhere; "Enrichment unavailable" surfaced without blocking the page; circuit breakers per provider. |
| **R-11 (New)** | Bad migration of historical pipeline corrupts forecasts. | 30-day shadow run; per-record source_id; trivially reversible rollback. |
| **R-12 (New)** | Insider threat — sales rep exfiltrates contact list before leaving. | Per-record download audit; bulk-export rate-limited and reviewed; quarterly access review. |

---

## 19. UX & Design Requirements **(New)**

### 19.1 Information Architecture
- **Global nav:** Dashboard, Leads, Opportunities, Accounts, Contacts, Activities, Reports, AI Assistant, Settings.
- **Top bar:** Org switcher (multi-tenant future), global search, notifications, user menu.
- **Right-rail detail panel** pattern on Contacts / Leads / Opportunities lists.

### 19.2 Visual System
- Design tokens (CSS variables) for color, spacing, type, radii. Two themes: light, dark.
- Brand-primary used for primary actions only; neutral chrome elsewhere.
- WCAG 2.1 AA color contrast (≥4.5:1 for body, ≥3:1 for large text).

### 19.3 Interaction Patterns
- **Half-canvas side panel** for create/edit (Contacts/Leads/Opps create) — slides from the right at 50% viewport on lg.
- **Centered modal** reserved for confirmations and short forms (≤4 fields).
- **Toast** for ephemeral feedback (success, error, info). Critical errors stay until dismissed.
- **Inline edit** for single-field changes on detail panel; explicit Save for multi-field forms.
- **Optimistic UI** for actions whose backend confirmation typically arrives in <1s; revert with toast on failure.

### 19.4 Empty States
- Every list page has a real empty-state illustration + one-line description + "Create your first X" CTA.
- Empty cells render as `—` or `--` (never blank, never "null").

### 19.5 Loading & Error States
- Skeleton loaders for slow lists (>200ms perceived).
- Inline retry on transient failures.
- Form errors surfaced inline at the field; server errors surfaced as toast + field-level highlight.

### 19.6 Keyboard Shortcuts
- `/` focuses page search.
- `Esc` closes the topmost dialog / panel.
- `Ctrl/Cmd+Enter` submits the focused form.
- `?` shows the shortcut help dialog.

### 19.7 Mobile / Teams Mobile
- All capture flows (create lead, log activity, set heat) usable from Teams Mobile.
- Table pages collapse to card view below the `md` breakpoint.

---

## 20. Quality Assurance Requirements **(New)**

### 20.1 Test Strategy
| Layer | Coverage Target | Toolchain |
|---|---|---|
| Unit tests (backend services) | ≥85% line coverage on service layer | pytest |
| API contract tests | 100% of routes | pytest + HTTPX |
| Frontend component tests | Critical components (forms, dialogs, tables) | Vitest + Testing Library |
| End-to-end | Top 20 user journeys | Playwright |
| Iron Rule 4 isolation tests | Every read & write endpoint | pytest integration suite |
| Migration validation tests | All migrations up/down idempotent | Alembic + pytest |
| Performance regression | NFR p95 targets | Locust / k6 on release branch |
| Security / SAST | Per push | Bandit, Trivy, Snyk |
| Accessibility | Per PR touching UI | axe-core in CI |

### 20.2 Definition of Done
A requirement is "done" only when:
1. Acceptance criteria pass (manual + automated).
2. Unit and contract tests written and passing.
3. Iron Rule 4 isolation tested.
4. Audit log row produced where applicable.
5. Telemetry event emitted where applicable.
6. Documentation (in-app help + runbook entry) updated.
7. Accessibility check passes (axe).

### 20.3 Test Environments
- **Local:** Docker Compose (Postgres, Redis, NATS, etc.).
- **Dev:** Shared cloud env, latest main.
- **QA:** Release candidate branch, automated full-suite run.
- **Staging:** Production-mirror with anonymized data; sales / pre-sales user acceptance testing.
- **Production:** Blue/green deploy; automatic rollback on smoke-test failure.

---

## 21. DevOps & Operations Requirements **(New)**

### 21.1 Deployment
- Container-based deployment (Docker images per service).
- Infrastructure-as-code (Terraform).
- Blue/green deployment with automated smoke tests gating cut-over.
- Zero-downtime DB migrations: additive forward, then code, then cleanup migration (3-phase).

### 21.2 Configuration
- All environment-specific config via env vars + secrets vault. No environment-specific code paths.
- Feature flags via a flag service for risky rollouts (e.g., AGT-10 in a single region first).

### 21.3 Observability
- Structured logs (JSON), forwarded to a central log store.
- Metrics: Prometheus scraping; Grafana dashboards.
- Traces: OpenTelemetry; per-request `request_id` propagated through services and into logs.
- Audit log queryable directly.

### 21.4 Incident Response
- On-call rotation with escalation policy.
- Runbooks for: SSO failure, DB failover, agent provider outage, queue backlog, integration health drop, mass auth lockout.
- Post-incident review within 5 business days; blameless format; action items tracked.

---

## 22. Traceability Matrix **(New)**

End-to-end traceability: Business Goal → Feature → FR → UI → API → DB → Test.

| Goal | Feature | FR IDs | UI Surface | API | DB Tables | Test IDs |
|---|---|---|---|---|---|---|
| G-1 | Retire Dynamics | FR-DM-* | Settings → Migration | `/migration/*` | All entities | Migration suite |
| G-2 | BoB from GTM | FR-T-01..11 | BoB Setup, Dashboard | `/quotas/*`, `/forecast/*` | quotas, opportunities | AC-T-01..03 |
| G-3 | Pipeline vs target visibility | FR-T-04, FR-R-01..16, AGT-14 | Sales Leader Dashboard | `/reports/*` | quotas, opportunities | KPI-09 |
| G-4 | Sales productivity | FR-L-02, AGT-01..06, FR-AN-* | Contacts, Leads, AI Assistant, Teams | `/leads/*`, `/contacts/*`, `/agents/*` | leads, contacts, activities, agent_decisions | KPI-05, KPI-06, KPI-07 |
| G-5 | Run-rate snapshot | FR-T-05, FR-OC-04 | Dashboard | `/forecast/*` | opportunities, sow_refs | KPI-10 |
| G-6 | Knowledge that stays | FR-AN-01..08, FR-AC-07..08 | Contact / Opp detail | `/activities/*` | activities | KPI-19 |
| G-7 | Lessons learned | FR-OC-05..06, AGT-08, AGT-15 | Win/Loss Report, QBR brief | `/reports/win_loss`, `/agents/qbr-brief` | opportunities | KPI-08 |
| G-8 | One system | FR-AC-02, FR-DM-*, FR-S-01 | Global Search, Migration, Dedup | `/accounts/*`, `/contacts/*` | accounts, contacts | KPI-13 |
| G-9 | Standardized multi-region | FR-RC-*, FR-CFG-08 | Region picker, region-scoped lists | Region middleware | regions, users | KPI-20 |
| G-10 | Boundary with Claim/PMO | FR-OC-02, AGT-11, FR-DM-07 | Opp detail Claim panel; Handoff | `/integrations/claim/*` | sow_refs | INT-NFR-01..05 |

Every FR not in the table above MUST appear in a per-FR traceability addendum maintained by the QA team. The skeleton above shows the matrix shape; the addendum is generated as part of test reporting.

---

## 23. Next Steps

1. Stakeholder review of this v2 document — walkthrough with sales, pre-sales, marketing, delivery, leadership.
2. Resolve open questions in §16.
3. Engineering to finalize tech stack and post Phase 0 sprint plan.
4. Confirm Claim API surface and Delivery PMO reconciliation cadence.
5. Convert the requirements above into prioritized epics in the issue tracker.
6. Define migration plan from Dynamics 365 with cutover window.
7. Schedule Phase 0 kickoff with named accountable people per persona.

---

## Appendix A — Source Traceability

This appendix maps requirements back to specific moments in the source workshop transcripts so reviewers can trust that the document reflects what was actually said.

| Theme | Source Quote (paraphrased / abridged) | Derived Requirements |
|---|---|---|
| GTM target setting | "Start with the vision for the sales itself... shoot for $10 million... apportion across the lines of service." — Kannan; "October/December GTM strategy meetings... set targets for the year." — Satya | Vision Pillar 1, Goal G-2, FR-T-01..09 |
| Per-individual + practice numbers | "Each [salesperson] would have to be associated with a number, individually tracked... sales and pre-sales tied at the hip... shared number for the LoB practice." — Kannan | FR-T-02, FR-T-03 |
| BoB-first tracking | "Right from the get-go my StaffMind is tracking me to my targets." — Kannan | FR-R-01, FR-R-02, FR-T-04, FR-G-* |
| Run-rate snapshot + shortfall | "At any spot in time... monthly run rate, quarterly run rate." — Kannan | FR-T-04..06, AGT-14 |
| Estimated revenue vs. actuals | "It's not booked revenue... it's estimated revenue only." — Srikanth | G-5, §4.2, FR-OC-04 |
| Hit-by-truck knowledge | "Imagine a Kannan walking out — you walk out with all the knowledge which is not in the system." — Satya | Vision Pillar 5, G-6 |
| Lessons learned for QBR | "QBR... six things last quarter and two of them bombed because of [reasons]." — Kannan | G-7, AGT-08, AGT-15 |
| Lead nourishment | "That's the nourishing the lead." — Srikanth | FR-Q-06, AGT-03 |
| Sentiment analysis | "Some sort of sentiment analysis." — Shishir | FR-Q-07, AGT-13 |
| Replace fragmented tooling | "Power BI is clunky... use this dashboard to run our sales meetings." — Satya | Vision Pillar 9, G-8, FR-R-01 |
| Sales+Pre-Sales tied at the hip | "What I achieve is a function of what they can bring me... shared number." — Kannan | Vision Pillar 3; FR-OD-01; RACI |
| Account dedup | "Pinacca, Pinacca Space IT, PINACCA INC — treated as separate accounts." — Shishir | FR-AC-02; FR-DM-02 |
| Lead capture from Teams | "It should be far more simple than me having to pop up my app." — Kannan | FR-L-02, AGT-02 |
| Sub-source granularity | "Search engine — Google, Bing, LLM." — Shishir | FR-L-06; §6.2 |
| Agentic MQL | "Pass the threshold... agent says threshold passed, qualify... 80% confidence." — Kannan | AGT-03, FR-Q-02 |
| Stale lead alert | "If a lead is stagnant for more than a week, maybe a reminder can go." — Shishir | FR-L-09 |
| Meeting recording + notes | "Meeting recording participant... extract the notes and propagate to stakeholders." — Srikanth/Kannan | FR-AN-01, FR-AN-02, AGT-05 |
| Stage names present-continuous | "Qualifying, Developing, Proposing, Closing — with -ing." — Satya/Kannan | §7.1 |
| POC flag | "POC needed for this opportunity flag yes or no." — Satya | FR-OP-04 |
| NDA / MSA / SOW state | "Claim is the source of truth." | FR-OC-02, AGT-11 |
| Closed-Lost reason taxonomy | "Two fields: a drop-down of reasons, plus a notes column." — Satya | FR-OC-05, FR-OC-06 |
| BoB reconciliation key | "A simple key — opportunity ID — that ties StaffMind to delivery." — Kannan | §10.1, FR-OC-04 |
| Goal/aspiration tagging | "Instead of parent/child, use a tag that maps to the account goal." — Satya/Kannan | FR-G-* |
| Down-size adjustment | "Customer cut from one year to six months — retrofit without negative opportunity." — Kannan | FR-OC-07 |
| Region access | "Country, Region, Global — three levels." — Satya | FR-RC-* |
| Sister-co pass-through | "Mortgage Connect — auto-won opportunity to take credit." — Satya | FR-SC-* |
| Pipeline dashboard | "Dashboard with pipeline value, GTM bucket breakdown, optimistic/pessimistic." — Satya | FR-R-01 |
| NLP query interface | "Type in — what stage is it, where is the redline." — Kannan | FR-NLP-*; AGT-10 |
| Aging / public shame | "Show how long the lead has been open... public shaming." — Satya | FR-L-09, FR-N-06 |

---

## Appendix B — Glossary

| Term | Definition |
|---|---|
| **BoB** | Book of Business — the running ledger of booked, in-pipeline, and projected revenue versus annual targets. |
| **CLM / Claim** | Pinacca's contract lifecycle management platform; the source of truth for NDA, MSA, SOW, and signature. |
| **StaffMind** | The system described in this document. |
| **GTM** | Go-To-Market — the strategy and offering buckets against which targets are set. |
| **HITL** | Human-in-the-loop — a pattern where an agent proposes and a human confirms. |
| **LoB** | Line of Business — e.g., Integration, AI, Modernization, Managed Services. |
| **MQL** | Marketing Qualified Lead. |
| **MSA** | Master Services Agreement. |
| **NDA** | Non-Disclosure Agreement. |
| **POC / POV** | Proof of Concept / Proof of Value. |
| **SOW** | Statement of Work. |
| **SQL** | Sales Qualified Lead (not the database language, in this context). |
| **TCV / ACV** | Total Contract Value / Annual Contract Value. |
| **BAFO** | Best and Final Offer — a sub-status of the Closing stage during negotiation. |
| **Mudila Agent** | Internal codename for the Pinacca NLP agent that lives in Microsoft Teams. |
| **Iron Rule 4 (New)** | The three-layer scope guarantee (tenancy + region + restricted-partner allow-list) enforced at the service base class on every read and write. |
| **DPIA (New)** | Data Processing Impact Assessment — a regulatory artifact required before launch for PII-handling systems. |
| **HITL gate (New)** | A required human approval step before an agent recommendation has persistent or customer-visible effect. |
| **AgentDecision (New)** | The envelope record stored for every agent invocation, carrying confidence, prompt version, model, citations, HITL outcome. |
| **Pass-through Opportunity (New)** | A sister-company-attributable opportunity that auto-closes as Won, used to attribute the revenue to the right person without misrepresenting the deal as primary sales. |

---

## Appendix C — Conventions

- **(New)** at the start of a heading or row indicates content added in v2.
- IDs follow the format `FR-<area>-<NN>` (functional), `AGT-<NN>` (agent), `NFR-<NN>` (non-functional), `KPI-<NN>` (KPI), `AC-<area>-<NN>` (acceptance criterion), `BR-<area>-<NN>` (business rule), `VR-<area>-<NN>` (validation rule).
- Priorities: **M** (Must) blocks Phase exit. **S** (Should) targeted but slip-able. **C** (Could) opportunistic. **W** (Won't this release).
- All API paths shown are under `/api/v1`.

---

**End of v2 document.**
