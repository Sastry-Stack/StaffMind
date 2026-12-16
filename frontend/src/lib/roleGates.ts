/**
 * ROLE GATES — the ONE map of route path -> roles allowed to open it.
 *
 * Consumed by BOTH:
 *   * `App.tsx` — ProtectedRoute, which redirects a disallowed role to /today.
 *   * `AppLayout.tsx` — the sidebar filter, which hides entries a role cannot
 *     open so a click never bounces (its own comment: "BUG-007").
 *
 * WHY IT LIVES HERE. Until 2026-08-13 each file kept its own copy, with App.tsx
 * carrying the instruction "Mirror these in AppLayout.tsx so the sidebar item
 * visibility matches the route gate". Hand-mirroring drifted, exactly as it
 * always does, and the drift was invisible because both files looked complete:
 *
 *   * `/settings/email-integration`, `/settings/d365-migration` and
 *     `/revenue-attainment/targets` were route-gated but ABSENT from the
 *     sidebar's copy. `canAccess` treats an unlisted path as allowed, so the
 *     link rendered for every role and clicking it redirected to /today — the
 *     precise failure the sidebar filter exists to prevent. A Sales Manager
 *     reported it on Email Integration.
 *   * `/settings/deleted-records` was in the sidebar's copy but NOT App.tsx's,
 *     so `ROLE_GATES['/settings/deleted-records']` was `undefined` and the route
 *     rendered with NO role gate at all. The sidebar hid it; the URL did not.
 *     The recycle bin's own API remains role-gated server-side, but an ungated
 *     admin route is not something to leave standing.
 *
 * One map cannot disagree with itself. Add a gated route -> add the key here,
 * and the sidebar follows for free.
 *
 * Role identifiers MUST match the backend `UserRole` enum exactly
 * (src/models/user.py). The historical aliases `sales_leader` and `admin` are
 * gone; use `sales_manager` and `org_admin`.
 *
 * These gates are UX, never security: they keep a role out of a page that would
 * only 403 or render empty. Every endpoint re-checks authority server-side.
 */

/**
 * Has this person been given a role yet?
 *
 * A user provisioned from the directory holds a valid session and no authority
 * at all — the server answers 403 ACCOUNT_PENDING_APPROVAL on every business
 * route. `ProtectedRoute` checks this FIRST, ahead of the platform-admin
 * redirect and every per-route gate, because those all send somebody
 * "somewhere they can work" and for this person there is nowhere: the
 * destination would refuse them too.
 *
 * FAILS OPEN BY DESIGN. An absent field reads as approved, so a frontend
 * deployed against a backend that predates the field cannot wall out a
 * legitimate user. That is the right default HERE and only here, because this
 * is UX and not a control (see the header above): the server refuses the data
 * either way, so the cost of guessing wrong is a wall that should not be
 * drawn, not data that should not be served.
 */
export const needsRoleAssignment = (
  user: { approval_status?: string } | null | undefined,
): boolean => (user?.approval_status ?? 'approved') !== 'approved';

/**
 * Mirrors the backend `_REPORT_VIEWER_ROLES` (routers/reports.py) plus the
 * agent-cockpit `_VIEWER_ROLES` — leadership / ops / admin. Routes backed by
 * those endpoints send everyone else to /today rather than to a wall.
 */
export const REPORT_VIEWER = [
  'sales_manager', 'sales_ops', 'marketing_lead', 'exec', 'org_admin',
  'super_admin', 'delivery_pmo_user',
];

/**
 * Roles that may reach Bulk Import — the nav item, the route, AND the Settings
 * tab that renders the panel.
 *
 * Mirrors the server: `_IMPORT_ROLES` in `src/services/bulk_import_service.py`
 * puts lead import on every lead-writing role and keeps account / contact /
 * opportunity import admin-only. So everyone here can reach the page; what they
 * may actually upload is still decided server-side, and the page only offers the
 * entity types their role permits.
 *
 * Widened 2026-08-20 ("give rights to the uploaded person, not strict to
 * admin"). It is safe to widen because the DATA is scoped, not just the screen:
 * `list_jobs` returns your own uploads unless you are an admin, and review /
 * commit refuse a job you did not upload — so a rep opening this page sees their
 * own import history rather than an admin surface.
 *
 * `delivery_pmo_system` is deliberately absent: it is a machine actor for the
 * nightly feed and never signs in, so a UI gate for it would be noise.
 *
 * `pre_sales` added 2026-11-17. It may write contacts, and the import gate
 * became the create gate per entity on that date, so it may import them — and
 * a role that may import something must be able to reach the page that holds
 * its history. Leaving it out would have rebuilt in miniature the exact split
 * this list was widened to close: a modal that imports, and a page that
 * bounces you to Today when you go looking for the result.
 */
