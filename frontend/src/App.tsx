import { useEffect } from "react";
import { QueryClientProvider } from "@tanstack/react-query";
import { BrowserRouter, Route, Routes, Navigate, useLocation } from "react-router-dom";
import { Toaster as Sonner } from "@/components/ui/sonner";
import { TooltipProvider } from "@/components/ui/tooltip";
import { AppLayout } from "./components/layout/AppLayout";
import { RolePendingWall } from "@/components/auth/RolePendingWall";
import { queryClient } from "@/lib/queryClient";
import { AuthProvider, useAuth } from "./contexts/AuthContext";
import { useTelemetry } from "@/lib/telemetry";
import Landing from "./pages/Landing";
import ResetPassword from "./pages/ResetPassword";
import SsoComplete from "./pages/SsoComplete";
import Today from "./pages/Today";
import MissionControl from "./pages/MissionControl";
import Leads from "./pages/Leads";
import Opportunities from "./pages/Opportunities";
import Contacts from "./pages/Contacts";
import Activities from "./pages/Activities";
import Reports from "./pages/Reports";
import QuotaDashboard from "./pages/QuotaDashboard";
import RegionalDashboard from "./pages/RegionalDashboard";
import Forecasting from "./pages/Forecasting";
import AIAssistant from "./pages/AIAssistant";
import Accounts from "./pages/Accounts";
import Settings from "./pages/Settings";
import AuditLogPage from "./pages/AuditLog";
import DealDetail from "./pages/DealDetail";
import Brief from "./pages/Brief";
import Following from "./pages/Following";
import RevenueAttainment from "./pages/RevenueAttainment";
import Approvals from "./pages/Approvals";
import ManageTargets from "./pages/ManageTargets";
// Agent Ops — the AI control tower (replaces the single AI Operations page).
import AgentOpsOverview from "./pages/agent-ops/Overview";
import AgentOpsActivity from "./pages/agent-ops/Activity";
import AgentOpsAgents from "./pages/agent-ops/AgentsDirectory";
import AgentOpsAutonomous from "./pages/agent-ops/AutonomousOps";
import NotFound from "./pages/NotFound";
// Staffing division (2026-11-25) — the Staffing views of the SAME destinations.
import StaffingToday from "./pages/staffing/StaffingToday";
import StaffingLeads from "./pages/staffing/StaffingLeads";
import StaffingAccounts from "./pages/staffing/StaffingAccounts";
import StaffingContacts from "./pages/staffing/StaffingContacts";
import Requirements from "./pages/staffing/Requirements";
import { effectiveDivision, staffingCanAccess, useDivision } from "@/lib/division";
// ONE role-gate map, shared with AppLayout's sidebar filter so a visible link
// can never point at a route that redirects (see lib/roleGates.ts).
import { ROLE_GATES, needsRoleAssignment, platformAdminCanAccess } from '@/lib/roleGates';

// Route-table state (CTO-REVIEW-V1 L-6 — this comment describes reality):
// - Bulk Import / Email Digests / Email Hub / Knowledge Base are Settings
//   TABS (/settings/bulk-import etc., see the /settings/* block below) —
//   folded in 2026-07-11 so the left-nav and the in-page tab strip fully
//   agree; the four old standalone routes now just redirect there.
// - The Deal Room page was DELETED entirely (CTO-REVIEW-V1 C-7): it was a
//   third deal surface violating the one-canonical-workspace law (005 §5).
//   DealDetail (/deals/:id) is the ONE Deal Workspace.
// - Pages with no backend wiring were removed from the tree in Pass 2 and
//   remain absent: Contracts, Workflows, ProductCatalog, Coaching,
//   Territories, Campaigns, Cases, AuditTrail, DuplicateDetection,
//   Webhooks, ImportExport.

// The client itself lives in lib/queryClient so AuthContext can clear it
// on logout without importing App (which would be a cycle).

