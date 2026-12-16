# StaffMind — Manual Test Guide

A recommended walkthrough that exercises every major surface in roughly
the order data flows through the app. Each role builds on data created
by the previous one.

## Before you start

```powershell
# Confirm the stack is up
docker compose ps
# Expect: api, frontend, worker, beat, postgres, redis, mailpit (healthy)
```

Open **http://localhost:8701**. All dev users use password **`dev`**.

The QA scripts give you a baseline before manual testing:

```powershell
$env:PYTHONIOENCODING="utf-8"
python scripts/qa_lifecycle.py    # full lead -> opp -> close-won path
python scripts/qa_cross_role.py   # 10 roles x 18 endpoints
python scripts/qa_negative.py     # auth bypass, role gates, validation
```

If `qa_cross_role.py` reports any 5XX, stop and investigate before manual.

---

## Recommended order

The fastest manual sweep visits roles in this order. Each role's flow
creates data the next role reads — so you find broken cross-role
visibility immediately instead of late.

### 1. **org_admin.dev@pinacca.com** — setup pass

This is your "start here" role. You're configuring the org before
anyone else logs in.

| Page | What to verify |
|------|---------------|
| **Settings → Org settings** | Regions list shows seeded regions. Add a new region (test currency validator — try `BAD` and confirm rejection). Lead-sources list. Service offerings. |
| **Settings → Users** | Self-serve signups in "pending" status; approve / reject each. |
| **Contacts → Connect email** | Email integration dialog opens; new SMTP fields visible (host, port, username, password, STARTTLS). |
| **Settings → Org email integration** | Save provider config. The password field shows "stored - leave blank to keep" badge after first save. |
| **Digests** | Subscribe-team panel; admin-only verify controls (Send to user, Dispatch all due now). |
| **Approvals** | Both tabs (AI Decisions, Business Approvals) load; pending approval counter accurate. |

### 2. **marketing.lead.dev@pinacca.com** — feed the funnel

| Page | Action |
|------|--------|
| **Leads** | Create a new inbound lead. Set source channel + sub-channel. Verify BANT toggles persist. |
| **Leads** | Trigger MQL approve with a rationale. Confirm the lead's status moves from `new` → `qualifying_mql`. |
| **Activities timeline** | The MQL approval should appear here with the rationale in the body. |
| **Knowledge / Templates** | Create an email template + a knowledge article — these are role-gated to marketing+. |

### 3. **sales.manager.dev@pinacca.com** — qualify + assign

| Page | Action |
|------|--------|
| **Leads** | Filter to the lead from step 2. SQL-approve it. Confirm lifecycle moves to `qualified`. |
| **Leads → Convert** | Convert to an opportunity. Auto-create the account if it doesn't exist. |
| **Sales pairings** | Assign reps to accounts/regions. |
| **Goals** | Set a target for a rep (test number formatting + currency dropdown). |
| **Sales-leader dashboard** | Verify KPIs render; charts render; no console errors. |
| **Approvals → Business** | Create a discount/exception request that requires manager approval. |

### 4. **hema@pinacca.com** (sales_rep) — daily work

Hema has a real password (her own). For the QA scripts use `sales.rep.dev@pinacca.com`. For manual, use either — both work.

| Page | Action |
|------|--------|
| **Leads** | Only sees leads owned by hema (test tenancy + ownership filter). |
| **Opportunities** | Open the opp from step 3, advance through `qualifying → developing → proposing → closing`. |
| **Contacts** | Add a contact to the account. Test the lifecycle stage dropdown + role picker. |
| **Activities** | Log a call. Schedule a follow-up task. Mark the task complete. |
| **Approvals** | Sidebar entry visible (we opened this up to all roles). Tab to Business Approvals → submit a request → it goes to your manager. |
| **Digests** | Subscribe to weekly digest. |
| **Sales-leader dashboard** | Should be 403 — sales_rep doesn't have access. Confirm the UI doesn't crash. |

### 5. **exec.dev@pinacca.com** — read everything

