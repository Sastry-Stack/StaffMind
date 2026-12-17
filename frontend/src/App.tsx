import { Suspense, lazy, useEffect } from "react";
import { QueryClientProvider } from "@tanstack/react-query";
import { BrowserRouter, Route, Routes, Navigate, useLocation } from "react-router-dom";
import { Toaster as Sonner } from "@/components/ui/sonner";
import { TooltipProvider } from "@/components/ui/tooltip";
import { AppLayout } from "./components/layout/AppLayout";
import { PageLoader } from "./components/layout/PageLoader";
import { RolePendingWall } from "@/components/auth/RolePendingWall";
import { queryClient } from "@/lib/queryClient";
import { AuthProvider, useAuth } from "./contexts/AuthContext";
import { useTelemetry } from "@/lib/telemetry";
const Landing = lazy(() => import("./pages/Landing"));
const ResetPassword = lazy(() => import("./pages/ResetPassword"));
const SsoComplete = lazy(() => import("./pages/SsoComplete"));
const Today = lazy(() => import("./pages/Today"));
const MissionControl = lazy(() => import("./pages/MissionControl"));
const Leads = lazy(() => import("./pages/Leads"));
const Opportunities = lazy(() => import("./pages/Opportunities"));
const Contacts = lazy(() => import("./pages/Contacts"));
const Activities = lazy(() => import("./pages/Activities"));
const Reports = lazy(() => import("./pages/Reports"));
const QuotaDashboard = lazy(() => import("./pages/QuotaDashboard"));
const RegionalDashboard = lazy(() => import("./pages/RegionalDashboard"));
const Forecasting = lazy(() => import("./pages/Forecasting"));
const AIAssistant = lazy(() => import("./pages/AIAssistant"));
const Accounts = lazy(() => import("./pages/Accounts"));
const Settings = lazy(() => import("./pages/Settings"));
const AuditLogPage = lazy(() => import("./pages/AuditLog"));
const DealDetail = lazy(() => import("./pages/DealDetail"));
const Brief = lazy(() => import("./pages/Brief"));
const Following = lazy(() => import("./pages/Following"));
const RevenueAttainment = lazy(() => import("./pages/RevenueAttainment"));
const Approvals = lazy(() => import("./pages/Approvals"));
const ManageTargets = lazy(() => import("./pages/ManageTargets"));
const AgentOpsOverview = lazy(() => import("./pages/agent-ops/Overview"));
const AgentOpsActivity = lazy(() => import("./pages/agent-ops/Activity"));
const AgentOpsAgents = lazy(() => import("./pages/agent-ops/AgentsDirectory"));
const AgentOpsAutonomous = lazy(() => import("./pages/agent-ops/AutonomousOps"));
const NotFound = lazy(() => import("./pages/NotFound"));
const StaffingToday = lazy(() => import("./pages/staffing/StaffingToday"));
const StaffingLeads = lazy(() => import("./pages/staffing/StaffingLeads"));
const StaffingAccounts = lazy(() => import("./pages/staffing/StaffingAccounts"));
const StaffingContacts = lazy(() => import("./pages/staffing/StaffingContacts"));
const Requirements = lazy(() => import("./pages/staffing/Requirements"));
import { effectiveDivision, staffingCanAccess, useDivision } from "@/lib/division";
import { ROLE_GATES, needsRoleAssignment, platformAdminCanAccess } from '@/lib/roleGates';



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

  if (needsRoleAssignment(user)) {
    return <RolePendingWall />;
  }

  if (user?.role === 'platform_admin' && !platformAdminCanAccess(location.pathname)) {
    return <Navigate to="/settings/platform" replace />;
  }

  if (effectiveDivision(user) === 'staffing' && !staffingCanAccess(location.pathname, user?.role)) {
    return <Navigate to="/today" replace />;
  }

  if (roles && roles.length > 0 && !roles.includes(user?.role ?? '')) {
    return <Navigate to="/today" replace />;
  }
  return <AppLayout>{children}</AppLayout>;
};

const ByDivision = ({ services, staffing }: { services: React.ReactNode; staffing: React.ReactNode }) => {
  const { isStaffing, ready } = useDivision();
  if (!ready) return null;
  return <>{isStaffing ? staffing : services}</>;
};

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