// BUG-007 — Role gates per route. Frontend mirror of the backend RBAC.
// Sales reps must NOT see AI Agents / Settings even though the backend
// already 403s — we redirect to /today (the front door, 005 §1 / C-9;
// previously /dashboard, now legacy) instead of dumping them into a
// broken page.
//
// IMPORTANT: role identifiers MUST match the backend `UserRole` enum exactly
// (src/models/user.py). Historical aliases `sales_leader` and `admin` were
// removed; use `sales_manager` and `org_admin` instead.
const ProtectedRoute = ({ children, roles }: { children: React.ReactNode; roles?: string[] }) => {
  const { isAuthenticated, isLoading, user } = useAuth();
  const location = useLocation();
  if (isLoading) {
    return (
      <div className="flex h-screen w-screen items-center justify-center bg-background">
        <div className="flex flex-col items-center gap-3 text-muted-foreground">
          <div className="h-8 w-8 animate-spin rounded-full border-2 border-primary border-t-transparent" />
          <span className="text-sm">Verifying session…</span>
        </div>
      </div>
    );
  }
  if (!isAuthenticated) return <Navigate to="/" replace />;

  // NO ROLE YET — the wall, before any other gate.
  //
  // A person provisioned from the directory holds a valid session and no
  // authority at all: the server refuses every business route with 403
  // ACCOUNT_PENDING_APPROVAL. Rendering the normal shell would give them a
  // sidebar of links that each fail, which looks like a broken product rather
  // than a deliberate state.
  //
  // This sits FIRST because it outranks every rule below it — there is no
  // point redirecting somebody to Today when Today will refuse them too.
  // Compare `platform_admin` below: that is a redirect to the one place they
  // CAN work; this is a wall precisely because there is nowhere.
  //
  // The predicate (and why it defaults to 'approved' when the field is
  // absent) lives in roleGates.ts beside the other gates, where it is tested.
  if (needsRoleAssignment(user)) {
    return <RolePendingWall />;
  }

  // A platform operator belongs to the platform organization, which holds no
  // accounts, leads or opportunities. Every business page would therefore
  // render an empty shell — technically harmless and actively confusing, since
  // "no data" and "not your job" look identical. They get ONE destination.
  //
  // This is a redirect rather than a gate entry per route because the rule is
  // the inverse of every other role's: platform_admin is allowed almost
  // nothing, so listing what it may reach is far shorter than adding it to the
  // ~40 gates it may not. The server refuses the data regardless (their org is
  // empty); this only stops the UI pretending otherwise.
  if (user?.role === 'platform_admin' && !platformAdminCanAccess(location.pathname)) {
    return <Navigate to="/settings/platform" replace />;
  }

  // STAFFING DIVISION (lib/division.ts). The Staffing StaffMind has its own, smaller
  // set of destinations; any other path lands on Today rather than rendering a
  // Services page whose every call the server refuses for a Staffing actor.
  if (effectiveDivision(user) === 'staffing' && !staffingCanAccess(location.pathname, user?.role)) {
    return <Navigate to="/today" replace />;
  }

  if (roles && roles.length > 0 && !roles.includes(user?.role ?? '')) {
    // Never a 403 wall: gated roles land on Today, the every-role front
    // door (005 §1). The sidebar already hides entries they can't use.
    return <Navigate to="/today" replace />;
  }
  return <AppLayout>{children}</AppLayout>;
};

/** Render the Staffing or the Services view of ONE destination, by the
 *  division the app is showing (lib/division.ts). Same URL, same menu entry.
 *
 *  It WAITS for the division to be known. Before the session resolves there is
 *  no user, and `effectiveDivision` answers with the default — Services. A
 *  Staffing user's Today therefore mounted the Services page for one render,
 *  which fetched `/api/v1/today`, was refused by the route partition, and put
 *  a "Permission denied" toast over a board that then loaded perfectly well.
 *
 *  Mounting the wrong page is not a flicker; it is a request. Nothing here
 *  renders until there is an answer to render from. */
const ByDivision = ({ services, staffing }: { services: React.ReactNode; staffing: React.ReactNode }) => {
  const { isStaffing, ready } = useDivision();
  if (!ready) return null;
  return <>{isStaffing ? staffing : services}</>;
};