export const IMPORT_ROLES: string[] = [
  'org_admin', 'super_admin', 'sales_ops', 'sales_manager', 'exec',
  'marketing_lead', 'sales_rep', 'restricted_partner', 'pre_sales',
];

/**
 * Roles that see what company research cost: the Following page's Spend tab
 * and its spent columns. Mirrors the backend `MONEY_ROLES`
 * (`LEADERSHIP_ROLES | {"sales_manager"}` in
 * `src/services/research_ledger_service.py`), minus the webhook-only
 * `delivery_pmo_system`, which never drives a browser. The server is the
 * gate (a rep's ledger read is a 403 with a reason); this only keeps the tab
 * from being offered to someone it would refuse. Held to the backend by
 * `tests/test_frontend_role_mirror.py`.
 */
export const RESEARCH_SPEND_ROLES: string[] = [
  'sales_manager', 'sales_ops', 'marketing_lead', 'exec', 'org_admin',
  'super_admin', 'delivery_pmo_user',
  // Talent Solutions' leadership (research is open to Staffing first).
  'staffing_head',
];

/**
 * Everything a PLATFORM OPERATOR may reach.
 *
 * The rule for this role is the inverse of every other one. `canAccess` treats
 * a path absent from ROLE_GATES as OPEN — which is right for ordinary roles
 * (genuinely ungated destinations stay reachable) and exactly wrong here: a
 * platform operator would see Leads, Opportunities, Accounts and the rest,
 * every one of which renders an empty page because their organization holds no
 * business data. "Nothing here" and "not your job" would look identical.
 *
 * So platform_admin is allow-listed rather than gated. Listing the one thing
 * it MAY reach is shorter and far harder to get wrong than adding it to the
 * ~40 gates it may not, and a destination added next year is invisible to it
 * by default instead of visible by accident.
 *
 * NOTE the absence of a bare '/settings'. Including it granted EVERY settings
 * tab by prefix — Lead Sources, AI Models, Regions, Email Hub — because the
 * match is `startsWith`. Caught by a test, and the reason each entry here must
 * be a LEAF rather than a section.
 *
 * '/settings/users' is absent for a different reason: that page administers
 * the CALLER's own organization, which for an operator is the platform org.
 * It would show them a page that looks like the answer to "reset a customer's
 * locked-out admin" and is not. That capability belongs on the platform API,
 * where it can name which tenant it acts on, and it is not built yet.
 */
export const PLATFORM_ADMIN_PATHS: string[] = [
  '/settings/platform',
];

/** True when `path` is reachable by a platform operator. */
export const platformAdminCanAccess = (path: string): boolean =>
  PLATFORM_ADMIN_PATHS.some((p) => path === p || path.startsWith(`${p}/`));