const TelemetryShell = () => {
  const { emitPageView } = useTelemetry();
  const { isAuthenticated } = useAuth();
  const location = useLocation();
  useEffect(() => {
    if (!isAuthenticated) return;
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
          <Suspense fallback={<PageLoader fullscreen />}>
          <Routes>
            <Route path="/" element={<RootRoute />} />
            <Route path="/reset-password" element={<ResetPassword />} />
            <Route path="/sso/complete" element={<SsoComplete />} />
            <Route path="/today" element={<ProtectedRoute><ByDivision services={<Today />} staffing={<StaffingToday />} /></ProtectedRoute>} />
            <Route path="/mission-control" element={<ProtectedRoute roles={ROLE_GATES['/mission-control']}><MissionControl /></ProtectedRoute>} />
            <Route path="/pipeline" element={<Navigate to="/opportunities" replace />} />
            <Route path="/leads" element={<ProtectedRoute><ByDivision services={<Leads />} staffing={<StaffingLeads />} /></ProtectedRoute>} />
            <Route path="/requirements" element={<ProtectedRoute><ByDivision services={<Navigate to="/today" replace />} staffing={<Requirements />} /></ProtectedRoute>} />
            <Route path="/opportunities" element={<ProtectedRoute><Opportunities /></ProtectedRoute>} />
            <Route path="/deals/:id" element={<ProtectedRoute><DealDetail /></ProtectedRoute>} />
            <Route path="/contacts" element={<ProtectedRoute><ByDivision services={<Contacts />} staffing={<StaffingContacts />} /></ProtectedRoute>} />
            <Route path="/accounts" element={<ProtectedRoute><ByDivision services={<Accounts />} staffing={<StaffingAccounts />} /></ProtectedRoute>} />
            <Route path="/brief/:kind/:id" element={<ProtectedRoute><Brief /></ProtectedRoute>} />
            <Route path="/activities" element={<ProtectedRoute><Activities /></ProtectedRoute>} />
            <Route path="/revenue-attainment" element={<ProtectedRoute roles={ROLE_GATES['/revenue-attainment']}><RevenueAttainment /></ProtectedRoute>} />
            <Route path="/revenue-attainment/targets" element={<ProtectedRoute roles={ROLE_GATES['/revenue-attainment/targets']}><ManageTargets /></ProtectedRoute>} />
            <Route path="/book-of-business" element={<Navigate to="/revenue-attainment" replace />} />
            <Route path="/reports" element={<ProtectedRoute roles={ROLE_GATES['/reports']}><Reports /></ProtectedRoute>} />
            <Route path="/reports/quota" element={<ProtectedRoute roles={ROLE_GATES['/reports']}><QuotaDashboard /></ProtectedRoute>} />
            <Route path="/reports/regional" element={<ProtectedRoute roles={ROLE_GATES['/reports']}><RegionalDashboard /></ProtectedRoute>} />
            <Route path="/bulk-import" element={<Navigate to="/settings/bulk-import" replace />} />
            <Route path="/digests" element={<Navigate to="/settings/email-digests" replace />} />
            <Route path="/knowledge-base" element={<Navigate to="/settings/knowledge-base" replace />} />
            <Route path="/email-hub" element={<Navigate to="/settings/email-hub" replace />} />
            <Route path="/forecasting" element={<ProtectedRoute roles={ROLE_GATES['/forecasting']}><Forecasting /></ProtectedRoute>} />
            <Route path="/ai-assistant" element={<ProtectedRoute><AIAssistant /></ProtectedRoute>} />
            <Route path="/following" element={<ProtectedRoute><Following /></ProtectedRoute>} />
            <Route path="/ai-agents" element={<Navigate to="/agent-ops" replace />} />
            <Route path="/agent-ops" element={<ProtectedRoute roles={ROLE_GATES['/agent-ops']}><AgentOpsOverview /></ProtectedRoute>} />
            <Route path="/agent-ops/activity" element={<ProtectedRoute roles={ROLE_GATES['/agent-ops/activity']}><AgentOpsActivity /></ProtectedRoute>} />
            <Route path="/agent-ops/agents" element={<ProtectedRoute roles={ROLE_GATES['/agent-ops/agents']}><AgentOpsAgents /></ProtectedRoute>} />
            <Route path="/agent-ops/network" element={<Navigate to="/agent-ops" replace />} />
            <Route path="/agent-ops/flow" element={<Navigate to="/agent-ops" replace />} />
            <Route path="/agent-ops/impact" element={<Navigate to="/agent-ops" replace />} />
            <Route path="/agent-ops/autonomous" element={<ProtectedRoute roles={ROLE_GATES['/agent-ops/autonomous']}><AgentOpsAutonomous /></ProtectedRoute>} />
            <Route path="/approvals" element={<ProtectedRoute roles={ROLE_GATES['/approvals']}><Approvals /></ProtectedRoute>} />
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
          </Suspense>
        </AuthProvider>
      </BrowserRouter>
    </TooltipProvider>
  </QueryClientProvider>
);

export default App;