// MISSION-005 — Today is the front door. Authenticated users hitting the
// public root go straight to their queue; the marketing Landing renders only
// for anonymous visitors. (The legacy /dashboard overview was retired in
// Enterprise Experience 1.0 Wave 3 — ADR-008; Mission Control is the
// leadership surface.)
const RootRoute = () => {
  const { isAuthenticated, isLoading } = useAuth();
  if (isLoading) {
    return (
      <div className="flex h-screen w-screen items-center justify-center bg-background">
        <div className="flex flex-col items-center gap-3 text-muted-foreground">
          <div className="h-8 w-8 animate-spin rounded-full border-2 border-primary border-t-transparent" />
          <span className="text-sm">Verifying session…</span>
        </div>
      </div>
    );
  }
  if (isAuthenticated) return <Navigate to="/today" replace />;
  return <Landing />;
};

// V&R §3.2 SC #10 — installs the telemetry tick + page-view emitter at
// the SPA root. Mounted inside AuthProvider so emissions only happen
// for authenticated sessions (the POST endpoint requires a JWT).
const TelemetryShell = () => {
  const { emitPageView } = useTelemetry();
  const { isAuthenticated } = useAuth();
  const location = useLocation();
  useEffect(() => {
    if (!isAuthenticated) return;
    // Strip leading slash + ids, e.g. "/deals/abc123" -> "deals".
    const route = location.pathname.split('/').filter(Boolean)[0] || 'root';
    emitPageView(route);
  }, [location.pathname, isAuthenticated, emitPageView]);
  return null;
};