export const ROLE_GATES: Record<string, string[]> = {
  // MISSION-007 — the leadership surface. Mirrors the backend's _MODE_BY_ROLE
  // (services/mission_control_service.py): exactly these five get a mode,
  // everyone else 403s server-side and is redirected before hitting that wall.
  '/mission-control': ['sales_manager', 'sales_ops', 'exec', 'org_admin', 'super_admin'],

  '/reports': REPORT_VIEWER,
  // Keyed explicitly rather than leaning on the '/reports' entry: the sidebar
  // filter looks paths up EXACTLY, so children that were only covered by their
  // parent's gate in App.tsx were unlisted for the sidebar.
  '/reports/quota': REPORT_VIEWER,
  '/reports/regional': REPORT_VIEWER,

  // Decision-of-Record Step 1 (2026-07-12): the BoB cockpit is renamed Revenue
  // Attainment. New canonical path; /book-of-business redirects here.
  '/revenue-attainment': REPORT_VIEWER,
  // Target administration — its own page, gated to target managers (moved off
  // the Revenue Attainment dashboard, 2026-07-12).
  '/revenue-attainment/targets': ['sales_manager', 'exec', 'org_admin', 'super_admin'],
  '/book-of-business': REPORT_VIEWER,
  '/forecasting': REPORT_VIEWER,

  // '/ai-assistant' is deliberately NOT gated (F-04 inversion fix, MISSION-003):
  // Ask StaffMind is self-scoped server-side and available to every authenticated
  // user — reps most of all (005 §1: "everyone").

  '/approvals': [
    'sales_rep', 'pre_sales', 'marketing_lead', 'sales_ops', 'sales_manager',
    'org_admin', 'super_admin', 'exec', 'delivery_pmo_user',
  ],

  '/ai-agents': ['org_admin', 'super_admin', 'exec'],
  // Agent Ops — the AI control tower. Parent and every child carry the same
  // gate. Reps land on /today; /ai-agents redirects to /agent-ops.
  '/agent-ops':            ['org_admin', 'super_admin', 'exec'],
  '/agent-ops/activity':   ['org_admin', 'super_admin', 'exec'],
  '/agent-ops/agents':     ['org_admin', 'super_admin', 'exec'],
  '/agent-ops/autonomous': ['org_admin', 'super_admin', 'exec'],

  // Settings is split per sub-path so a sales_manager — who can legitimately
  // reach Sales Pairings — is not redirected to /today when they click it.
  '/settings':               ['org_admin', 'super_admin'],
  '/settings/users':         ['org_admin', 'super_admin'],
  '/settings/pairings':      ['sales_manager', 'org_admin', 'super_admin'],
  // AE ramp benchmarks (0113) — Talent Solutions; the Head of Operations sets
  // them, matching StaffingRampService.save_benchmarks.
  '/settings/staffing-benchmarks': ['staffing_head', 'org_admin', 'super_admin'],
  // delivery_pmo_user is the human PMO operator who runs BoB uploads;
  // delivery_pmo_system is the machine actor for the nightly feed and never
  // reaches the UI (auth.py blocks its login).
  '/settings/bob-upload':    ['org_admin', 'super_admin', 'delivery_pmo_user', 'delivery_pmo_system'],
  // Catalog write authority is org_admin/super_admin server-side; the gate
  // matches so delivery_pmo_user is not routed to a tab whose every mutation
  // 403s.
  '/settings/lead-statuses':     ['org_admin', 'super_admin'],
  '/settings/lead-sources':      ['org_admin', 'super_admin'],
  '/settings/ai-models':         ['org_admin', 'super_admin'],
  '/settings/regions':           ['org_admin', 'super_admin'],
  '/settings/service-offerings': ['org_admin', 'super_admin'],
  // WIDENED 2026-08-20 — see IMPORT_ROLES above for why, and note that the
  // SAME constant gates the nav item, this route, and the Settings TAB. A
  // per-layer copy is how the original bug survived: the route said yes and
  // the tab said no, so the page loaded with the import panel absent.
  '/settings/bulk-import':       IMPORT_ROLES,
  // D365 Migration — mirrors the server's _MIGRATION_ROLES (sales_ops runs
  // migrations; admins oversee). Server re-checks every call.
  '/settings/d365-migration':    ['sales_ops', 'org_admin', 'super_admin'],
  '/settings/email-integration': ['org_admin', 'super_admin'],
  '/settings/email-digests':     ['org_admin', 'super_admin'],
  '/settings/email-hub':         ['org_admin', 'super_admin'],
  '/settings/knowledge-base':    ['org_admin', 'super_admin'],
  // The recycle bin. Present in the sidebar's old copy but absent from
  // App.tsx's, which left its route with `roles={undefined}` — no gate at all.
  '/settings/deleted-records':   ['org_admin', 'super_admin'],
  // Platform control plane. A ROUTE gate can only see the role, and platform
  // authority is role AND membership of the org carrying `is_platform` — a
  // fact only the server knows. So this is the coarse first layer: it keeps
  // everyone below super_admin out of the URL entirely, while the TAB is gated
  // on the server-computed `is_platform_admin` and every endpoint behind it
  // re-checks. A customer's own super_admin who types the URL reaches a
  // Settings page with no Platform tab on it, and gets 403 from the API if
  // they go further.
  '/settings/platform':          ['platform_admin'],
  // Its own top-level destination, above Settings (2026-08-25). Cross-record
  // browsing is a different privilege from a record's OWN history, which rides
  // that record's visibility.
  '/audit-log':                  ['org_admin', 'super_admin'],
};