The exec role is read-everywhere, write-nowhere. Verify nothing 500s.

| Page | Expectation |
|------|-------------|
| All list pages | Load with org-wide data (no tenant filter). |
| **Reports / Forecasts** | KPI cards, pipeline funnel, win rate chart. |
| **Sales-leader dashboard** | All widgets render. |

### 6. **pre.sales.dev** / **sales.ops.dev** — specialty roles

Both are limited-write roles. Quick smoke:

| Role | Verify |
|------|--------|
| **pre_sales** | Can read leads/opps/accounts/contacts. Cannot edit user assignments. Sales-leader dashboard → 403. |
| **sales_ops** | Can read everything. Can edit goals + assignments. Digests → org subs allowed. |

### 7. **delivery.pmo.user.dev** — delivery-side read

Delivery PMO user is a humanized version of the service actor that ships BoB snapshots. They should be able to:
- Read accounts + opportunities (to align on what's been sold).
- See the **BoB cockpit** under Reports.
- Not write to opps/leads.

### 8. **restricted.partner.dev** — restricted partner channel

This is the most heavily tenant-filtered role (Iron Rule 4 layer 3).

| Page | Expectation |
|------|-------------|
| **Leads / Opps / Accounts** | Only sees rows where their org partner-tag matches. Empty if no seed data. |
| **Users list** | 403 (restricted partners can't see the broader user directory). |
| **Sales-leader dashboard** | 403. |

### 9. **super.admin.dev** — platform pass

| Surface | Verify |
|---------|--------|
| **All orgs** | Can switch tenants. |
| **Migrations** | `/api/v1/migration` admin endpoints reachable. |
| **Telemetry** | Audit logs queryable. |
| **Settings → Users** | Can create any role except `delivery_pmo_system` (service actor). |

---

## Cross-cutting checks (do these as you go)

- **Console errors**: open DevTools on every page. A red error during normal navigation = real bug.
- **Toast errors**: any "Failed to load X" or "Something went wrong" toast = bug.
- **Filters + sorts**: every list page should have working filters. Pick one filter per page, change a value, confirm the count changes.
- **Pagination**: scroll/click to page 2 on at least one list. Confirm no duplicates.
- **Date pickers**: "Today" button works without overlapping the native calendar icon (we fixed this).
- **Custom dialogs**: confirm + prompt dialogs should look like the app, not native `localhost says...` popups.

---

## Known caveats (NOT bugs)

These show up during testing but are intentional:

1. **`localhost:8701` SMTP delivery never reaches a real inbox**.
   Mailpit catches everything locally. To see emails actually delivered,
   wire real M365 credentials (see SMTP cutover notes below).

2. **Auth dev-mock accepts any password** for users seeded without a
   `password_hash`. Production rejects.

3. **AI agent buttons** may show "queued / pending" rather than
   completing — Celery beat ticks every minute; give it 60 seconds.

4. **`global search` requires q.length >= 2**. Single-char searches
   return 422 by design.

---

## Where to start

**Start as `org.admin.dev@pinacca.com`.** This role has the broadest
permissions and lets you set up data the other roles will need. Follow
the order above; each role's data feeds the next.

If you only have time for one quick smoke:
1. Log in as **org.admin.dev**.
2. Run the **lead → MQL approve → SQL approve → convert → close-won**
   flow through the UI.
3. Switch to **hema@pinacca.com** and confirm the opportunity is
   visible + you can advance its stage.
4. Switch to **exec.dev** and confirm the closed opp lands in the
   Sales-leader dashboard.

That covers ~70% of the app's value-bearing paths.

---

## Reporting issues

When you find a bug, capture:
- Role you were logged in as
- Page URL
- Step-by-step repro
- Console error (DevTools) or toast text
- Screenshot if it's visual

The QA scripts at `scripts/qa_*.py` will tell you which side (API vs UI)
the bug lives on:
- If `qa_cross_role.py` reproduces it → API bug
- If the QA scripts are green but you see it in the browser → frontend
  bug