const App = () => (
  <QueryClientProvider client={queryClient}>
    <TooltipProvider>
      <Sonner />
      <BrowserRouter>
        <AuthProvider>
          <TelemetryShell />
          <Routes>
            <Route path="/" element={<RootRoute />} />
            {/* Public reset-password landing — the destination of the email link
                issued by /auth/forgot-password. Not wrapped in ProtectedRoute. */}
            <Route path="/reset-password" element={<ResetPassword />} />
            {/* Public landing for the Entra SSO redirect — the destination of
                /auth/sso/callback. Not wrapped in ProtectedRoute: it's what
                MAKES the session, not something that requires one. */}
            <Route path="/sso/complete" element={<SsoComplete />} />
            {/* MISSION-005 — the seller's front door. Auth-only, every role. */}
            <Route path="/today" element={<ProtectedRoute><ByDivision services={<Today />} staffing={<StaffingToday />} /></ProtectedRoute>} />
            {/* MISSION-007 — the leadership surface (movement-first briefing). */}
            <Route path="/mission-control" element={<ProtectedRoute roles={ROLE_GATES['/mission-control']}><MissionControl /></ProtectedRoute>} />
            {/* Legacy /dashboard removed (Enterprise Experience 1.0 W3 / ADR-008 —
                Mission Control supersedes it). Old links fall through to NotFound;
                RootRoute + ProtectedRoute both land users on /today. */}
            {/* /pipeline merged into /opportunities (one board+list surface) —
                redirect keeps old links + the command palette working. */}
            <Route path="/pipeline" element={<Navigate to="/opportunities" replace />} />
            <Route path="/leads" element={<ProtectedRoute><ByDivision services={<Leads />} staffing={<StaffingLeads />} /></ProtectedRoute>} />
            <Route path="/requirements" element={<ProtectedRoute><ByDivision services={<Navigate to="/today" replace />} staffing={<Requirements />} /></ProtectedRoute>} />
            <Route path="/opportunities" element={<ProtectedRoute><Opportunities /></ProtectedRoute>} />
            <Route path="/deals/:id" element={<ProtectedRoute><DealDetail /></ProtectedRoute>} />
            <Route path="/contacts" element={<ProtectedRoute><ByDivision services={<Contacts />} staffing={<StaffingContacts />} /></ProtectedRoute>} />
            <Route path="/accounts" element={<ProtectedRoute><ByDivision services={<Accounts />} staffing={<StaffingAccounts />} /></ProtectedRoute>} />
            {/* A record's brief. Ungated by role: the record's own service is the
                gate on the server (404 for anyone who cannot open the record, and
                for every org while company research is switched off). */}
            <Route path="/brief/:kind/:id" element={<ProtectedRoute><Brief /></ProtectedRoute>} />
            <Route path="/activities" element={<ProtectedRoute><Activities /></ProtectedRoute>} />
            {/* Revenue Attainment (renamed from Book of Business, Step 1 2026-07-12).
                Same component; old /book-of-business path redirects for backward compat. */}
            <Route path="/revenue-attainment" element={<ProtectedRoute roles={ROLE_GATES['/revenue-attainment']}><RevenueAttainment /></ProtectedRoute>} />
            <Route path="/revenue-attainment/targets" element={<ProtectedRoute roles={ROLE_GATES['/revenue-attainment/targets']}><ManageTargets /></ProtectedRoute>} />
            <Route path="/book-of-business" element={<Navigate to="/revenue-attainment" replace />} />
            <Route path="/reports" element={<ProtectedRoute roles={ROLE_GATES['/reports']}><Reports /></ProtectedRoute>} />
            <Route path="/reports/quota" element={<ProtectedRoute roles={ROLE_GATES['/reports']}><QuotaDashboard /></ProtectedRoute>} />
            <Route path="/reports/regional" element={<ProtectedRoute roles={ROLE_GATES['/reports']}><RegionalDashboard /></ProtectedRoute>} />
            {/* 2026-07-11 — folded into Settings tabs (see the /settings/*
                block below); these four redirect old bookmarks/links to
                their new home so nothing that was ever shared breaks. */}
            <Route path="/bulk-import" element={<Navigate to="/settings/bulk-import" replace />} />
            <Route path="/digests" element={<Navigate to="/settings/email-digests" replace />} />
            <Route path="/knowledge-base" element={<Navigate to="/settings/knowledge-base" replace />} />
            <Route path="/email-hub" element={<Navigate to="/settings/email-hub" replace />} />
            <Route path="/forecasting" element={<ProtectedRoute roles={ROLE_GATES['/forecasting']}><Forecasting /></ProtectedRoute>} />
            <Route path="/ai-assistant" element={<ProtectedRoute><AIAssistant /></ProtectedRoute>} />
            {/* Following — companies and people watched for news. Ungated by role:
                every research route 404s while the org has research off, and the
                Spend tab inside is offered to leadership only. */}
            <Route path="/following" element={<ProtectedRoute><Following /></ProtectedRoute>} />
            {/* Agent Ops — the AI control tower. /ai-agents (the old single
                "AI Operations" page) now redirects to the section overview. */}
            <Route path="/ai-agents" element={<Navigate to="/agent-ops" replace />} />
            <Route path="/agent-ops" element={<ProtectedRoute roles={ROLE_GATES['/agent-ops']}><AgentOpsOverview /></ProtectedRoute>} />
            <Route path="/agent-ops/activity" element={<ProtectedRoute roles={ROLE_GATES['/agent-ops/activity']}><AgentOpsActivity /></ProtectedRoute>} />
            <Route path="/agent-ops/agents" element={<ProtectedRoute roles={ROLE_GATES['/agent-ops/agents']}><AgentOpsAgents /></ProtectedRoute>} />
            {/* Network / Process-Flow / Impact were experimental telemetry
                views — decorative, not operational (out of nav since the
                V1 polish). Deleted 2026-07-12; stale bookmarks redirect to
                the AgentOps overview rather than 404. */}
            <Route path="/agent-ops/network" element={<Navigate to="/agent-ops" replace />} />
            <Route path="/agent-ops/flow" element={<Navigate to="/agent-ops" replace />} />
            <Route path="/agent-ops/impact" element={<Navigate to="/agent-ops" replace />} />
            <Route path="/agent-ops/autonomous" element={<ProtectedRoute roles={ROLE_GATES['/agent-ops/autonomous']}><AgentOpsAutonomous /></ProtectedRoute>} />
            <Route path="/approvals" element={<ProtectedRoute roles={ROLE_GATES['/approvals']}><Approvals /></ProtectedRoute>} />
            {/*
              System Settings — each tab gets its own URL so the sidebar can deep-link to it.
              All four sub-routes share the same Settings component; the component reads
              location.pathname to decide which tab is active. Each sub-route uses its OWN
              per-path gate so a sales_manager can reach /settings/pairings without being
              bounced to /dashboard by ProtectedRoute. Fine-grained per-tab visibility is
              still enforced inside Settings (USER_ADMIN_ROLES etc.) for defence in depth.
            */}
            <Route path="/settings" element={<ProtectedRoute roles={ROLE_GATES['/settings']}><Settings /></ProtectedRoute>} />
            <Route path="/settings/users" element={<ProtectedRoute roles={ROLE_GATES['/settings/users']}><Settings /></ProtectedRoute>} />
            <Route path="/settings/pairings" element={<ProtectedRoute roles={ROLE_GATES['/settings/pairings']}><Settings /></ProtectedRoute>} />
            <Route path="/settings/bob-upload" element={<ProtectedRoute roles={ROLE_GATES['/settings/bob-upload']}><Settings /></ProtectedRoute>} />
            <Route path="/settings/lead-statuses" element={<ProtectedRoute roles={ROLE_GATES['/settings/lead-statuses']}><Settings /></ProtectedRoute>} />
            <Route path="/settings/ai-models" element={<ProtectedRoute roles={ROLE_GATES['/settings/ai-models']}><Settings /></ProtectedRoute>} />
            <Route path="/settings/lead-sources" element={<ProtectedRoute roles={ROLE_GATES['/settings/lead-sources']}><Settings /></ProtectedRoute>} />
            <Route path="/settings/regions" element={<ProtectedRoute roles={ROLE_GATES['/settings/regions']}><Settings /></ProtectedRoute>} />
            <Route path="/settings/service-offerings" element={<ProtectedRoute roles={ROLE_GATES['/settings/service-offerings']}><Settings /></ProtectedRoute>} />
            <Route path="/settings/bulk-import" element={<ProtectedRoute roles={ROLE_GATES['/settings/bulk-import']}><Settings /></ProtectedRoute>} />
            <Route path="/settings/d365-migration" element={<ProtectedRoute roles={ROLE_GATES['/settings/d365-migration']}><Settings /></ProtectedRoute>} />
            <Route path="/settings/email-integration" element={<ProtectedRoute roles={ROLE_GATES['/settings/email-integration']}><Settings /></ProtectedRoute>} />
            <Route path="/settings/email-digests" element={<ProtectedRoute roles={ROLE_GATES['/settings/email-digests']}><Settings /></ProtectedRoute>} />
            <Route path="/settings/email-hub" element={<ProtectedRoute roles={ROLE_GATES['/settings/email-hub']}><Settings /></ProtectedRoute>} />
            <Route path="/settings/deleted-records" element={<ProtectedRoute roles={ROLE_GATES['/settings/deleted-records']}><Settings /></ProtectedRoute>} />
            <Route path="/audit-log" element={<ProtectedRoute roles={ROLE_GATES['/audit-log']}><AuditLogPage /></ProtectedRoute>} />
            <Route path="/settings/knowledge-base" element={<ProtectedRoute roles={ROLE_GATES['/settings/knowledge-base']}><Settings /></ProtectedRoute>} />
            <Route path="/settings/platform" element={<ProtectedRoute roles={ROLE_GATES['/settings/platform']}><Settings /></ProtectedRoute>} />
            <Route path="/settings/staffing-benchmarks" element={<ProtectedRoute roles={ROLE_GATES['/settings/staffing-benchmarks']}><Settings /></ProtectedRoute>} />
            <Route path="*" element={<NotFound />} />
          </Routes>
        </AuthProvider>
      </BrowserRouter>
    </TooltipProvider>
  </QueryClientProvider>
);

export default App;
