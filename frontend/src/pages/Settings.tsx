import { useEffect, useMemo, useState } from 'react';
import { useLocation, useNavigate } from 'react-router-dom';
import { useQueryClient } from '@tanstack/react-query';
import { motion } from 'framer-motion';
import {
  Plus, Save, Settings as SettingsIcon, UserCog, Upload,
  Search, Users as UsersIcon, UserCheck, UserX, ShieldCheck,
  Pencil, Trash2, ShieldAlert, CheckCircle2, Loader2,
  // Profile-field icons — same set used in the public Register form so the
  // admin Add/Edit dialog feels identical.
  User, Mail, IdCard, Phone, Building, Briefcase, MapPin, Lock,
} from 'lucide-react';
import { toast } from 'sonner';
import { FieldError } from '@/components/shared/FieldError';
import { INVALID_FIELD, useFieldGuard } from '@/lib/forms/useFieldGuard';
import { RegionPicker } from '@/components/pickers';
import type { EntityOption } from '@/components/pickers';
import { MultiSelectField } from '@/components/shared/MultiSelectField';
import { RegionQuickCreateModal } from '@/components/shared/RegionQuickCreateModal';
import { cn } from '@/lib/utils';
import { Tabs, TabsContent, TabsCount, TabsList, TabsTrigger } from '@/components/ui/tabs';
import { PlatformOrgsPanel } from '@/components/settings/PlatformOrgsPanel';
import { AiModelsPanel } from '@/components/settings/AiModelsPanel';
import { D365MigrationTab } from '@/components/settings/D365MigrationTab';
import { EmailIntegrationTab } from '@/components/settings/EmailIntegrationTab';
import { DeletedRecordsPanel } from '@/components/settings/DeletedRecordsPanel';
import { StaffingBenchmarksPanel } from '@/components/settings/StaffingBenchmarksPanel';
import { USER_ROLE_LABEL, isManagerPlus, isStaffingManager } from '@/lib/roles';
import { MetricCard, PageHeader } from '@/components/enterprise';
import { TimezonePicker } from '@/components/settings/TimezonePicker';
import { Dialog, DialogContent, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog';
import { ConfirmDialog } from '@/components/ui/ConfirmDialog';
import { Button } from '@/components/ui/button';
import { Badge } from '@/components/ui/badge';
import { Card, CardContent } from '@/components/ui/card';
import { Input } from '@/components/ui/input';
import {
  Select, SelectTrigger, SelectValue, SelectContent, SelectItem,
} from '@/components/ui/select';
import { Avatar, AvatarFallback } from '@/components/ui/avatar';
import {
  HoverCard, HoverCardContent, HoverCardTrigger,
} from '@/components/ui/hover-card';
import { useAuth } from '@/contexts/AuthContext';
import { useRemoteData } from '@/lib/api/useRemoteData';
import { ORG_SETTINGS_KEY, useOrgSettings } from '@/lib/useOrgSettings';
import { Switch } from '@/components/ui/switch';
import { RemoteBoundary } from '@/lib/api/RemoteBoundary';
import {
  AdminBob as AdminBobApi,
  LeadSources as LeadSourcesApi,
  LeadStatuses as LeadStatusesApi,
  LeadSubChannels as LeadSubChannelsApi,
  OrgSettings as OrgSettingsApi,
  Regions as RegionsApi,
  SalesPairings as SalesPairingsApi,
  ServiceOfferings as ServiceOfferingsApi,
  Users as UsersApi,
  type BobCsvUploadResponse,
  type HandoffResponse,
  type OrgSettingsRow,
  type LeadSourceRow,
  type LeadStatusDisplayRow,
  type LeadSubChannelRow,
  type RegionRow,
  type SalesPairingResponse,
  type ServiceOfferingRow,
  type UserCreateBody,
  type UserDetail,
  type UserDirectoryItem,
  type UserUpdateBody,
  type RemoteRecord,
} from '@/lib/api/endpoints';
import { formatApiError } from '@/lib/api/formatError';
import { REGION_CURRENCY_OPTIONS, formatCurrencyOption, isRegionCurrency } from '@/lib/currencies';
import { IMPORT_ROLES } from '@/lib/roleGates';
import { DIVISION_LABEL, useDivision } from '@/lib/division';
import { BulkImportPanel } from './BulkImport';
import { EmailDigestsPanel } from './Digests';
import { EmailHubPanel } from './EmailHub';
import { KnowledgeBasePanel } from './KnowledgeBase';

// Roles allowed to see the Sales Pairings tab. Backend write-roles are
// sales_manager / org_admin / super_admin. Role identifiers MUST match the
// backend `UserRole` enum (src/models/user.py) -- historical aliases
// `sales_leader` / `admin` were removed.
const PAIRING_ROLES = new Set([
  'sales_manager',
  'org_admin',
  'super_admin',
]);

// V&R § 3.2 SC #9 -- hand-off button is shown to sales-leadership roles.
// Backend enforces the same gate inside HandoffService.transfer_all_ownership.
const HANDOFF_ROLES = new Set([
  'sales_manager',
  'org_admin',
  'super_admin',
]);

// V&R FR-T-04 -- BoB CSV upload role set.
// delivery_pmo_user is the human PMO operator; delivery_pmo_system is the
// machine actor for the nightly Delivery PMO → StaffMind ingest (Iron Rule 3
// fallback). Org admin + super admin retain access as a safety net.
const BOB_UPLOAD_ROLES = new Set([
  'org_admin',
  'super_admin',
  'delivery_pmo_user',
  'delivery_pmo_system',
]);

// Settings → Org Settings tab -- org-wide config (fiscal year, dedup
// thresholds, down-size approval threshold, etc.). Same gate as the
// /settings root route in App.tsx ROLE_GATES. Without this, the tab
// renders for everyone and clicking it routes to /settings which the
// router denies → ProtectedRoute redirects to /dashboard.
const ORG_SETTINGS_ROLES = new Set([
  'org_admin',
  'super_admin',
]);

// Settings -> Users admin tab -- only org_admin / super_admin may manage users.
const USER_ADMIN_ROLES = new Set([
  'org_admin',
  'super_admin',
]);

// Settings -> Bulk Import / Email Digests / Email Hub / Knowledge Base tabs
// (2026-07-11 nav-consistency fix — these were four separately-routed pages
// the left-nav listed as siblings of the tabbed Settings screens, but which
// never showed up as tabs. Folded in here so left-nav and tab strip fully
// agree; each keeps its PRE-EXISTING effective access level exactly (same
// role set the old standalone route + AppLayout.tsx nav gate already used —
// this is a structural consolidation, not a new access decision).
const ADMIN_TAB_ROLES = new Set([
  'org_admin',
  'super_admin',
]);

// D365 Migration tab — gate mirrors the server's _MIGRATION_ROLES exactly
// (src/routers/migration.py): sales_ops runs migrations, admins oversee.
const MIGRATION_TAB_ROLES = new Set([
  'sales_ops',
  'org_admin',
  'super_admin',
]);

// Phase 1 thin-slice -- Lead Statuses tab. Same admin gate as Users; writes
// are double-checked server-side in src/routers/lead_statuses_display.py.
// delivery_pmo_user is granted access since the BoB upload they own keys
// off these display values.
// Catalog admin gates MUST equal the server's write roles (org_admin/super_admin
// in lead_statuses_display.py / lead_sources.py / regions.py / service_offerings.py).
// `delivery_pmo_user` was previously listed here but the server refuses its writes,
// so the tab loaded with editable rows whose every Save/Add/Delete 403'd — a dead
// control. Gate = write-authority, so the UI never promises what the API denies.
const LEAD_STATUS_ADMIN_ROLES = new Set([
  'org_admin',
  'super_admin',
]);

// Phase 1 slice 2 -- Lead Sources tab. Same admin gate as statuses.
// Writes double-checked server-side in src/routers/lead_sources.py.
const LEAD_SOURCE_ADMIN_ROLES = new Set([
  'org_admin',
  'super_admin',
]);

// Regions admin gate — same role set. Writes are guarded server-side in
// src/routers/regions.py and additionally protected by a referential-
// integrity check (in-use accounts / leads / opps / users block delete).
const REGION_ADMIN_ROLES = new Set([
  'org_admin',
  'super_admin',
]);

// Service offerings admin gate — same admin role set. Writes are guarded
// server-side in src/routers/service_offerings.py and protected by an
// in-use check (blocks delete while any opportunity references the row).
const SERVICE_OFFERING_ADMIN_ROLES = new Set([
  'org_admin',
  'super_admin',
]);


// Map URL segment → Tabs value. The sidebar links to /settings/<segment>;
// Settings -> Platform tab. The ONLY gate is the server-computed
// `is_platform_admin` (role AND the org's is_platform flag). Deliberately not
// a role set like every other tab above: `super_admin` is an ordinary role a
// CUSTOMER can grant inside their own tenant, so gating on the role alone
// would render this tab for them and 403 on every control in it (SEC-15 — the
// UI mirrors authorization, the server enforces it).

// /settings (no segment) defaults to the Org settings tab. Unknown segments
// also fall back to "org" so a stale bookmark never lands on a blank page.
const SETTINGS_TABS = ['org', 'users', 'pairings', 'ai-models', 'bob-upload', 'lead-statuses', 'lead-sources', 'regions', 'service-offerings', 'bulk-import', 'd365-migration', 'email-integration', 'email-digests', 'email-hub', 'knowledge-base', 'deleted-records', 'platform', 'staffing-benchmarks'] as const;
type SettingsTab = (typeof SETTINGS_TABS)[number];

const Settings = () => {
  const { user } = useAuth();
  const location = useLocation();
  const navigate = useNavigate();
  // Staffing benchmarks (AE ramp): a Talent Solutions policy, so it shows only
  // while the app is showing Talent Solutions, the org has that StaffMind, and the
  // viewer may save it (Head of Operations + admins — the server's gate; it
  // also returns `can_edit`, which the panel honours).
  const { division: viewDivision, enabled: orgDivisionsOn } = useDivision();
  const canStaffingBenchmarks =
    viewDivision === 'staffing' && orgDivisionsOn.includes('staffing') && isStaffingManager(user?.role);
  const canSeePairings = !!user && PAIRING_ROLES.has(user.role);
  const canBobUpload = !!user && BOB_UPLOAD_ROLES.has(user.role);
  const canManageUsers = !!user && USER_ADMIN_ROLES.has(user.role);
  // The recycle bin mirrors the SERVER's gate (DELETE_ROLES / manager+), not
  // the user-admin one it used to share. Whoever may delete must be able to
  // undo it, or "recoverable by an admin" is false for them — it was false for
  // sales_manager from the start, and for staffing_head the moment that role
  // joined DELETE_ROLES. Tombstone: `lib/recycleBinReach.test.ts`.
  const canSeeRecycleBin = isManagerPlus(user?.role);
  // Straight from the server. See the note above SETTINGS_TABS for why this is
  // not derived from `user.role`.
  const isPlatformAdmin = !!user?.is_platform_admin;
  const canSeeOrgSettings = !!user && ORG_SETTINGS_ROLES.has(user.role);
  const canManageLeadStatuses = !!user && LEAD_STATUS_ADMIN_ROLES.has(user.role);
  const canManageLeadSources = !!user && LEAD_SOURCE_ADMIN_ROLES.has(user.role);
  const canManageRegions = !!user && REGION_ADMIN_ROLES.has(user.role);
  const canManageServiceOfferings = !!user && SERVICE_OFFERING_ADMIN_ROLES.has(user.role);
  // NOT ADMIN_TAB_ROLES. Every other tab in that set is genuinely admin
  // work; Bulk Import is not, since 2026-08-20 — the person who uploaded a
  // file may triage it. Reusing the SHARED constant (which also gates the
  // nav item and the route) is the point: this tab being gated separately
  // is exactly why widening the route left the page empty, with the sidebar
  // still advertising Bulk Import.
  const canBulkImport = !!user && IMPORT_ROLES.includes(user.role);
  const canD365Migration = !!user && MIGRATION_TAB_ROLES.has(user.role);
  const canManageEmailDigests = !!user && ADMIN_TAB_ROLES.has(user.role);
  const canManageEmailHub = !!user && ADMIN_TAB_ROLES.has(user.role);
  const canManageKnowledgeBase = !!user && ADMIN_TAB_ROLES.has(user.role);

  // Derive active tab from URL: /settings → org, /settings/users → users, etc.
  const urlSegment = location.pathname.replace(/^\/settings\/?/, '') || 'org';
  const activeTab: SettingsTab =
    (SETTINGS_TABS as readonly string[]).includes(urlSegment)
      ? (urlSegment as SettingsTab)
      : 'org';

  const setActiveTab = (next: string) => {
    // Keep the URL in sync so the sidebar highlight reflects the active tab
    // when users click between tabs via the in-page TabsList.
    navigate(next === 'org' ? '/settings' : `/settings/${next}`);
  };

  // If the user landed on the Settings page via a sub-path (e.g. sales_manager
  // → /settings/pairings) and the in-page TabsList showed an Org settings
  // tab, clicking it would route to /settings — which the umbrella
  // ROLE_GATES['/settings'] gate denies for non-admins, bouncing them to
  // /dashboard. Pick the first tab they CAN see as the no-org-access default.
  const firstAccessibleTab: SettingsTab =
    canManageUsers ? 'users'
    : canSeePairings ? 'pairings'
    : canBobUpload ? 'bob-upload'
    : canD365Migration ? 'd365-migration' // sales_ops' only Settings surface
    : canBulkImport ? 'bulk-import'       // a rep's only Settings surface
    : canStaffingBenchmarks ? 'staffing-benchmarks'
    : 'org'; // fallback only fires if the user reached this page somehow

  return (
    <div className="space-y-6">
      <PageHeader
        title="System Settings"
        icon={SettingsIcon}
        className="mb-0"
        // The admin sentence is a lie for someone whose only tab is their own
        // import history, and it is the first thing they read.
        description={canSeeOrgSettings
          ? "Organization administration — users, roles, catalogs, AI governance, and integrations. Backed by /org/settings (NFR-11)."
          : "Your preferences, and the tools your role can reach."}
      />

      {/* Personal preference — available to every user, independent of the
          admin tabs below (User Timezone Capability). */}
      <TimezonePicker />

      <Tabs
        value={activeTab === 'org' && !canSeeOrgSettings ? firstAccessibleTab : activeTab}
        onValueChange={setActiveTab}
      >
        {/* 16 tabs no longer fit one row: the default TabsList is a fixed-height
            inline-flex, so it overflowed and dragged the whole PAGE into a
            horizontal scroll (the leftmost tab and the panel's first column were
            cut off). Wrapping keeps every tab reachable without a scrollbar —
            preferred over overflow-x here because a hidden tab is a hidden
            settings screen. */}
        {/* Each tab is an OUTLINED PILL. Wrapping (above) fixed the overflow but
            created a new problem: the shared TabsTrigger gives an inactive tab no
            border and no background, so 14 of them across three rows read as one
            wall of text with nothing separating the words. A border per tab makes
            each one a distinct target. Scoped to THIS list via child selectors —
            the shared component is untouched, so every other tab strip in the app
            keeps its current look.

            These overrides deliberately style the INACTIVE state only. What
            "active" looks like belongs to the shared component and is not
            restated here (rule 12): it paints the active fill as an absolutely
            positioned overlay INSIDE the trigger so the highlight can slide
            between tabs, which means an override on the BUTTON cannot reach it.
            This list used to set `bg-background` + `text-primary` on the active
            button; after the sliding highlight landed (2026-08-25) the
            background was dead — hidden behind the overlay — while the text
            colour still applied, so the label was painted brand-purple ON the
            brand-purple fill and became invisible (found 2026-08-27, contrast
            ratio 1.0). Half an override surviving is worse than none. Only
            `border-primary` stays, because the border sits outside the overlay
            and a brand-filled pill with a grey outline reads as unfinished. */}
        <TabsList
          className="h-auto flex-wrap justify-start gap-1.5 bg-muted/40 p-1.5
            [&>button]:rounded-full [&>button]:border [&>button]:border-border
            [&>button]:bg-background/70 [&>button]:px-3.5
            [&>button[data-state=active]]:border-primary"
        >
          {canSeeOrgSettings && (
            <TabsTrigger value="org" data-testid="tab-org">
              Org settings
            </TabsTrigger>
          )}
          {canManageUsers && (
            <TabsTrigger value="users" data-testid="tab-users">
              Users
            </TabsTrigger>
          )}
          {canSeePairings && (
            <TabsTrigger value="pairings" data-testid="tab-sales-pairings">
              Sales Pairings
            </TabsTrigger>
          )}
          {canManageUsers && (
            <TabsTrigger value="ai-models" data-testid="tab-ai-models">
              AI Models
            </TabsTrigger>
          )}
          {canSeeRecycleBin && (
            <TabsTrigger value="deleted-records" data-testid="tab-deleted-records">
              Deleted records
            </TabsTrigger>
          )}
          {isPlatformAdmin && (
            <TabsTrigger value="platform" data-testid="tab-platform">
              Platform
            </TabsTrigger>
          )}
          {canBobUpload && (
            <TabsTrigger value="bob-upload" data-testid="tab-bob-upload">
              Delivery Snapshot
            </TabsTrigger>
          )}
          {canManageLeadStatuses && (
            <TabsTrigger value="lead-statuses" data-testid="tab-lead-statuses">
              Lead Statuses
            </TabsTrigger>
          )}
          {canManageLeadSources && (
            <TabsTrigger value="lead-sources" data-testid="tab-lead-sources">
              Lead Sources
            </TabsTrigger>
          )}
          {canManageRegions && (
            <TabsTrigger value="regions" data-testid="tab-regions">
              Regions
            </TabsTrigger>
          )}
          {canManageServiceOfferings && (
            <TabsTrigger value="service-offerings" data-testid="tab-service-offerings">
              Service Offerings
            </TabsTrigger>
          )}
          {canBulkImport && (
            <TabsTrigger value="bulk-import" data-testid="tab-bulk-import">
              Bulk Import
            </TabsTrigger>
          )}
          {canD365Migration && (
            <TabsTrigger value="d365-migration" data-testid="tab-d365-migration">
              D365 Migration
            </TabsTrigger>
          )}
          {canManageEmailHub && (
            <TabsTrigger value="email-integration" data-testid="tab-email-integration">
              Email Integration
            </TabsTrigger>
          )}
          {canManageEmailDigests && (
            <TabsTrigger value="email-digests" data-testid="tab-email-digests">
              Email Digests
            </TabsTrigger>
          )}
          {canManageEmailHub && (
            <TabsTrigger value="email-hub" data-testid="tab-email-hub">
              Email Hub
            </TabsTrigger>
          )}
          {canManageKnowledgeBase && (
            <TabsTrigger value="knowledge-base" data-testid="tab-knowledge-base">
              Knowledge Base
            </TabsTrigger>
          )}
          {canStaffingBenchmarks && (
            <TabsTrigger value="staffing-benchmarks" data-testid="tab-staffing-benchmarks">
              Staffing benchmarks
            </TabsTrigger>
          )}
        </TabsList>

        {canSeeOrgSettings && (
          <TabsContent value="org" className="mt-4">
            <OrgSettingsTab />
          </TabsContent>
        )}

        {canManageUsers && (
          <TabsContent value="users" className="mt-4">
            <UsersAdminTab />
          </TabsContent>
        )}

        {canSeePairings && (
          <TabsContent value="pairings" className="mt-4">
            <SalesPairingsTab />
          </TabsContent>
        )}

        {canBobUpload && (
          <TabsContent value="bob-upload" className="mt-4">
            <BobUploadTab />
          </TabsContent>
        )}

        {canManageLeadStatuses && (
          <TabsContent value="lead-statuses" className="mt-4">
            <LeadStatusesTab />
          </TabsContent>
        )}

        {canManageLeadSources && (
          <TabsContent value="lead-sources" className="mt-4">
            <LeadSourcesTab />
          </TabsContent>
        )}

        {canManageRegions && (
          <TabsContent value="ai-models" className="mt-4">
            <AiModelsPanel />
          </TabsContent>
        )}

        {isPlatformAdmin && (
          <TabsContent value="platform" className="mt-4">
            <PlatformOrgsPanel />
          </TabsContent>
        )}

        {/* Recycle bin — makes the "recoverable by an admin" promise in every
            delete dialog actually reachable. Same gate as the other admin
            catalogues; the SERVER is the real gate (manager+, IR-4 scoped). */}
        {canSeeRecycleBin && (
          <TabsContent value="deleted-records" className="mt-4">
            <DeletedRecordsPanel />
          </TabsContent>
        )}

        {canManageUsers && (
          <TabsContent value="regions" className="mt-4">
            <RegionsTab />
          </TabsContent>
        )}

        {canManageServiceOfferings && (
          <TabsContent value="service-offerings" className="mt-4">
            <ServiceOfferingsTab />
          </TabsContent>
        )}

        {canBulkImport && (
          <TabsContent value="bulk-import" className="mt-4">
            <BulkImportPanel />
          </TabsContent>
        )}

        {canD365Migration && (
          <TabsContent value="d365-migration" className="mt-4">
            <D365MigrationTab />
          </TabsContent>
        )}

        {canManageEmailHub && (
          <TabsContent value="email-integration" className="mt-4">
            <EmailIntegrationTab />
          </TabsContent>
        )}

        {canManageEmailDigests && (
          <TabsContent value="email-digests" className="mt-4">
            <EmailDigestsPanel />
          </TabsContent>
        )}

        {canManageEmailHub && (
          <TabsContent value="email-hub" className="mt-4">
            <EmailHubPanel />
          </TabsContent>
        )}

        {canManageKnowledgeBase && (
          <TabsContent value="knowledge-base" className="mt-4">
            <KnowledgeBasePanel />
          </TabsContent>
        )}

        {canStaffingBenchmarks && (
          <TabsContent value="staffing-benchmarks" className="mt-4">
            <StaffingBenchmarksPanel />
          </TabsContent>
        )}
      </Tabs>
    </div>
  );
};

// ─── Org settings tab (was the entire page before V&R Closure #2) ───────────

const OrgSettingsTab = () => {
  // The same cache entry `useResearchEnabled` reads, so a saved switch shows
  // (or hides) every research surface without a reload.
  const state = useOrgSettings();
  return (
    <RemoteBoundary
      state={state}
      emptyTitle="Settings unavailable"
      emptyMessage="The org-settings endpoint returned no payload. Contact your admin."
    >
      {(row) => <OrgSettingsInner initial={row} />}
    </RemoteBoundary>
  );
};

type ResearchBudgetField = 'research_budget_usd_month' | 'research_subject_cap_usd_month';

const RESEARCH_BUDGETS: [ResearchBudgetField, string, string][] = [
  ['research_budget_usd_month', 'Monthly research budget', 'The monthly research budget'],
  ['research_subject_cap_usd_month', 'Monthly cap per company or person', 'The monthly cap per company or person'],
];

const OrgSettingsInner = ({ initial }: { initial: OrgSettingsRow }) => {
  const [row, setRow] = useState<OrgSettingsRow>(initial);
  const [dirty, setDirty] = useState(false);
  const [saving, setSaving] = useState(false);
  const qc = useQueryClient();
  const guard = useFieldGuard<ResearchBudgetField>();
  // The ceilings come from the server's settings registry (the platform
  // ceiling for the org budget), never a copy of the number here.
  const schema = useRemoteData(['org', 'settings', 'schema'], OrgSettingsApi.schema, { isEmpty: () => false });
  const ceiling = (key: ResearchBudgetField): number | null => {
    if (schema.status !== 'ok' && schema.status !== 'partial') return null;
    const max = schema.data.items.find((i) => i.key === key)?.max;
    return typeof max === 'number' ? max : null;
  };

  useEffect(() => {
    setRow(initial);
    setDirty(false);
  }, [initial]);

  const patch = (partial: Partial<OrgSettingsRow>) => {
    setRow((prev) => ({ ...prev, ...partial }));
    setDirty(true);
  };

  const handleSave = async () => {
    const prev = initial;
    for (const [key, , name] of RESEARCH_BUDGETS) {
      const value = row[key];
      const max = ceiling(key);
      if (!Number.isFinite(value) || value < 0) {
        guard.block(key, `${name} must be a number of dollars, 0 or more.`);
        return;
      }
      if (max !== null && value > max) {
        guard.block(key, `${name} cannot be more than $${max}.`);
        return;
      }
    }
    guard.clear();
    setSaving(true);
    try {
      const saved = await OrgSettingsApi.patch({
        dedup_auto_merge_threshold: row.dedup_auto_merge_threshold,
        dedup_suggest_threshold: row.dedup_suggest_threshold,
        down_size_approval_threshold: row.down_size_approval_threshold,
        fiscal_year_start_month: row.fiscal_year_start_month,
        research_enabled: row.research_enabled,
        person_research_enabled: row.person_research_enabled,
        research_budget_usd_month: row.research_budget_usd_month,
        research_subject_cap_usd_month: row.research_subject_cap_usd_month,
      });
      qc.setQueryData([...ORG_SETTINGS_KEY], saved);
      setRow(saved);
      setDirty(false);
      toast.success('Org settings saved');
    } catch (err) {
      setRow(prev);
      const msg = err && typeof err === 'object' && 'message' in err
        ? String((err as { message?: string }).message ?? 'Failed to save org settings')
        : 'Failed to save org settings';
      toast.error(msg);
    } finally {
      setSaving(false);
    }
  };

  return (
    <motion.div initial={{ opacity: 0 }} animate={{ opacity: 1 }} className="rounded-xl border border-border bg-card p-6 shadow-card space-y-6">
      <div>
        <h3 className="mb-1 text-base font-semibold">Deduplication thresholds</h3>
        <p className="text-xs text-muted-foreground mb-4">Trigram-similarity floors used by account dedup. Raise to be stricter.</p>
        <div className="grid gap-4 sm:grid-cols-2">
          <div>
            <label className="mb-1 block text-xs font-medium text-muted-foreground">Auto-merge threshold ({(row.dedup_auto_merge_threshold).toFixed(2)})</label>
            <input
              type="range" min={0.5} max={1.0} step={0.01}
              value={row.dedup_auto_merge_threshold}
              onChange={(e) => patch({ dedup_auto_merge_threshold: Number(e.target.value) })}
              className="w-full accent-primary"
            />
            <p className="mt-1 text-xs text-muted-foreground">Similarity ≥ this auto-merges silently. 0.5 – 1.0.</p>
          </div>
          <div>
            <label className="mb-1 block text-xs font-medium text-muted-foreground">Suggest threshold ({(row.dedup_suggest_threshold).toFixed(2)})</label>
            <input
              type="range" min={0.3} max={0.95} step={0.01}
              value={row.dedup_suggest_threshold}
              onChange={(e) => patch({ dedup_suggest_threshold: Number(e.target.value) })}
              className="w-full accent-primary"
            />
            <p className="mt-1 text-xs text-muted-foreground">Similarity ≥ this surfaces a "did you mean" suggestion. 0.3 – 0.95.</p>
          </div>
        </div>
      </div>

      <div>
        <h3 className="mb-1 text-base font-semibold">Down-size approval threshold</h3>
        <p className="text-xs text-muted-foreground mb-2">Percentage reduction in Total Contract Value that forces manager approval.</p>
        <div className="flex items-center gap-3">
          <input
            type="number" min={0} max={100} step={1}
            value={row.down_size_approval_threshold}
            onChange={(e) => patch({ down_size_approval_threshold: Number(e.target.value) })}
            className="h-10 w-32 rounded-lg border border-input bg-background px-3 text-sm outline-none focus:ring-2 focus:ring-ring"
          />
          <span className="text-xs text-muted-foreground">%</span>
        </div>
      </div>

      <div>
        <h3 className="mb-1 text-base font-semibold">Fiscal year start month</h3>
        <p className="text-xs text-muted-foreground mb-2">1 = January, 4 = April, …</p>
        <select
          value={row.fiscal_year_start_month}
          onChange={(e) => patch({ fiscal_year_start_month: Number(e.target.value) })}
          className="h-10 rounded-lg border border-input bg-background px-3 text-sm outline-none focus:ring-2 focus:ring-ring"
        >
          {[1,2,3,4,5,6,7,8,9,10,11,12].map((m) => (
            <option key={m} value={m}>{new Date(2024, m - 1, 1).toLocaleString('en', { month: 'long' })} (m={m})</option>
          ))}
        </select>
      </div>

      <div>
        <h3 className="mb-1 text-base font-semibold">Company research</h3>
        <p className="text-xs text-muted-foreground mb-4">
          For Talent Solutions only, for now. While this is off, nobody sees research anywhere: no Brief button, no brief pages, nothing on Today.
        </p>
        <div className="space-y-4">
          <div className="flex items-start justify-between gap-4">
            <div>
              <label htmlFor="research-enabled" className="block text-sm font-medium">Research the companies and people we add</label>
              <p className="mt-0.5 text-xs text-muted-foreground">Each new account is looked up in public sources, every fact with its source.</p>
            </div>
            <Switch
              id="research-enabled"
              checked={row.research_enabled}
              onCheckedChange={(v) => patch({ research_enabled: v })}
            />
          </div>
          <div className="flex items-start justify-between gap-4">
            <div>
              <label htmlFor="person-research-enabled" className="block text-sm font-medium">Include people</label>
              <p className="mt-0.5 text-xs text-muted-foreground">Public professional sources only. Applies only while research is on.</p>
            </div>
            <Switch
              id="person-research-enabled"
              checked={row.person_research_enabled}
              onCheckedChange={(v) => patch({ person_research_enabled: v })}
            />
          </div>
          <div className="grid gap-4 sm:grid-cols-2">
            {RESEARCH_BUDGETS.map(([key, label]) => {
              const max = ceiling(key);
              return (
                <div key={key}>
                  <label htmlFor={key} className="mb-1 block text-xs font-medium text-muted-foreground">{label}</label>
                  <div className="flex items-center gap-2">
                    <span className="text-sm text-muted-foreground">$</span>
                    <input
                      id={key}
                      type="number" min={0} max={max ?? undefined} step={1}
                      value={Number.isFinite(row[key]) ? row[key] : ''}
                      onChange={(e) => patch({ [key]: e.target.value === '' ? Number.NaN : Number(e.target.value) })}
                      {...guard.mark(key)}
                      className={cn(
                        'h-10 w-32 rounded-lg border border-input bg-background px-3 text-sm outline-none focus:ring-2 focus:ring-ring',
                        guard.bad(key),
                      )}
                    />
                  </div>
                  <FieldError guard={guard} field={key} />
                  <p className="mt-1 text-xs text-muted-foreground">
                    {max !== null ? `Up to $${max} a month.` : 'Dollars a month.'}
                  </p>
                </div>
              );
            })}
          </div>
        </div>
      </div>

      <div className="flex justify-end">
        <button
          onClick={handleSave}
          disabled={!dirty || saving}
          className="inline-flex items-center gap-1.5 rounded-lg gradient-primary px-4 py-2 text-sm font-medium text-primary-foreground disabled:opacity-50 disabled:cursor-not-allowed"
        >
          <Save className="h-4 w-4" /> {saving ? 'Saving…' : 'Save changes'}
        </button>
      </div>
    </motion.div>
  );
};

// ─── Sales Pairings tab — V&R Closure #2 (FR-T-03) ───────────────────────────

type ServiceOfferingRow = {
  id: string;
  code: string;
  name: string;
  is_active?: boolean;
};

const SalesPairingsTab = () => {
  // Top-level RemoteBoundary on the pairings list; pickers (users / offerings)
  // are loaded inside the dialog so we don't block the table on them.
  const state = useRemoteData<SalesPairingResponse[]>(
    ['sales-pairings', 'list'],
    () => SalesPairingsApi.list() as Promise<SalesPairingResponse[]>,
    {
      // List can legitimately be empty — render empty-state with the
      // "Add pairing" affordance instead of bailing out.
      isEmpty: () => false,
    },
  );

  return (
    <RemoteBoundary
      state={state}
      emptyTitle="Sales Pairings unavailable"
      emptyMessage="The pairings endpoint returned no payload. Contact your admin."
    >
      {(rows) => <SalesPairingsInner initial={rows} retry={state.retry} />}
    </RemoteBoundary>
  );
};

const SalesPairingsInner = ({
  initial,
  retry,
}: {
  initial: SalesPairingResponse[];
  retry: () => void;
}) => {
  const { user } = useAuth();
  const canHandoff = !!user && HANDOFF_ROLES.has(user.role);
  const [rows, setRows] = useState<SalesPairingResponse[]>(initial);
  const [dialogOpen, setDialogOpen] = useState(false);
  const [handoffOpen, setHandoffOpen] = useState(false);
  const [busyId, setBusyId] = useState<string | null>(null);

  useEffect(() => {
    setRows(initial);
  }, [initial]);

  const handleDeactivate = async (id: string) => {
    setBusyId(id);
    try {
      const updated = (await SalesPairingsApi.deactivate(id)) as SalesPairingResponse;
      // Filter the now-inactive row out — the list endpoint returns active only.
      setRows((prev) => prev.filter((r) => r.id !== updated.id));
      toast.success('Pairing deactivated');
    } catch (err) {
      const msg = err && typeof err === 'object' && 'message' in err
        ? String((err as { message?: string }).message ?? 'Failed to deactivate pairing')
        : 'Failed to deactivate pairing';
      toast.error(msg);
    } finally {
      setBusyId(null);
    }
  };

  const handleCreated = (created: SalesPairingResponse) => {
    setRows((prev) => {
      // If the upserted pairing replaces an existing (same sales+offering),
      // swap; otherwise prepend.
      const idx = prev.findIndex(
        (r) =>
          r.sales_user_id === created.sales_user_id &&
          r.service_offering_id === created.service_offering_id,
      );
      if (idx === -1) return [created, ...prev];
      const copy = prev.slice();
      copy[idx] = created;
      return copy;
    });
  };

  return (
    <motion.div
      initial={{ opacity: 0 }}
      animate={{ opacity: 1 }}
      className="rounded-xl border border-border bg-card p-6 shadow-card space-y-4"
    >
      <div className="flex items-center justify-between">
        <div>
          <h3 className="text-base font-semibold">Sales + Pre-Sales Pairings</h3>
          <p className="text-xs text-muted-foreground">
            Pairs a salesperson with a pre-sales lead per service offering (V&amp;R Table 9 row 3).
          </p>
        </div>
        <div className="flex items-center gap-2">
          {canHandoff && (
            <Button
              size="sm"
              variant="outline"
              onClick={() => setHandoffOpen(true)}
              data-testid="btn-handoff"
            >
              <UserCog className="h-4 w-4 mr-1" /> Handoff
            </Button>
          )}
          <Button size="sm" onClick={() => setDialogOpen(true)} data-testid="btn-add-pairing">
            <Plus className="h-4 w-4 mr-1" /> Add pairing
          </Button>
        </div>
      </div>

      <div className="rounded-lg border border-border overflow-hidden">
        <table className="w-full text-sm" data-testid="table-sales-pairings">
          <thead className="bg-muted/40 text-xs text-muted-foreground">
            <tr>
              <th className="px-4 py-2 text-left font-medium">Salesperson</th>
              <th className="px-4 py-2 text-left font-medium">Service Offering</th>
              <th className="px-4 py-2 text-left font-medium">Pre-Sales</th>
              <th className="px-4 py-2 text-left font-medium">Active</th>
              <th className="px-4 py-2 text-right font-medium">Actions</th>
            </tr>
          </thead>
          <tbody>
            {rows.length === 0 && (
              <tr>
                <td colSpan={5} className="px-4 py-6 text-center text-xs text-muted-foreground">
                  No pairings yet. Click "Add pairing" to create the first one.
                </td>
              </tr>
            )}
            {rows.map((r) => (
              <tr key={r.id} className="border-t border-border">
                <td className="px-4 py-2">{r.sales_user_name ?? r.sales_user_id}</td>
                <td className="px-4 py-2">{r.service_offering_name ?? r.service_offering_id}</td>
                <td className="px-4 py-2">{r.pre_sales_user_name ?? r.pre_sales_user_id}</td>
                <td className="px-4 py-2">
                  <Badge variant={r.is_active ? 'default' : 'secondary'}>
                    {r.is_active ? 'Active' : 'Inactive'}
                  </Badge>
                </td>
                <td className="px-4 py-2 text-right">
                  <Button
                    size="sm"
                    variant="outline"
                    disabled={!r.is_active || busyId === r.id}
                    onClick={() => handleDeactivate(r.id)}
                  >
                    {busyId === r.id ? 'Deactivating…' : 'Deactivate'}
                  </Button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      <AddPairingDialog
        open={dialogOpen}
        onOpenChange={setDialogOpen}
        onCreated={(created) => {
          handleCreated(created);
          setDialogOpen(false);
          // Re-pull the canonical list so the badge state matches the server
          // (e.g. when create reactivated a previously-soft-deactivated row).
          retry();
        }}
      />

      {canHandoff && (
        <HandoffDialog
          open={handoffOpen}
          onOpenChange={setHandoffOpen}
          onDone={() => {
            setHandoffOpen(false);
            // The accounts/opps/leads list pages will refresh on next
            // visit; the pairing list itself is unaffected.
            retry();
          }}
        />
      )}
    </motion.div>
  );
};

// ─── Add-pairing dialog ──────────────────────────────────────────────────────

const AddPairingDialog = ({
  open,
  onOpenChange,
  onCreated,
}: {
  open: boolean;
  onOpenChange: (v: boolean) => void;
  onCreated: (created: SalesPairingResponse) => void;
}) => {
  // Load pickers via useRemoteData. enabled=open so we don't fetch until the
  // dialog is shown (keeps the Settings page light).
  const salesState = useRemoteData<UserDirectoryItem[]>(
    ['users', 'directory', 'sales_rep'],
    () => UsersApi.directory('sales_rep') as Promise<UserDirectoryItem[]>,
    { isEmpty: () => false, enabled: open },
  );
  const preSalesState = useRemoteData<UserDirectoryItem[]>(
    ['users', 'directory', 'pre_sales'],
    () => UsersApi.directory('pre_sales') as Promise<UserDirectoryItem[]>,
    { isEmpty: () => false, enabled: open },
  );
  const offeringsState = useRemoteData<ServiceOfferingRow[]>(
    ['service-offerings', 'list'],
    () => ServiceOfferingsApi.list() as Promise<RemoteRecord[]> as Promise<ServiceOfferingRow[]>,
    { isEmpty: () => false, enabled: open },
  );

  const [salesId, setSalesId] = useState('');
  const [preSalesId, setPreSalesId] = useState('');
  const [offeringId, setOfferingId] = useState('');
  const [submitting, setSubmitting] = useState(false);

  // Reset selection whenever the dialog opens.
  useEffect(() => {
    if (open) {
      setSalesId('');
      setPreSalesId('');
      setOfferingId('');
    }
  }, [open]);

  const salesUsers = useMemo<UserDirectoryItem[]>(
    () => (salesState.status === 'ok' || salesState.status === 'partial' ? salesState.data : []),
    [salesState],
  );
  const preSalesUsers = useMemo<UserDirectoryItem[]>(
    () => (preSalesState.status === 'ok' || preSalesState.status === 'partial' ? preSalesState.data : []),
    [preSalesState],
  );
  const offerings = useMemo<ServiceOfferingRow[]>(
    () => (offeringsState.status === 'ok' || offeringsState.status === 'partial' ? offeringsState.data : []),
    [offeringsState],
  );

  const isLoading =
    salesState.status === 'loading' ||
    preSalesState.status === 'loading' ||
    offeringsState.status === 'loading';
  const isDown =
    salesState.status === 'down' ||
    preSalesState.status === 'down' ||
    offeringsState.status === 'down';

  const canSubmit = !!salesId && !!preSalesId && !!offeringId && !submitting;

  const handleSubmit = async () => {
    if (!canSubmit) return;
    setSubmitting(true);
    try {
      const created = (await SalesPairingsApi.create({
        sales_user_id: salesId,
        pre_sales_user_id: preSalesId,
        service_offering_id: offeringId,
      })) as SalesPairingResponse;
      toast.success('Pairing created');
      onCreated(created);
    } catch (err) {
      const msg = err && typeof err === 'object' && 'message' in err
        ? String((err as { message?: string }).message ?? 'Failed to create pairing')
        : 'Failed to create pairing';
      toast.error(msg);
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-md">
        <DialogHeader>
          <DialogTitle>Add Sales Pairing</DialogTitle>
        </DialogHeader>

        {isDown && (
          <div className="rounded-md border border-destructive/40 bg-destructive/10 px-3 py-2 text-xs text-destructive">
            Couldn't load pickers — the backend is unreachable. Close and retry.
          </div>
        )}

        <div className="space-y-4">
          <div>
            <label className="mb-1 block text-xs font-medium text-muted-foreground">Salesperson</label>
            <select
              value={salesId}
              onChange={(e) => setSalesId(e.target.value)}
              disabled={isLoading}
              data-testid="select-sales-user"
              className="h-10 w-full rounded-lg border border-input bg-background px-3 text-sm outline-none focus:ring-2 focus:ring-ring"
            >
              <option value="">{isLoading ? 'Loading…' : 'Select a salesperson'}</option>
              {salesUsers.map((u) => (
                <option key={u.id} value={u.id}>{u.full_name} ({u.email})</option>
              ))}
            </select>
          </div>

          <div>
            <label className="mb-1 block text-xs font-medium text-muted-foreground">Service Offering</label>
            <select
              value={offeringId}
              onChange={(e) => setOfferingId(e.target.value)}
              disabled={isLoading}
              data-testid="select-service-offering"
              className="h-10 w-full rounded-lg border border-input bg-background px-3 text-sm outline-none focus:ring-2 focus:ring-ring"
            >
              <option value="">{isLoading ? 'Loading…' : 'Select a service offering'}</option>
              {offerings.map((o) => (
                <option key={o.id} value={o.id}>{o.code} — {o.name}</option>
              ))}
            </select>
          </div>

          <div>
            <label className="mb-1 block text-xs font-medium text-muted-foreground">Pre-Sales</label>
            <select
              value={preSalesId}
              onChange={(e) => setPreSalesId(e.target.value)}
              disabled={isLoading}
              data-testid="select-pre-sales-user"
              className="h-10 w-full rounded-lg border border-input bg-background px-3 text-sm outline-none focus:ring-2 focus:ring-ring"
            >
              <option value="">{isLoading ? 'Loading…' : 'Select a pre-sales lead'}</option>
              {preSalesUsers.map((u) => (
                <option key={u.id} value={u.id}>{u.full_name} ({u.email})</option>
              ))}
            </select>
          </div>
        </div>

        <DialogFooter className="gap-2">
          <Button variant="outline" onClick={() => onOpenChange(false)} disabled={submitting}>
            Cancel
          </Button>
          <Button onClick={handleSubmit} disabled={!canSubmit}>
            {submitting ? 'Creating…' : 'Create pairing'}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
};

// ─── Handoff dialog — V&R § 3.2 SC #9 ────────────────────────────────────────

const HandoffDialog = ({
  open,
  onOpenChange,
  onDone,
}: {
  open: boolean;
  onOpenChange: (v: boolean) => void;
  onDone: () => void;
}) => {
  // Both pickers list sales_rep only — leadership/admin actors are NOT
  // valid hand-off endpoints (their pipeline ownership is a structural
  // problem, not a "they left" workflow).
  const salesState = useRemoteData<UserDirectoryItem[]>(
    ['users', 'directory', 'sales_rep'],
    () => UsersApi.directory('sales_rep') as Promise<UserDirectoryItem[]>,
    { isEmpty: () => false, enabled: open },
  );

  const [fromId, setFromId] = useState('');
  const [toId, setToId] = useState('');
  const [includeAccounts, setIncludeAccounts] = useState(true);
  const [includeOpps, setIncludeOpps] = useState(true);
  const [includeLeads, setIncludeLeads] = useState(true);
  const [submitting, setSubmitting] = useState(false);

  useEffect(() => {
    if (open) {
      setFromId('');
      setToId('');
      setIncludeAccounts(true);
      setIncludeOpps(true);
      setIncludeLeads(true);
    }
  }, [open]);

  const users = useMemo<UserDirectoryItem[]>(
    () => (salesState.status === 'ok' || salesState.status === 'partial' ? salesState.data : []),
    [salesState],
  );
  const isLoading = salesState.status === 'loading';
  const isDown = salesState.status === 'down';

  const canSubmit = !!fromId && !!toId && fromId !== toId && !submitting;

  const handleSubmit = async () => {
    if (!canSubmit) return;
    setSubmitting(true);
    try {
      const result = (await UsersApi.handoff(fromId, {
        to_user_id: toId,
        include_accounts: includeAccounts,
        include_open_opps: includeOpps,
        include_open_leads: includeLeads,
      })) as HandoffResponse;
      toast.success(
        `Handoff complete — ${result.accounts_transferred} accounts, ` +
          `${result.opportunities_transferred} open opps, ` +
          `${result.leads_transferred} open leads transferred.`,
      );
      onDone();
    } catch (err) {
      const msg =
        err && typeof err === 'object' && 'message' in err
          ? String((err as { message?: string }).message ?? 'Handoff failed')
          : 'Handoff failed';
      toast.error(msg);
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-md">
        <DialogHeader>
          <DialogTitle>Salesperson Handoff</DialogTitle>
        </DialogHeader>

        {isDown && (
          <div className="rounded-md border border-destructive/40 bg-destructive/10 px-3 py-2 text-xs text-destructive">
            Couldn't load the user directory — the backend is unreachable. Close and retry.
          </div>
        )}

        <p className="text-xs text-muted-foreground">
          Bulk-reassigns every owned account, open opportunity, and open lead from one
          salesperson to another. A handoff audit row is written per entity so the receiving
          rep inherits the full in-system history (V&amp;R § 3.2 SC #9).
        </p>

        <div className="space-y-4">
          <div>
            <label className="mb-1 block text-xs font-medium text-muted-foreground">From (leaving)</label>
            <select
              value={fromId}
              onChange={(e) => setFromId(e.target.value)}
              disabled={isLoading}
              data-testid="select-handoff-from"
              className="h-10 w-full rounded-lg border border-input bg-background px-3 text-sm outline-none focus:ring-2 focus:ring-ring"
            >
              <option value="">{isLoading ? 'Loading…' : 'Select a salesperson'}</option>
              {users.map((u) => (
                <option key={u.id} value={u.id}>{u.full_name} ({u.email})</option>
              ))}
            </select>
          </div>

          <div>
            <label className="mb-1 block text-xs font-medium text-muted-foreground">To (successor)</label>
            <select
              value={toId}
              onChange={(e) => setToId(e.target.value)}
              disabled={isLoading}
              data-testid="select-handoff-to"
              className="h-10 w-full rounded-lg border border-input bg-background px-3 text-sm outline-none focus:ring-2 focus:ring-ring"
            >
              <option value="">{isLoading ? 'Loading…' : 'Select a salesperson'}</option>
              {users
                .filter((u) => u.id !== fromId)
                .map((u) => (
                  <option key={u.id} value={u.id}>{u.full_name} ({u.email})</option>
                ))}
            </select>
          </div>

          <div className="space-y-2 rounded-md border border-border bg-muted/30 p-3">
            <label className="flex items-center gap-2 text-xs">
              <input
                type="checkbox"
                checked={includeAccounts}
                onChange={(e) => setIncludeAccounts(e.target.checked)}
                data-testid="cb-handoff-accounts"
                className="h-4 w-4 accent-primary"
              />
              <span>Transfer owned accounts</span>
            </label>
            <label className="flex items-center gap-2 text-xs">
              <input
                type="checkbox"
                checked={includeOpps}
                onChange={(e) => setIncludeOpps(e.target.checked)}
                data-testid="cb-handoff-opps"
                className="h-4 w-4 accent-primary"
              />
              <span>Transfer open opportunities</span>
            </label>
            <label className="flex items-center gap-2 text-xs">
              <input
                type="checkbox"
                checked={includeLeads}
                onChange={(e) => setIncludeLeads(e.target.checked)}
                data-testid="cb-handoff-leads"
                className="h-4 w-4 accent-primary"
              />
              <span>Transfer open leads</span>
            </label>
          </div>
        </div>

        <DialogFooter className="gap-2">
          <Button variant="outline" onClick={() => onOpenChange(false)} disabled={submitting}>
            Cancel
          </Button>
          <Button onClick={handleSubmit} disabled={!canSubmit} data-testid="btn-handoff-submit">
            {submitting ? 'Transferring…' : 'Transfer ownership'}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
};

// ─── BoB CSV upload tab — V&R FR-T-04 operational ────────────────────────────

const BobUploadTab = () => {
  const [file, setFile] = useState<File | null>(null);
  const [sourceReference, setSourceReference] = useState('');
  const [submitting, setSubmitting] = useState(false);
  const [result, setResult] = useState<BobCsvUploadResponse | null>(null);
  const [errorsOpen, setErrorsOpen] = useState(false);

  const canSubmit = !!file && sourceReference.trim().length > 0 && !submitting;

  const handleUpload = async () => {
    if (!canSubmit || !file) return;
    setSubmitting(true);
    setResult(null);
    try {
      const r = (await AdminBobApi.uploadCsv(
        file,
        sourceReference.trim(),
      )) as BobCsvUploadResponse;
      setResult(r);
      if (r.errors.length === 0) {
        toast.success(
          `Uploaded ${r.rows_processed} rows — ${r.rows_inserted} inserted, ${r.rows_updated} updated.`,
        );
      } else {
        toast.warning(
          `Uploaded ${r.rows_processed - r.errors.length}/${r.rows_processed} rows — ${r.errors.length} errors.`,
        );
      }
    } catch (err) {
      const msg =
        err && typeof err === 'object' && 'message' in err
          ? String((err as { message?: string }).message ?? 'CSV upload failed')
          : 'CSV upload failed';
      toast.error(msg);
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <motion.div
      initial={{ opacity: 0 }}
      animate={{ opacity: 1 }}
      className="rounded-xl border border-border bg-card p-6 shadow-card space-y-6"
    >
      <div>
        <h3 className="mb-1 text-base font-semibold">Delivery revenue CSV upload</h3>
        <p className="text-xs text-muted-foreground">
          Manual fallback for the Delivery PMO snapshot feed (V&amp;R FR-T-04). Each upload writes
          <code className="mx-1 rounded bg-muted px-1 py-0.5 text-xs">source_system = "manual_csv"</code>
          so the audit trail surfaces the override.
        </p>
        <p className="mt-2 text-xs text-muted-foreground">
          Expected columns:{' '}
          <code className="rounded bg-muted px-1 py-0.5">salesperson_email, service_offering_code, period_start, period_end, bob_amount, currency</code>
        </p>
      </div>

      <div className="space-y-3">
        <div>
          <label className="mb-1 block text-xs font-medium text-muted-foreground">CSV file</label>
          <input
            type="file"
            accept=".csv,text/csv"
            data-testid="input-bob-csv-file"
            onChange={(e) => setFile(e.target.files?.[0] ?? null)}
            className="block w-full text-sm text-foreground file:mr-3 file:rounded-md file:border-0 file:bg-primary file:px-3 file:py-2 file:text-sm file:text-primary-foreground file:cursor-pointer"
          />
        </div>

        <div>
          <label className="mb-1 block text-xs font-medium text-muted-foreground">Source reference</label>
          <input
            type="text"
            value={sourceReference}
            onChange={(e) => setSourceReference(e.target.value)}
            placeholder="e.g. FY2026-Q2-manual"
            data-testid="input-bob-source-ref"
            className="h-10 w-full rounded-lg border border-input bg-background px-3 text-sm outline-none focus:ring-2 focus:ring-ring"
          />
          <p className="mt-1 text-xs text-muted-foreground">
            Free-form label that identifies this batch in the audit log.
          </p>
        </div>

        <div className="flex justify-end">
          <Button
            onClick={handleUpload}
            disabled={!canSubmit}
            data-testid="btn-bob-upload-submit"
          >
            <Upload className="h-4 w-4 mr-1" />
            {submitting ? 'Uploading…' : 'Upload CSV'}
          </Button>
        </div>
      </div>

      {result && (
        <div className="rounded-md border border-border bg-muted/30 p-3 text-xs space-y-2">
          <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
            <div>
              <div className="text-xs uppercase text-muted-foreground">Processed</div>
              <div className="font-semibold">{result.rows_processed}</div>
            </div>
            <div>
              <div className="text-xs uppercase text-muted-foreground">Inserted</div>
              <div className="font-semibold">{result.rows_inserted}</div>
            </div>
            <div>
              <div className="text-xs uppercase text-muted-foreground">Updated</div>
              <div className="font-semibold">{result.rows_updated}</div>
            </div>
            <div>
              <div className="text-xs uppercase text-muted-foreground">Errors</div>
              <div className="font-semibold">{result.errors.length}</div>
            </div>
          </div>

          {result.errors.length > 0 && (
            <div>
              <button
                type="button"
                onClick={() => setErrorsOpen((v) => !v)}
                className="text-xs underline underline-offset-2 text-primary"
                data-testid="btn-toggle-bob-errors"
              >
                {errorsOpen ? 'Hide' : 'Show'} {result.errors.length} row error{result.errors.length === 1 ? '' : 's'}
              </button>
              {errorsOpen && (
                <ul
                  data-testid="list-bob-csv-errors"
                  className="mt-2 max-h-48 space-y-1 overflow-y-auto rounded border border-border bg-background p-2 text-xs"
                >
                  {result.errors.map((e, i) => (
                    <li key={`${e.row}-${i}`} className="font-mono">
                      <span className="text-muted-foreground">row {e.row}:</span> {e.message}
                    </li>
                  ))}
                </ul>
              )}
            </div>
          )}
        </div>
      )}
    </motion.div>
  );
};


// =============================================================================
// Users admin tab — org_admin / super_admin only.
// Backend: src/routers/users.py (GET/POST/PATCH/DELETE /api/v1/users).
// =============================================================================

// Canonical role list — matches src/models/user.py::UserRole exactly.
// Role identifiers MUST stay in sync with the backend enum.
// Single source of truth for every role identifier the system recognises.
// `value` MUST match the backend UserRole enum (src/models/user.py) exactly.
// `audience`, `responsibilities`, and `permissions` come from the role taxonomy
// shipped with the V&R spec — used by the in-page role-info card so admins can
// see what they're granting before they click Save.
type RoleDef = {
  value: string;
  label: string;
  audience: string;
  responsibilities: string;
  permissions: string;
  isSystemActor?: boolean;  // true → flag the row as "do not assign to humans"
  /** 'staffing' = a Staffing-division role; absent = a Services role.
   *  org_admin / super_admin fit either division. */
  division?: 'staffing';
};

const ROLE_TAXONOMY: RoleDef[] = [
  {
    value: 'sales_rep',
    label: USER_ROLE_LABEL.sales_rep,
    audience: 'Account Executives, individual sellers',
    responsibilities: 'Own leads & opportunities; capture activities; move stages; close-won/close-lost on their own deals.',
    permissions: 'Reads the whole organisation by default (since the 2026-08-12 region amendment). Narrow an individual with Data access below. Cannot access Approvals, AI Agents cockpit, or Settings.',
  },
  {
    value: 'pre_sales',
    label: USER_ROLE_LABEL.pre_sales,
    audience: 'Pre-sales / solution engineers',
    responsibilities: 'Support sellers on Developing+ opportunities (proposals, BAFO, technical fit); attend meetings; contribute to transcripts.',
    permissions: "Read/write opportunities they're paired with via sales_pairings; same data-access shape as sales_rep for their paired deals.",
  },
  {
    value: 'marketing_lead',
    label: USER_ROLE_LABEL.marketing_lead,
    audience: 'Marketing manager / demand-gen',
    responsibilities: 'Review AI MQL recommendations; approve/reject MQL on inbound leads; manage campaigns and source channels.',
    permissions: 'MQL approve/reject on any lead in the org; read-only access to opportunities.',
  },
  {
    value: 'sales_ops',
    label: USER_ROLE_LABEL.sales_ops,
    audience: 'RevOps, sales operations',
    responsibilities: 'Data hygiene, dedup resolution, migration, reconciliation reports; manage service offerings; tune AI agent thresholds.',
    permissions: 'Access to /migration/*, dedup tools, service offerings; can read reports across the org.',
  },
  {
    value: 'sales_manager',
    label: USER_ROLE_LABEL.sales_manager,
    audience: 'First-line sales managers',
    responsibilities: "Own forecast number for their team; reassign leads/deals; reach into reps' pipelines; review Delivery-vs-Forecast gap; manage GTM targets.",
    permissions: 'Reads the whole organisation by default; narrow an individual with Data access below. Upsert gtm_targets for the regions they can see; view /approvals queue.',
  },
  {
    value: 'exec',
    label: USER_ROLE_LABEL.exec,
    audience: 'CRO, CEO, executive leadership',
    responsibilities: 'Cross-org dashboards; QBR reviews; close-lost pattern briefs; org-wide rollups.',
    permissions: 'Read everything in the org; cannot write business records (read-mostly).',
  },
  {
    value: 'restricted_partner',
    label: USER_ROLE_LABEL.restricted_partner,
    audience: 'External partners / sister-company users on App-Stack pattern (FR-RC-03)',
    responsibilities: 'Limited collaboration on specifically allow-listed accounts only.',
    permissions: 'Hard-scoped to an explicit account allow-list. WARNING: there is no screen for granting those accounts yet, so this role currently sees nothing at all. Use Data access below to limit a normal role instead.',
  },
  {
    value: 'org_admin',
    label: USER_ROLE_LABEL.org_admin,
    audience: "Customer's StaffMind administrator",
    responsibilities: 'Manage users, roles, regions, org settings, integrations; manual Delivery snapshot CSV upload (FR-T-04 fallback); break-glass actions.',
    permissions: 'Full read/write within their own org; cannot cross org boundaries.',
  },
  {
    value: 'super_admin',
    label: USER_ROLE_LABEL.super_admin,
    audience: 'Pinacca platform team',
    responsibilities: 'Tenant provisioning, cross-org troubleshooting, schema-level operations.',
    permissions: 'Cross-org access; reserved for the platform vendor team.',
  },
  {
    value: 'delivery_pmo_user',
    label: USER_ROLE_LABEL.delivery_pmo_user,
    audience: 'Human PMO operator (delivery / hand-off lead)',
    responsibilities: 'Owns Delivery snapshot upload, lead-status / lead-source / region / service-offering catalogs, and delivery hand-off operations. Leadership-class read access to /reports, /forecasting, /revenue-attainment.',
    permissions: 'Cross-region read inside their org; can manage operational catalogs and Delivery snapshot ingest; cannot manage users or org settings.',
  },
  {
    value: 'delivery_pmo_system',
    label: USER_ROLE_LABEL.delivery_pmo_system,
    audience: 'System actor — not a human',
    responsibilities: 'The only role permitted to write bob_snapshots via the Delivery PMO integration (Iron Rule 3).',
    permissions: 'Service-account credential used by the nightly Delivery snapshot feed; do not assign to humans.',
    isSystemActor: true,
  },
  // ── Staffing division (2026-11-25) — offered only when Division = Staffing.
  {
    value: 'staffing_head',
    label: USER_ROLE_LABEL.staffing_head,
    audience: 'Head of the Talent Solutions division',
    responsibilities: 'Runs the Staffing team; sees every Staffing lead and opportunity; reassigns work; undoes a won position when one was recorded in error.',
    permissions: 'Talent Solutions only (Today leaderboard, Accounts, Contacts, Leads, Opportunities). Can delete Talent Solutions records. No access to Services data.',
    division: 'staffing',
  },
  {
    value: 'account_manager',
    label: USER_ROLE_LABEL.account_manager,
    audience: 'Talent Solutions salesperson who works client accounts',
    responsibilities: 'Builds relationships with hiring managers; creates and works leads; converts confirmed needs into opportunities.',
    permissions: 'Talent Solutions only. Creates and edits its accounts, contacts, leads and opportunities. No access to Services data.',
    division: 'staffing',
  },
  {
    value: 'recruiter',
    label: USER_ROLE_LABEL.recruiter,
    audience: 'Talent Solutions recruiter',
    responsibilities: 'Works the opportunities assigned to them and marks each position won or lost.',
    permissions: 'Talent Solutions only. Creates and edits its records. No access to Services data.',
    division: 'staffing',
  },
];

// Legacy alias kept so existing `ALL_ROLES.map(...)` callsites keep compiling.
const ALL_ROLES = ROLE_TAXONOMY;

const roleLabel = (value: string) =>
  ROLE_TAXONOMY.find((r) => r.value === value)?.label ?? value;

const roleDef = (value: string): RoleDef | undefined =>
  ROLE_TAXONOMY.find((r) => r.value === value);

/** Mirrors src/core/division.py `role_fits_division`. */
const roleFitsDivision = (value: string, division: 'services' | 'staffing'): boolean => {
  if (value === 'org_admin' || value === 'super_admin') return true;
  const isStaffingRole = roleDef(value)?.division === 'staffing';
  return division === 'staffing' ? isStaffingRole : !isStaffingRole;
};

/**
 * What one person may see, in a chip.
 *
 * Three states, and the third is the one worth being careful about: NO regions
 * selected means EVERY region, not none. Rendering a bare "0 regions" would
 * say the exact opposite of what the row means, so the unrestricted case says
 * "Org-wide" in words and the count only ever appears when it is a real limit.
 */
const DataAccessChip = ({
  scope,
  regionCount,
}: {
  scope?: string;
  regionCount: number;
}) => {
  const ownOnly = scope === 'own';
  if (!ownOnly && regionCount === 0) {
    return <span className="text-xs text-muted-foreground">Org-wide</span>;
  }
  return (
    <div className="flex flex-wrap items-center gap-1">
      {ownOnly && (
        <Badge variant="outline" className="border-amber-500/40 text-amber-700">
          Own records
        </Badge>
      )}
      {regionCount > 0 && (
        <Badge variant="outline" className="border-sky-500/40 text-sky-700">
          {regionCount} region{regionCount === 1 ? '' : 's'}
        </Badge>
      )}
    </div>
  );
};

// Admin-only roles that count toward the "Administrators" stat card.
const ADMIN_ROLES = new Set(['org_admin', 'super_admin']);

// Two-letter initials for the avatar bubble.
const initialsOf = (first: string, last: string): string =>
  `${first?.[0] ?? ''}${last?.[0] ?? ''}`.toUpperCase() || '??';

// Deterministic background color per role so two users with the same role
// have matching avatars — quick visual scan of "who's an admin / sales rep".
const avatarTintForRole = (role: string): string => {
  switch (role) {
    case 'org_admin':
    case 'super_admin':         return 'bg-amber-500/20 text-amber-700';
    case 'exec':                return 'bg-rose-500/20 text-rose-700';
    case 'sales_manager':       return 'bg-blue-500/20 text-blue-700';
    case 'sales_ops':           return 'bg-cyan-500/20 text-cyan-700';
    case 'marketing_lead':      return 'bg-violet-500/20 text-violet-700';
    case 'pre_sales':           return 'bg-teal-500/20 text-teal-700';
    case 'delivery_pmo_user':   return 'bg-indigo-500/20 text-indigo-700';
    case 'delivery_pmo_system': return 'bg-slate-500/20 text-slate-700';
    case 'restricted_partner':  return 'bg-zinc-500/20 text-zinc-700';
    default:                    return 'bg-primary/15 text-primary';
  }
};

// Inline reference card that shows what a role is for. Renders below the
// Role dropdown in UserEditDialog and inside the role badge popover in the
// table, so admins see the audience + responsibilities + key permissions at
// the moment they're choosing or auditing a role.
const RoleInfoCard = ({ roleValue }: { roleValue: string }) => {
  const def = roleDef(roleValue);
  if (!def) return null;
  return (
    <div
      className="mt-2 space-y-2 rounded-md border border-border bg-muted/30 p-3 text-xs"
      data-testid={`role-info-${def.value}`}
    >
      <div className="flex items-center justify-between gap-2">
        <div className="font-semibold text-foreground">{def.label}</div>
        {def.isSystemActor && (
          <Badge variant="outline" className="border-amber-500/40 bg-amber-500/10 text-amber-700">
            <ShieldAlert className="mr-1 h-3 w-3" /> System actor — do not assign to humans
          </Badge>
        )}
      </div>
      <div>
        <div className="text-xs font-semibold uppercase tracking-wider text-muted-foreground">Audience</div>
        <div className="text-foreground/90">{def.audience}</div>
      </div>
      <div>
        <div className="text-xs font-semibold uppercase tracking-wider text-muted-foreground">Core responsibilities</div>
        <div className="text-foreground/90">{def.responsibilities}</div>
      </div>
      <div>
        <div className="text-xs font-semibold uppercase tracking-wider text-muted-foreground">Key permissions / scope</div>
        <div className="text-foreground/90">{def.permissions}</div>
      </div>
    </div>
  );
};

// Compact stat card matching the screenshot layout.
// Lists every user in approval_status='pending' and offers approve / reject
// actions. Sits under the Pending Approvals sub-tab. Calls back to onChange
// after any decision so the parent re-fetches the directory + counts.
const PendingApprovalsQueue = ({ onChange }: { onChange: () => void }) => {
  const [reloadKey, setReloadKey] = useState(0);
  const state = useRemoteData<UserDetail[]>(
    ['users', 'pending', reloadKey],
    () => UsersApi.pending() as Promise<UserDetail[]>,
    { isEmpty: (d) => !d || d.length === 0 },
  );

  // Confirmation dialog state. We don't approve/reject blindly — the admin
  // confirms in a small dialog so they can attach a note.
  const [decision, setDecision] = useState<
    | { kind: 'approve'; user: UserDetail }
    | { kind: 'reject';  user: UserDetail }
    | null
  >(null);
  const [notes, setNotes] = useState('');
  // THE ROLE BEING GRANTED, chosen explicitly on every approval.
  //
  // Approve used to send only `notes`, so the account kept whatever `role`
  // it was carrying — and for a directory sign-in that is the PLACEHOLDER the
  // application assigned (sales_rep), not anything the person asked for. An
  // admin reading "Marketing Lead" in the Requested role column and clicking
  // Approve granted sales_rep, which since the 2026-08-12 amendment reads the
  // whole org's pipeline. The screen said one thing and the grant did another.
  //
  // Seeded from `requested_role` when there is one, so the common case is a
  // single confirming glance — but it is a real control the admin can change,
  // never a silent default, because the request is a request (005 §6: the
  // approval surface must resist rubber-stamping).
  const [grantRole, setGrantRole] = useState('');
  const approveGuard = useFieldGuard<'grantRole'>();
  const [submitting, setSubmitting] = useState(false);

  const refresh = () => {
    setReloadKey((k) => k + 1);
    onChange();
  };

  const confirmDecision = async () => {
    if (!decision) return;
    // Answer the click rather than greying the button out (rule 12): a
    // disabled Confirm never says WHICH field is the problem. The guard
    // toasts, highlights the select and focuses it.
    if (decision.kind === 'approve' && !grantRole) {
      approveGuard.block('grantRole', 'Choose the role to grant before approving.');
      return;
    }
    setSubmitting(true);
    try {
      if (decision.kind === 'approve') {
        // Always send the role. Omitting it is what left the account on its
        // placeholder, so there is no "no change" branch here by design.
        await UsersApi.approve(decision.user.id, { notes, role: grantRole });
        toast.success(`${decision.user.full_name} approved as ${roleLabel(grantRole)}.`);
      } else {
        await UsersApi.reject(decision.user.id, { notes });
        toast.success(`${decision.user.full_name} rejected.`);
      }
      setDecision(null);
      setNotes('');
      refresh();
    } catch (e: unknown) {
      toast.error(e instanceof Error ? e.message : 'Decision failed.');
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <>
      <RemoteBoundary
        state={state}
        emptyTitle="No pending approvals"
        emptyMessage="When a user signs up via the registration form their account lands here for review. The queue is empty right now."
        loadingRows={3}
      >
        {(rows) => (
          <div className="space-y-3">
            <p className="text-xs text-muted-foreground">
              {rows.length} {rows.length === 1 ? 'account is' : 'accounts are'} awaiting approval.
              Approve to activate the account, or reject with a note explaining why.
            </p>
            <div className="overflow-x-auto rounded-lg border border-border">
              <table className="w-full text-sm">
                <thead className="bg-muted/40 text-xs uppercase text-muted-foreground">
                  <tr>
                    <th className="px-4 py-3 text-left">Applicant</th>
                    <th className="px-4 py-3 text-left">Email · Username</th>
                    <th className="px-4 py-3 text-left">Department / Title</th>
                    <th className="px-4 py-3 text-left">Requested role</th>
                    <th className="px-4 py-3 text-right">Decision</th>
                  </tr>
                </thead>
                <tbody>
                  {rows.map((u) => (
                    <tr key={u.id} className="border-t border-border" data-testid={`row-pending-${u.id}`}>
                      <td className="px-4 py-3">
                        <div className="flex items-center gap-3">
                          <Avatar className={`h-9 w-9 ${avatarTintForRole(u.role)}`}>
                            <AvatarFallback className="bg-transparent text-xs font-semibold">
                              {initialsOf(u.first_name, u.last_name)}
                            </AvatarFallback>
                          </Avatar>
                          <div className="min-w-0">
                            <div className="truncate font-medium">{u.full_name}</div>
                            <div className="truncate text-xs text-muted-foreground">
                              {u.work_location || '—'}
                            </div>
                          </div>
                        </div>
                      </td>
                      <td className="px-4 py-3">
                        <div className="text-foreground/90">{u.email}</div>
                        <div className="text-xs text-muted-foreground">@{u.username ?? '—'}</div>
                      </td>
                      <td className="px-4 py-3 text-xs">
                        <div className="text-foreground/90">{u.department || '—'}</div>
                        <div className="text-muted-foreground">{u.job_title || '—'}</div>
                      </td>
                      <td className="px-4 py-3">
                        <div className="flex flex-col items-start gap-1">
                          {/* THE REQUEST, never the placeholder.
                              This used to render `u.role`. For anybody
                              provisioned from the directory that value is a
                              placeholder the APPLICATION chose, shown under a
                              heading that says "Requested role" — so an admin
                              was told a stranger had asked to be a Sales Rep
                              when nobody had asked for anything, next to an
                              Approve button that grants org-wide access.
                              A blank prompts the question; a confident wrong
                              answer settles it. */}
                          {u.requested_role ? (
                            <Badge variant="outline">{roleLabel(u.requested_role)}</Badge>
                          ) : (
                            <span className="text-xs italic text-muted-foreground">
                              Not specified
                            </span>
                          )}
                          {u.requested_role_note && (
                            <span className="max-w-[16rem] text-xs text-muted-foreground">
                              “{u.requested_role_note}”
                            </span>
                          )}
                          {/* Surface a clear warning so the admin pauses before
                              approving an elevated request. org_admin grants
                              full read/write within the org; restricted_partner
                              gates external collaborators on App-Stack. */}
                          {(u.requested_role === 'org_admin' || u.requested_role === 'restricted_partner') && (
                            <Badge variant="outline" className="border-amber-500/40 bg-amber-500/10 text-amber-700">
                              <ShieldAlert className="mr-1 h-3 w-3" /> Elevated request
                            </Badge>
                          )}
                        </div>
                      </td>
                      <td className="px-4 py-3 text-right">
                        <div className="flex items-center justify-end gap-2">
                          <Button
                            size="sm"
                            variant="outline"
                            onClick={() => { setDecision({ kind: 'reject', user: u }); setNotes(''); }}
                            data-testid={`btn-reject-${u.id}`}
                          >
                            Reject
                          </Button>
                          <Button
                            size="sm"
                            onClick={() => {
                              setDecision({ kind: 'approve', user: u });
                              setNotes('');
                              // Seed from the request when there is one. When
                              // there is NOT, seed EMPTY rather than guessing —
                              // the admin has to choose, which is the whole
                              // point for somebody who never asked.
                              setGrantRole(u.requested_role ?? '');
                            }}
                            data-testid={`btn-approve-${u.id}`}
                          >
                            <CheckCircle2 className="mr-1.5 h-3.5 w-3.5" />
                            Approve
                          </Button>
                        </div>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        )}
      </RemoteBoundary>

      <Dialog open={!!decision} onOpenChange={(o) => !o && setDecision(null)}>
        <DialogContent className="max-w-md">
          <DialogHeader>
            <DialogTitle>
              {decision?.kind === 'approve' ? 'Approve' : 'Reject'} {decision?.user.full_name}?
            </DialogTitle>
          </DialogHeader>
          <div className="space-y-3 text-sm">
            <p className="text-muted-foreground">
              {decision?.kind === 'approve' ? (
                <>This will mark the account <strong>approved</strong> and active.
                The user will be able to sign in immediately with the password they registered.</>
              ) : (
                <>This will mark the account <strong>rejected</strong> and inactive.
                The user will see a clear rejection message on their next sign-in attempt.</>
              )}
            </p>
            {decision?.kind === 'approve' && (
              <div>
                <label className="text-xs font-medium text-muted-foreground" htmlFor="grant-role">
                  Role to grant
                </label>
                <select
                  id="grant-role"
                  value={grantRole}
                  onChange={(e) => setGrantRole(e.target.value)}
                  data-testid="select-grant-role"
                  {...approveGuard.mark('grantRole')}
                  className={cn(
                    'mt-1 h-9 w-full rounded-md border border-input bg-background px-2 text-sm',
                    // The classes come from the constant via bad(), never
                    // spelled out here — it has to beat the field's own
                    // focus: variant (useFieldGuard.test.tsx pins this).
                    approveGuard.bad('grantRole'),
                  )}
                >
                  <option value="">Select a role…</option>
                  {ALL_ROLES.map((r) => (
                    <option key={r.value} value={r.value}>{r.label}</option>
                  ))}
                </select>
                <p className="mt-1 text-[11px] text-muted-foreground">
                  {decision.user.requested_role
                    ? <>They asked for <strong>{roleLabel(decision.user.requested_role)}</strong>. Change it if that isn’t right — a request is not a grant.</>
                    : <>They didn’t say what they need, so there is nothing to pre-fill. Pick the role this person should actually have.</>}
                </p>
              </div>
            )}
            <div>
              <label className="text-xs font-medium text-muted-foreground">
                Note (optional, max 2000 chars){decision?.kind === 'reject' ? ' — strongly recommended' : ''}
              </label>
              <textarea
                value={notes}
                onChange={(e) => setNotes(e.target.value)}
                maxLength={2000}
                rows={3}
                className="mt-1 w-full rounded-md border border-input bg-background px-3 py-2 text-sm"
                placeholder={decision?.kind === 'reject' ? 'Reason for rejection (visible to admins only)' : 'Welcome note (optional)'}
              />
            </div>
          </div>
          <DialogFooter>
            <Button variant="ghost" onClick={() => setDecision(null)} disabled={submitting}>Cancel</Button>
            <Button
              variant={decision?.kind === 'reject' ? 'destructive' : 'default'}
              onClick={confirmDecision}
              disabled={submitting}
              data-testid="btn-confirm-decision"
            >
              {submitting
                ? 'Saving…'
                : decision?.kind === 'approve' ? 'Confirm approval' : 'Confirm rejection'}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </>
  );
};

const UsersAdminTab = () => {
  const { user: actor } = useAuth();
  const [dialogOpen, setDialogOpen] = useState(false);
  const [editingId, setEditingId] = useState<string | null>(null);
  const [reloadKey, setReloadKey] = useState(0);
  const [search, setSearch] = useState('');
  const [statusFilter, setStatusFilter] = useState<'all' | 'active' | 'inactive'>('all');
  const [roleFilter, setRoleFilter] = useState<string>('all');
  // Deep-linkable, because the admin notification sends people straight here.
  // Landing on System Users from a "somebody needs a role" notification shows
  // the one tab that deliberately excludes them — the click would look broken.
  const usersLocation = useLocation();
  const [innerTab, setInnerTab] = useState<'system' | 'pending'>(
    new URLSearchParams(usersLocation.search).get('tab') === 'pending'
      ? 'pending'
      : 'system',
  );
  const [deactivating, setDeactivating] = useState<UserDirectoryItem | null>(null);

  const state = useRemoteData<UserDirectoryItem[]>(
    ['users', 'directory', 'admin', reloadKey],
    () =>
      UsersApi.directory({
        include_inactive: true,
        include_restricted: true,
      }) as Promise<UserDirectoryItem[]>,
    { isEmpty: (d) => !d || d.length === 0 },
  );

  const openCreate = () => { setEditingId(null); setDialogOpen(true); };
  const openEdit = (id: string) => { setEditingId(id); setDialogOpen(true); };
  const refresh = () => setReloadKey((k) => k + 1);

  const handleDeactivate = async () => {
    if (!deactivating) return;
    try {
      await UsersApi.deactivate(deactivating.id);
      toast.success(`${deactivating.full_name} deactivated.`);
      setDeactivating(null);
      refresh();
    } catch (e: unknown) {
      toast.error(e instanceof Error ? e.message : 'Deactivate failed.');
    }
  };

  return (
    <div className="space-y-6">
      {/* Header */}
      <div className="flex items-start justify-between gap-4">
        <div className="space-y-1">
          <h2 className="text-2xl font-bold tracking-tight">User Management</h2>
          <p className="text-sm text-muted-foreground">
            Manage user profiles, roles, and access permissions
          </p>
        </div>
        <Button onClick={openCreate} data-testid="btn-create-user">
          <Plus className="mr-1.5 h-4 w-4" /> Create User
        </Button>
      </div>

      <RemoteBoundary
        state={state}
        emptyTitle="No users yet"
        emptyMessage="Add your first user with the button above."
      >
        {(rows) => {
          // Count of registrations awaiting a decision — drives the badge on
          // the Pending Approvals sub-tab.
          const isPending = (u: UserDirectoryItem) => u.approval_status === 'pending';
          const pendingCount = rows.filter(isPending).length;

          // SYSTEM USERS EXCLUDES ANYONE STILL WAITING.
          //
          // A directory-provisioned user is `is_active = true` before anybody
          // approves them — deliberately, because they need a session in order
          // to be TOLD they have no role. The consequence here is that
          // filtering on `is_active` alone listed them among the working
          // accounts, with a green Active pill and a role they had not been
          // granted, while the same person sat in the queue below awaiting
          // approval. They belong in exactly one of the two tabs.
          const systemRows = rows.filter((u) => !isPending(u));
          const total = systemRows.length;
          const active = systemRows.filter((u) => u.is_active).length;
          const inactive = total - active;
          const admins = systemRows.filter((u) => ADMIN_ROLES.has(u.role)).length;

          // Apply search + filters to produce the visible rows.
          const needle = search.trim().toLowerCase();
          const filtered = systemRows.filter((u) => {
            if (statusFilter === 'active' && !u.is_active) return false;
            if (statusFilter === 'inactive' && u.is_active) return false;
            if (roleFilter !== 'all' && u.role !== roleFilter) return false;
            if (!needle) return true;
            return (
              u.email.toLowerCase().includes(needle) ||
              u.full_name.toLowerCase().includes(needle) ||
              roleLabel(u.role).toLowerCase().includes(needle)
            );
          });

          return (
            <Tabs
              value={innerTab}
              onValueChange={(v) => setInnerTab(v as 'system' | 'pending')}
              className="space-y-5"
            >
              <TabsList>
                <TabsTrigger value="system" data-testid="tab-system-users">
                  <UsersIcon className="mr-2 h-4 w-4" />
                  System Users
                  <TabsCount>{total}</TabsCount>
                </TabsTrigger>
                <TabsTrigger value="pending" data-testid="tab-pending-approvals">
                  <ShieldCheck className="mr-2 h-4 w-4" />
                  Pending Approvals
                  {/* A to-do, not a total — loud while it is non-zero. */}
                  <TabsCount tone={pendingCount > 0 ? 'attention' : 'neutral'}>
                    {pendingCount}
                  </TabsCount>
                </TabsTrigger>
              </TabsList>

              <TabsContent value="system" className="space-y-5">
                {/* Stat cards */}
                <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
                  <MetricCard label="Total Users" value={total} icon={UsersIcon} tone="primary" />
                  <MetricCard label="Active Users" value={active} icon={UserCheck} tone="success" />
                  <MetricCard label="Inactive Users" value={inactive} icon={UserX} tone="neutral" />
                  <MetricCard label="Administrators" value={admins} icon={ShieldCheck} tone="warning" />
                </div>

                {/* Search + filters */}
                <div className="flex flex-col gap-3 sm:flex-row sm:items-center">
                  <div className="relative flex-1">
                    <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-muted-foreground" />
                    <Input
                      placeholder="Search by name, email, or role..."
                      value={search}
                      onChange={(e) => setSearch(e.target.value)}
                      className="pl-9"
                      data-testid="input-search-users"
                    />
                  </div>
                  <Select value={statusFilter} onValueChange={(v) => setStatusFilter(v as 'all' | 'active' | 'inactive')}>
                    <SelectTrigger className="w-full sm:w-[150px]" data-testid="select-status-filter">
                      <SelectValue placeholder="All Statuses" />
                    </SelectTrigger>
                    <SelectContent>
                      <SelectItem value="all">All Statuses</SelectItem>
                      <SelectItem value="active">Active only</SelectItem>
                      <SelectItem value="inactive">Inactive only</SelectItem>
                    </SelectContent>
                  </Select>
                  <Select value={roleFilter} onValueChange={setRoleFilter}>
                    <SelectTrigger className="w-full sm:w-[180px]" data-testid="select-role-filter">
                      <SelectValue placeholder="All Roles" />
                    </SelectTrigger>
                    <SelectContent>
                      <SelectItem value="all">All Roles</SelectItem>
                      {ALL_ROLES.map((r) => (
                        <SelectItem key={r.value} value={r.value}>{r.label}</SelectItem>
                      ))}
                    </SelectContent>
                  </Select>
                  <span className="text-xs text-muted-foreground sm:ml-1" data-testid="users-result-count">
                    {filtered.length} {filtered.length === 1 ? 'user' : 'users'}
                  </span>
                </div>

                {/* Table */}
                <div className="overflow-x-auto rounded-lg border border-border">
                  <table className="w-full text-sm">
                    <thead className="bg-muted/40 text-xs uppercase text-muted-foreground">
                      <tr>
                        <th className="px-4 py-3 text-left">User</th>
                        <th className="px-4 py-3 text-left">Email</th>
                        <th className="px-4 py-3 text-left">Role</th>
                        <th className="px-4 py-3 text-left">Status</th>
                        <th className="px-4 py-3 text-left">Data access</th>
                        <th className="px-4 py-3 text-right">Actions</th>
                      </tr>
                    </thead>
                    <tbody>
                      {filtered.length === 0 && (
                        <tr>
                          <td colSpan={5} className="px-4 py-10 text-center text-sm text-muted-foreground">
                            No users match the current filters.
                          </td>
                        </tr>
                      )}
                      {filtered.map((u) => {
                        const isSelf = u.id === actor?.id;
                        return (
                          <tr
                            key={u.id}
                            className="border-t border-border transition-colors hover:bg-muted/30"
                            data-testid={`row-user-${u.id}`}
                          >
                            <td className="px-4 py-3">
                              <div className="flex items-center gap-3">
                                <Avatar className={`h-9 w-9 ${avatarTintForRole(u.role)}`}>
                                  <AvatarFallback className="bg-transparent text-xs font-semibold">
                                    {initialsOf(u.first_name, u.last_name)}
                                  </AvatarFallback>
                                </Avatar>
                                <div className="min-w-0">
                                  <div className="truncate font-medium">{u.full_name}</div>
                                  <div className="truncate text-xs text-muted-foreground">
                                    @{u.email.split('@')[0]}
                                  </div>
                                </div>
                              </div>
                            </td>
                            <td className="px-4 py-3 text-muted-foreground">{u.email}</td>
                            <td className="px-4 py-3">
                              <HoverCard openDelay={150} closeDelay={50}>
                                <HoverCardTrigger asChild>
                                  <button
                                    type="button"
                                    className="rounded focus:outline-none focus:ring-2 focus:ring-ring"
                                    data-testid={`role-badge-${u.id}`}
                                    aria-label={`View permissions for ${roleLabel(u.role)}`}
                                  >
                                    <Badge variant="outline" className="cursor-help">{roleLabel(u.role)}</Badge>
                                  </button>
                                </HoverCardTrigger>
                                <HoverCardContent className="w-96 p-0" align="start">
                                  <RoleInfoCard roleValue={u.role} />
                                </HoverCardContent>
                              </HoverCard>
                              {u.division === 'staffing' && (
                                <Badge className="ml-1.5 bg-violet-500/15 text-violet-700 hover:bg-violet-500/15 dark:text-violet-300" data-testid={`division-badge-${u.id}`}>
                                  Staffing
                                </Badge>
                              )}
                            </td>
                            <td className="px-4 py-3">
                              {u.is_active ? (
                                <Badge className="bg-emerald-500/15 text-emerald-700 hover:bg-emerald-500/15">
                                  ● Active
                                </Badge>
                              ) : (
                                <Badge variant="outline" className="text-muted-foreground">
                                  ○ Inactive
                                </Badge>
                              )}
                            </td>
                            {/* Data access, so the roster answers "who is
                                narrowed" without opening every row. `0` regions
                                means EVERY region, so it is rendered in words —
                                printing "0 regions" would read as a lockout. */}
                            <td className="px-4 py-3">
                              <DataAccessChip
                                scope={u.data_scope}
                                regionCount={u.access_region_count ?? 0}
                              />
                            </td>
                            <td className="px-4 py-3 text-right">
                              <div className="flex items-center justify-end gap-1">
                                <Button
                                  variant="ghost"
                                  size="icon"
                                  className="h-8 w-8"
                                  onClick={() => openEdit(u.id)}
                                  data-testid={`btn-edit-user-${u.id}`}
                                  aria-label={`Edit ${u.full_name}`}
                                >
                                  <Pencil className="h-4 w-4" />
                                </Button>
                                <Button
                                  variant="ghost"
                                  size="icon"
                                  className="h-8 w-8 text-destructive hover:text-destructive disabled:opacity-40"
                                  onClick={() => setDeactivating(u)}
                                  disabled={isSelf || !u.is_active}
                                  data-testid={`btn-deactivate-user-${u.id}`}
                                  aria-label={`Deactivate ${u.full_name}`}
                                >
                                  <Trash2 className="h-4 w-4" />
                                </Button>
                              </div>
                            </td>
                          </tr>
                        );
                      })}
                    </tbody>
                  </table>
                </div>
              </TabsContent>

              <TabsContent value="pending" className="space-y-4">
                <PendingApprovalsQueue onChange={refresh} />
              </TabsContent>
            </Tabs>
          );
        }}
      </RemoteBoundary>

      {/* Deactivation confirm */}
      <Dialog open={!!deactivating} onOpenChange={(o) => !o && setDeactivating(null)}>
        <DialogContent className="max-w-sm">
          <DialogHeader>
            <DialogTitle>Deactivate {deactivating?.full_name}?</DialogTitle>
          </DialogHeader>
          <p className="text-sm text-muted-foreground">
            This user will no longer be able to sign in. Their owned records stay assigned to them
            until you reassign via the Pairings or Handoff flow. You can reactivate them later from
            the Edit dialog.
          </p>
          <DialogFooter>
            <Button variant="outline" onClick={() => setDeactivating(null)}>Cancel</Button>
            <Button variant="destructive" onClick={handleDeactivate} data-testid="btn-confirm-deactivate">
              <Trash2 className="mr-1.5 h-4 w-4" /> Deactivate
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      <UserEditDialog
        open={dialogOpen}
        onOpenChange={setDialogOpen}
        userId={editingId}
        actorUserId={actor?.id}
        actorRegionId={actor?.region_id ?? ''}
        onSaved={() => {
          setDialogOpen(false);
          refresh();
        }}
      />
    </div>
  );
};

// Admin-side create/edit user dialog.
//
// Field layout mirrors the public Register form (LoginModal → RegisterView)
// so the admin captures the same profile shape: Full Name + Email +
// Username + Mobile + Department + Job Title + Role + Work Location.
//
// Two intentional differences from Register:
//   1. No password fields — admin doesn't pick the user's password.
//      Admin-created users either sign in via SSO or use Forgot-Password
//      to set their own password.
//   2. Admin-only extras at the bottom: Region ID + Active / Locked /
//      Restricted-Partner toggles.
//
// Admin-created users land in approval_status='approved' + is_active=true
// (no pending queue). The backend handles that automatically.
//
// When `userId` is null this is a create form; otherwise we fetch the
// user and pre-fill an edit form.
// Exported for tests (same pattern as RevenueAttainment's CockpitBody) — the
// Settings page itself is far too large to mount in a unit test.
export const UserEditDialog = ({
  open,
  onOpenChange,
  userId,
  actorUserId,
  actorRegionId,
  onSaved,
}: {
  open: boolean;
  onOpenChange: (v: boolean) => void;
  userId: string | null;
  actorUserId?: string;
  actorRegionId: string;
  onSaved: () => void;
}) => {
  const isEdit = userId !== null;
  const isSelf = isEdit && userId === actorUserId;
  const guard = useFieldGuard<'fullName' | 'email' | 'username' | 'password' | 'confirm' | 'region' | 'accessRegions' | 'hireDate' | 'reportsTo'>();

  // Profile fields — same set as the public Register form.
  const [fullName, setFullName] = useState('');
  const [email, setEmail] = useState('');
  const [username, setUsername] = useState('');
  // `usernameTouched` tracks whether the user has manually edited the
  // Username field. If false, the field auto-derives from the email
  // local-part (e.g. "skoonisetty@pinacca.com" → "skoonisetty") so
  // admins don't have to think about format rules.
  const [usernameTouched, setUsernameTouched] = useState(false);
  const [mobile, setMobile] = useState('');
  const [department, setDepartment] = useState('');
  const [jobTitle, setJobTitle] = useState('');
  const [workLocation, setWorkLocation] = useState('');
  const [role, setRole] = useState('sales_rep');
  // Business division (lib/division.ts). Services by default — the same user
  // an administrator always created. Staffing offers the Staffing roles.
  const [division, setDivision] = useState<'services' | 'staffing'>('services');
  // The divisions the organisation has — only these are offered below (0112).
  const { enabled: orgDivisions } = useDivision();
  const servicesOn = orgDivisions.includes('services');
  // Optional initial password (create flow only). When both are blank the
  // backend leaves password_hash NULL and the user must use Forgot-Password
  // (or SSO) to set one before signing in. Never shown on edit — admin
  // doesn't reset passwords directly; user does it via the reset flow.
  const [password, setPassword] = useState('');
  const [confirmPassword, setConfirmPassword] = useState('');
  // Admin-only extras.
  const [regionId, setRegionId] = useState(actorRegionId);
  // Inline "+ Add new region" from the picker — an org whose regions aren't
  // set up yet can create one here instead of dead-ending on user creation.
  const [showNewRegion, setShowNewRegion] = useState(false);
  const [regionReloadKey, setRegionReloadKey] = useState(0);
  const [isActive, setIsActive] = useState(true);
  const [isLocked, setIsLocked] = useState(false);
  const [isRestrictedPartner, setIsRestrictedPartner] = useState(false);
  // PER-USER DATA ACCESS. `accessRegionIds` EMPTY means every region, not
  // none — the control says so in words, because a blank multi-select reads
  // as a lockout to anyone who has not read the backend.
  const [dataScope, setDataScope] = useState<'organization' | 'own'>('organization');
  const [accessRegionIds, setAccessRegionIds] = useState<string[]>([]);
  // AE RAMP (0113) — Talent Solutions only. '' = not set. `initial*` is what
  // the server holds, so an edit sends a key ONLY when it changed: on PATCH a
  // missing key leaves the column alone and an explicit null clears it.
  const [hireDate, setHireDate] = useState('');
  const [reportsTo, setReportsTo] = useState('');
  const [initialHireDate, setInitialHireDate] = useState('');
  const [initialReportsTo, setInitialReportsTo] = useState('');
  const [managerOptions, setManagerOptions] = useState<UserDirectoryItem[]>([]);
  const [managersError, setManagersError] = useState<string | null>(null);
  const [regionOptions, setRegionOptions] = useState<EntityOption[]>([]);
  const [regionsLoading, setRegionsLoading] = useState(false);
  const [regionsError, setRegionsError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const [loadError, setLoadError] = useState<string | null>(null);

  // Reset / load on open.
  useEffect(() => {
    if (!open) return;
    setLoadError(null);
    if (!isEdit) {
      setFullName(''); setEmail(''); setUsername(''); setUsernameTouched(false);
      setMobile(''); setDepartment(''); setJobTitle(''); setWorkLocation('');
      // A new person starts in a StaffMind the organisation HAS (Platform Admin,
      // 0112): Services when it is on, else Talent Solutions with its role.
      const startIn = servicesOn ? 'services' : 'staffing';
      setRole(startIn === 'staffing' ? 'recruiter' : 'sales_rep'); setRegionId(actorRegionId);
      setDivision(startIn);
      setIsActive(true); setIsLocked(false); setIsRestrictedPartner(false);
      setDataScope('organization'); setAccessRegionIds([]);
      setHireDate(''); setReportsTo(''); setInitialHireDate(''); setInitialReportsTo('');
      setPassword(''); setConfirmPassword('');
      return;
    }
    let cancelled = false;
    (async () => {
      try {
        const u = (await UsersApi.get(userId!)) as UserDetail;
        if (cancelled) return;
        // Re-combine first + last into the single Full Name field. On save
        // we'll split again — keeps the rest of the codebase (and the
        // database column) unchanged.
        setFullName(`${u.first_name} ${u.last_name}`.trim());
        setEmail(u.email);
        setUsername(u.username ?? '');
        setUsernameTouched(true);  // existing username — don't auto-derive over it
        setMobile(u.mobile_number ?? '');
        setDepartment(u.department ?? '');
        setJobTitle(u.job_title ?? '');
        setWorkLocation(u.work_location ?? '');
        setRole(u.role);
        setDivision(u.division === 'staffing' ? 'staffing' : 'services');
        setRegionId(u.region_id);
        setIsActive(u.is_active);
        setIsLocked(u.is_locked);
        setIsRestrictedPartner(u.is_restricted_partner);
        setDataScope(u.data_scope === 'own' ? 'own' : 'organization');
        setAccessRegionIds(u.access_region_ids ?? []);
        setHireDate(u.hire_date ?? ''); setInitialHireDate(u.hire_date ?? '');
        setReportsTo(u.reports_to_user_id ?? ''); setInitialReportsTo(u.reports_to_user_id ?? '');
      } catch (e: unknown) {
        if (!cancelled) {
          setLoadError(e instanceof Error ? e.message : 'Failed to load user.');
        }
      }
    })();
    return () => { cancelled = true; };
  }, [open, isEdit, userId, actorRegionId, servicesOn]);

  // Regions for the data-access multi-select. Fetched live, never hardcoded —
  // the same `Regions.list()` the shared RegionPicker reads, and it reloads on
  // `regionReloadKey` so a region created from the picker's "+ Add new region"
  // is immediately selectable here too rather than needing the dialog reopened.
  //
  // Deliberately NOT `loadRegionsFor`: that helper narrows the list to the
  // VIEWER's own region when the viewer is region-locked, which is right for
  // "which region does this record belong to" and wrong here. This control
  // decides what regions somebody ELSE may see, and only org admins reach it.
  useEffect(() => {
    if (!open) return;
    let cancelled = false;
    setRegionsLoading(true);
    setRegionsError(null);
    (async () => {
      try {
        const rows = await RegionsApi.list();
        if (cancelled) return;
        setRegionOptions(
          rows.map((r) => ({
            id: r.id,
            label: r.name,
            sublabel: r.code,
          })),
        );
      } catch (e: unknown) {
        if (!cancelled) setRegionsError(formatApiError(e, 'Could not load regions.'));
      } finally {
        if (!cancelled) setRegionsLoading(false);
      }
    })();
    return () => { cancelled = true; };
  }, [open, regionReloadKey]);

  // "Reports to" candidates — the same admin directory the Users tab lists
  // (`Users.directory`), not a second roster. Only fetched for Talent
  // Solutions, the one division that has the field.
  useEffect(() => {
    if (!open || division !== 'staffing') return;
    let cancelled = false;
    setManagersError(null);
    (async () => {
      try {
        const rows = await UsersApi.directory({ include_inactive: true });
        if (!cancelled) setManagerOptions(rows ?? []);
      } catch (e: unknown) {
        if (!cancelled) setManagersError(formatApiError(e, 'Could not load the people list.'));
      }
    })();
    return () => { cancelled = true; };
  }, [open, division]);

  const isStaffingDivision = division === 'staffing';
  // Active, approved people other than this user. A manager already on record
  // who has since been deactivated is still listed (marked), so the form never
  // silently shows "Nobody" for a value the server still holds.
  const managerChoices = managerOptions.filter(
    (u) =>
      u.id !== userId &&
      ((u.is_active && u.approval_status !== 'pending') || u.id === reportsTo),
  );
  const tenure = tenureLine(hireDate);

  // An administrator cannot be narrowed — the server refuses it (403), because
  // the restriction would take away the very screens needed to undo it. The
  // controls are hidden rather than disabled: a greyed box invites the question
  // "why can't I?", and the honest answer is "this does not apply to this role".
  const canRestrictAccess = role !== 'org_admin' && role !== 'super_admin';

  // Sanitize anything pasted/typed into the Username field down to the
  // server-side regex (`[A-Za-z0-9._-]+`). Spaces and unicode collapse to
  // a dot so "Srinivasa Rao Koonisetty" → "srinivasa.rao.koonisetty"
  // rather than failing validation on submit.
  const slugifyUsername = (s: string): string =>
    s
      .toLowerCase()
      .normalize('NFKD')
      .replace(/[̀-ͯ]/g, '')   // strip combining marks
      .replace(/[^a-z0-9._-]+/g, '.')    // any other char → dot
      .replace(/\.+/g, '.')              // collapse repeats
      .replace(/^[.-]+|[.-]+$/g, '');    // trim leading/trailing punctuation

  // Auto-derive the username from the email local-part whenever the user
  // hasn't manually overridden it. Stops the moment they type in the
  // Username field (usernameTouched=true).
  useEffect(() => {
    if (isEdit) return;          // editing — leave existing username alone
    if (usernameTouched) return; // user is hand-editing the field
    const local = email.split('@')[0] ?? '';
    setUsername(local ? slugifyUsername(local) : '');
  }, [email, isEdit, usernameTouched]);

  // Live validity for the Username field — surfaces inline instead of
  // (only) as a toast on submit.
  const usernameError =
    username && (username.length < 3 || !/^[a-zA-Z0-9._\-]+$/.test(username))
      ? 'At least 3 characters: letters, digits, dot, underscore, hyphen.'
      : undefined;

  // Split "Jane Doe" → first="Jane", last="Doe". Single-word names get
  // last_name='—' to satisfy the NOT NULL backend column. Matches the
  // same convention the /auth/register endpoint uses server-side.
  const splitName = (name: string): { first_name: string; last_name: string } => {
    const parts = name.trim().split(/\s+/);
    return parts.length > 1
      ? { first_name: parts[0], last_name: parts.slice(1).join(' ') }
      : { first_name: parts[0] || '', last_name: '—' };
  };

  const handleSave = async () => {
    if (!fullName.trim()) return guard.block('fullName', 'Full name is required.');
    if (!regionId.trim()) return guard.block('region', 'Region is required.');
    // Required on BOTH paths now that edit can change it — an emptied box used
    // to slip through here and then be silently ignored server-side.
    if (!email.trim()) return guard.block('email', 'Email is required.');
    // Match the username pattern enforced server-side (3+ chars, restricted charset).
    if (username && (username.length < 3 || !/^[a-zA-Z0-9._\-]+$/.test(username))) {
      return guard.block('username', 'Username must be at least 3 characters (letters, digits, dot, underscore, hyphen).');
    }
    // Password fields are optional in both create and edit.
    // - Create + empty → user must use Forgot Password / SSO to set one.
    // - Edit   + empty → existing password is left unchanged.
    // - Either flow + filled → validate strength + match before submit.
    if (password || confirmPassword) {
      if (password !== confirmPassword) {
        return guard.block('confirm', 'Passwords do not match.');
      }
      if (password.length < 12) {
        return guard.block('password', 'Password must be at least 12 characters.');
      }
      if (!/[A-Za-z]/.test(password) || !/\d/.test(password) || !/[!@#$%^&*()_+\-=\[\]{};:'",.<>/?\\|`~]/.test(password)) {
        return guard.block('password', 'Password must include letters, digits, and at least one special character.');
      }
    }
    // Mirrors the server's refusal (409) so it lands ON the control instead
    // of arriving as a toast with nowhere to point. The server still checks —
    // this is the half that tells the admin WHERE the problem is.
    if (
      canRestrictAccess &&
      accessRegionIds.length > 0 &&
      !accessRegionIds.includes(regionId)
    ) {
      return guard.block(
        'accessRegions',
        "Add this user's home region to the list, or change their home region — otherwise every record they create would be invisible to them.",
      );
    }
    // Mirrors the server's floor, so the refusal lands on the date box.
    if (isStaffingDivision && hireDate && hireDate < '1950-01-01') {
      return guard.block('hireDate', 'That hire date is too far back.');
    }
    guard.clear();

    // AE ramp fields exist for Talent Solutions only; a Services user never
    // sends them. Create sends what is set; edit sends a key only on change.
    const rampCreate: Pick<UserCreateBody, 'hire_date' | 'reports_to_user_id'> =
      isStaffingDivision
        ? {
            hire_date: hireDate || undefined,
            reports_to_user_id: reportsTo || undefined,
          }
        : {};
    const rampUpdate: Pick<UserUpdateBody, 'hire_date' | 'reports_to_user_id'> = {};
    if (isStaffingDivision) {
      if (hireDate !== initialHireDate) rampUpdate.hire_date = hireDate || null;
      if (reportsTo !== initialReportsTo) rampUpdate.reports_to_user_id = reportsTo || null;
    }

    const { first_name, last_name } = splitName(fullName);

    setSubmitting(true);
    try {
      if (isEdit) {
        const body: UserUpdateBody = {
          first_name, last_name,
          // `undefined` means "leave alone" server-side. An EMPTY string would
          // fail EmailStr validation with a 422 rather than clearing anything,
          // so an emptied box is treated as no change — the required-field guard
          // above already refuses a blank address outright.
          email: email.trim() || undefined,
          role,
          region_id: regionId,
          is_active: isActive,
          is_locked: isLocked,
          is_restricted_partner: isRestrictedPartner,
          // Empty string → server clears the column; missing → leave alone.
          // We always send (so admin can clear a field by emptying it).
          mobile_number: mobile,
          department,
          job_title: jobTitle,
          work_location: workLocation,
          // Only send password fields when the admin actually typed a
          // value — sending undefined leaves the existing hash alone.
          password: password || undefined,
          confirm_password: confirmPassword || undefined,
          // ALWAYS sent, including the empty array — that is how a restriction
          // is REMOVED. Sending `undefined` when nothing is selected would mean
          // "leave alone" server-side and make the restriction unclearable.
          // For a role that cannot be restricted we send the unrestricted
          // values, so demoting an admin's restriction is never implied.
          data_scope: canRestrictAccess ? dataScope : 'organization',
          access_region_ids: canRestrictAccess ? accessRegionIds : [],
          division,
          ...rampUpdate,
        };
        await UsersApi.update(userId!, body);
        toast.success(
          password ? 'User updated and password reset.' : 'User updated.',
        );
      } else {
        const body: UserCreateBody = {
          email,
          first_name, last_name,
          role,
          region_id: regionId,
          is_restricted_partner: isRestrictedPartner,
          username: username || undefined,
          mobile_number: mobile || undefined,
          department: department || undefined,
          job_title: jobTitle || undefined,
          work_location: workLocation || undefined,
          // Only send the password fields when the admin actually typed
          // a password. Sending empty strings would trigger the server's
          // strength validator and 422 the request.
          password: password || undefined,
          confirm_password: confirmPassword || undefined,
          data_scope: canRestrictAccess ? dataScope : 'organization',
          access_region_ids: canRestrictAccess ? accessRegionIds : [],
          division,
          ...rampCreate,
        };
        await UsersApi.create(body);
        toast.success(
          password
            ? 'User created with initial password.'
            : 'User created. They\'ll set a password via Forgot Password or SSO.',
        );
      }
      onSaved();
    } catch (e: unknown) {
      // Surface field-level pydantic errors when available.
      const err = e as {
        response?: { data?: { error?: {
          message?: string;
          details?: { fields?: Array<{ msg?: string }>; code?: string; field?: string };
        } } };
        message?: string;
      };
      const detail = err?.response?.data?.error?.details;
      // A duplicate address is a FIELD problem, so it goes through the guard —
      // which marks the input and prints the sentence under it. A bare toast
      // would say WHAT was wrong but never WHERE (CLAUDE.md rule 12).
      if (detail?.code === 'email_taken') {
        guard.block('email', 'That email already belongs to another user in this org.');
        return;
      }
      // AE-ramp refusals (self, a loop, an inactive manager, a date before
      // 1950) name their field — put the server's sentence on that control.
      const serverMsg = err?.response?.data?.error?.message ?? 'Save failed.';
      if (detail?.field === 'hire_date') {
        guard.block('hireDate', serverMsg);
        return;
      }
      if (detail?.field === 'reports_to_user_id') {
        guard.block('reportsTo', serverMsg);
        return;
      }
      const fieldMsg = detail?.fields?.[0]?.msg;
      toast.error(fieldMsg ?? err?.response?.data?.error?.message ?? err?.message ?? 'Save failed.');
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      {/* Cap at 90vh + flex column so the header (title) and footer
          (Save/Cancel) stay pinned while the long form body scrolls. */}
      <DialogContent className="max-w-lg max-h-[90vh] flex flex-col gap-3">
        <DialogHeader>
          <DialogTitle>{isEdit ? 'Edit User' : 'Add User'}</DialogTitle>
        </DialogHeader>

        {loadError && (
          <p className="text-sm text-destructive" data-testid="user-dialog-error">
            {loadError}
          </p>
        )}

        {/* autoComplete="off" on the form + per-field hints keeps the browser
            from autofilling the admin's own saved login into the new-user
            fields (esp. Username + Password). */}
        <form
          autoComplete="off"
          className="flex-1 overflow-y-auto pr-1 -mr-1 space-y-3"
          onSubmit={(e) => { e.preventDefault(); void handleSave(); }}
        >
          <AdminTextField
            label="Full name *" icon={User} value={fullName} onChange={setFullName}
            placeholder="e.g. Jane Doe" autoFocus testid="input-user-full-name"
            autoComplete="off"
            markProps={guard.mark('fullName')}
          />
          {/* Editable on edit since 2026-08-17. It was disabled with the label
              "cannot be changed", which was true of the API but left admins with
              no way to fix a wrong address — the only recourse was a direct
              database UPDATE. The helper states the consequence, because this is
              the address the person signs in with. */}
          <AdminTextField
            label={isEdit ? 'Work email *' : 'Work email *'}
            type="email" icon={Mail} value={email} onChange={setEmail}
            placeholder="e.g. user@pinacca.com" testid="input-user-email"
            autoComplete="off"
            helper={isEdit
              ? 'This is their sign-in address. Changing it changes how they log in; Microsoft sign-in keeps working.'
              : undefined}
            markProps={guard.mark('email')}
          />
          <AdminTextField
            label="Username"
            icon={IdCard}
            value={username}
            onChange={(v) => { setUsernameTouched(true); setUsername(v); }}
            transform={slugifyUsername}
            helper="Auto-derived from your email. Lowercase letters, digits, dot, underscore, hyphen — no spaces."
            /* Only the SERVER verdict prints. A guard refusal on this
               field highlights and toasts like every other field. */
            error={usernameError}
            markProps={guard.mark('username')}
            placeholder="e.g. jdoe"
            testid="input-user-username"
            autoComplete="off"
          />
          <AdminTextField
            label="Mobile number" icon={Phone} value={mobile} onChange={setMobile}
            placeholder="e.g. +1 555 123 4567" testid="input-user-mobile"
            autoComplete="off"
          />
          <div className="grid grid-cols-2 gap-3">
            <AdminTextField
              label="Department" icon={Building} value={department} onChange={setDepartment}
              placeholder="e.g. Sales" testid="input-user-department"
              autoComplete="off"
            />
            <AdminTextField
              label="Job title" icon={Briefcase} value={jobTitle} onChange={setJobTitle}
              placeholder="e.g. Account Executive" testid="input-user-job-title"
              autoComplete="off"
            />
          </div>

          <div>
            <label className="mb-1.5 block text-xs font-medium text-muted-foreground">Division *</label>
            <select
              className="h-10 w-full rounded-lg border border-input bg-background px-3 text-sm outline-none focus:ring-2 focus:ring-ring disabled:bg-muted/40"
              value={division}
              onChange={(e) => {
                const d = e.target.value === 'staffing' ? 'staffing' : 'services';
                setDivision(d);
                // Keep the role valid for the division: admins fit both; any
                // other role belongs to exactly one.
                const fits = roleFitsDivision(role, d);
                if (!fits) setRole(d === 'staffing' ? 'recruiter' : 'sales_rep');
              }}
              disabled={isSelf}
              data-testid="select-user-division"
            >
              {/* Only the divisions the organisation has (Platform Admin, 0112). A
                  person already in one that was turned off still shows it, so
                  the form never silently claims a different division. */}
              {(['services', 'staffing'] as const)
                .filter((d) => orgDivisions.includes(d) || d === division)
                .map((d) => (
                  <option key={d} value={d} disabled={!orgDivisions.includes(d)}>
                    {DIVISION_LABEL[d]}{orgDivisions.includes(d) ? '' : ' (turned off)'}
                  </option>
                ))}
            </select>
            <p className="mt-1 text-xs text-muted-foreground">
              {division === 'staffing'
                ? 'Uses the Staffing StaffMind — Staffing accounts, contacts, leads and opportunities only. Services data is not visible to them.'
                : 'Uses the Services StaffMind, exactly as today. Staffing data is not visible to them.'}
            </p>
          </div>

          <div>
            <label className="mb-1.5 block text-xs font-medium text-muted-foreground">Role *</label>
            <select
              className="h-10 w-full rounded-lg border border-input bg-background px-3 text-sm outline-none focus:ring-2 focus:ring-ring disabled:bg-muted/40"
              value={role}
              onChange={(e) => setRole(e.target.value)}
              disabled={isSelf}
              data-testid="select-user-role"
            >
              {ALL_ROLES.filter((r) => roleFitsDivision(r.value, division)).map((r) => (
                <option key={r.value} value={r.value}>{r.label}</option>
              ))}
            </select>
            {isSelf && (
              <p className="mt-1 text-xs text-muted-foreground">
                You cannot change your own role. Ask another admin.
              </p>
            )}
            <RoleInfoCard roleValue={role} />
          </div>

          {isStaffingDivision && (
            <div className="grid grid-cols-2 gap-3" data-testid="user-ae-ramp-fields">
              <div>
                <label htmlFor="user-hire-date" className="mb-1.5 block text-xs font-medium text-muted-foreground">
                  Hire date
                </label>
                <input
                  id="user-hire-date"
                  type="date"
                  value={hireDate}
                  onChange={(e) => setHireDate(e.target.value)}
                  data-testid="input-user-hire-date"
                  {...guard.mark('hireDate')}
                  className={cn(
                    'h-10 w-full rounded-lg border border-input bg-background px-3 text-sm outline-none focus:ring-2 focus:ring-ring',
                    guard.bad('hireDate'),
                  )}
                />
                <FieldError guard={guard} field="hireDate" />
                <p className="mt-1 text-xs text-muted-foreground" data-testid="user-hire-date-tenure">
                  {tenure ?? 'Sets their ramp cohort.'}
                </p>
              </div>
              <div>
                <label htmlFor="user-reports-to" className="mb-1.5 block text-xs font-medium text-muted-foreground">
                  Reports to
                </label>
                <select
                  id="user-reports-to"
                  value={reportsTo}
                  onChange={(e) => setReportsTo(e.target.value)}
                  data-testid="select-user-reports-to"
                  {...guard.mark('reportsTo')}
                  className={cn(
                    'h-10 w-full rounded-lg border border-input bg-background px-3 text-sm outline-none focus:ring-2 focus:ring-ring',
                    guard.bad('reportsTo'),
                  )}
                >
                  <option value="">— Nobody —</option>
                  {managerChoices.map((u) => (
                    <option key={u.id} value={u.id}>
                      {u.full_name}{u.is_active ? '' : ' (inactive)'}
                    </option>
                  ))}
                </select>
                <FieldError guard={guard} field="reportsTo" />
                <p className="mt-1 text-xs text-muted-foreground">
                  {managersError ?? 'Their manager, for the scorecard\'s "My team".'}
                </p>
              </div>
            </div>
          )}

          <AdminTextField
            label="Work location" icon={MapPin} value={workLocation} onChange={setWorkLocation}
            placeholder="e.g. Bengaluru, IN" testid="input-user-work-location"
            autoComplete="off"
          />

          {/* Password block — shown in BOTH create and edit modes.
              Create: leaving blank stores password_hash=NULL, so the user
                      must use Forgot-Password (or SSO) to sign in.
              Edit:   leaving blank leaves the existing password alone;
                      filling in resets it. Either way, blank = no change. */}
          <div className="rounded-md border border-border bg-muted/20 p-3 space-y-3">
            <div className="flex items-center justify-between">
              <p className="text-xs font-semibold uppercase tracking-wider text-muted-foreground">
                {isEdit ? 'Reset password — optional' : 'Initial password — optional'}
              </p>
              <p className="text-xs text-muted-foreground">
                {isEdit
                  ? 'Leave blank → password unchanged'
                  : 'Leave blank → user resets via Forgot Password'}
              </p>
            </div>
            <div className="grid grid-cols-2 gap-3">
              <AdminTextField
                label={isEdit ? 'New password' : 'Password'} type="password" icon={Lock}
                value={password} onChange={setPassword}
                placeholder="12+ chars, mix" testid="input-user-password"
                autoComplete="new-password"
                markProps={guard.mark('password')}
              />
              <AdminTextField
                label="Confirm password" type="password" icon={Lock}
                value={confirmPassword} onChange={setConfirmPassword}
                placeholder="Re-enter" testid="input-user-confirm-password"
                autoComplete="new-password"
                markProps={guard.mark('confirm')}
              />
            </div>
            <p className="text-xs text-muted-foreground">
              {isEdit
                ? "Resetting forces the user to sign in with this new password. They should change it on their next sign-in via the Forgot Password flow."
                : 'If you set a password here, share it with the user securely (a chat or in-person handoff — not email). The user should change it on first sign-in.'}
            </p>
          </div>

          {/* Admin-only fields below — region + activity flags. These are
              the two real differences from the public Register form. */}
          <div className="rounded-md border border-border bg-muted/20 p-3 space-y-3">
            <p className="text-xs font-semibold uppercase tracking-wider text-muted-foreground">
              Admin-only
            </p>
            <div>
              <label className="text-xs font-medium text-muted-foreground">Region *</label>
              {/* The shared RegionPicker (rule 12) — the same control the
                  Account, Deal and Opportunity forms use. This was a raw
                  "Region ID (UUID)" text box whose help text told the admin to
                  "copy from another user": it showed a UUID instead of a name,
                  couldn't be verified by eye, and on a fresh org there is no
                  other user to copy from. Region drives Iron-Rule-4 scoping,
                  so a mistyped one silently hands a rep the wrong book. */}
              {/* markGroup/badGroup, not mark/bad — this wraps a composite
                  control we don't own, so the ref still scrolls a refusal into
                  view but `aria-invalid` stays off the div (it belongs on a
                  real form control). Same shape as AccountQuickCreateModal. */}
              <div
                {...guard.markGroup('region')}
                className={cn('mt-1', guard.badGroup('region'))}
                data-testid="input-user-region-id"
              >
                <RegionPicker
                  value={regionId}
                  reloadKey={regionReloadKey}
                  onChange={(id) => { setRegionId(id); guard.clear(); }}
                  onAddNew={() => setShowNewRegion(true)}
                />
              </div>
              <FieldError guard={guard} field="region" />
              {/* The old help text here read "Sets what this user can see",
                  which has not been true for nine of the eleven roles since the
                  2026-08-12 amendment — region scoping fires only for pre_sales
                  and restricted_partner. What this field actually does, for
                  everyone, is decide where their new records are filed. The
                  seeing half now has its own control below. */}
              <p className="mt-1 text-xs text-muted-foreground">
                Where this user sits. Records they create are filed here.
              </p>
            </div>

            {canRestrictAccess && (
              <div className="space-y-3 border-t border-border pt-3">
                <div>
                  <label className="text-xs font-medium text-muted-foreground">
                    Data access
                  </label>
                  <div className="mt-1.5 space-y-1.5">
                    {([
                      ['organization', 'Organisation-wide', 'Sees every record in the organisation.'],
                      ['own', 'Only their own records', 'Sees accounts, contacts, leads and opportunities they own.'],
                    ] as const).map(([value, title, hint]) => (
                      <label
                        key={value}
                        className="flex cursor-pointer items-start gap-2 rounded-md border border-border p-2 text-sm hover:bg-muted/40"
                      >
                        <input
                          type="radio"
                          name="data-scope"
                          className="mt-0.5 h-4 w-4"
                          checked={dataScope === value}
                          onChange={() => setDataScope(value)}
                          data-testid={`radio-data-scope-${value}`}
                        />
                        <span>
                          <span className="font-medium">{title}</span>
                          <span className="block text-xs text-muted-foreground">{hint}</span>
                        </span>
                      </label>
                    ))}
                  </div>
                </div>

                <div>
                  <label className="text-xs font-medium text-muted-foreground">
                    Regions they can access
                  </label>
                  <div
                    {...guard.markGroup('accessRegions')}
                    className={cn('mt-1', guard.badGroup('accessRegions'))}
                    data-testid="input-user-access-regions"
                  >
                    <MultiSelectField
                      value={accessRegionIds}
                      onChange={(ids) => { setAccessRegionIds(ids); guard.clear(); }}
                      options={regionOptions}
                      loading={regionsLoading}
                      error={regionsError}
                      placeholder="All regions"
                      testid="multiselect-access-regions"
                    />
                  </div>
                  <FieldError guard={guard} field="accessRegions" />
                  {/* EMPTY MEANS ALL, and it has to be said. A blank
                      multi-select reads as "nothing selected, therefore
                      nothing", which is the opposite of what it does. */}
                  <p className="mt-1 text-xs text-muted-foreground">
                    {accessRegionIds.length === 0
                      ? 'No regions selected — this user can access every region.'
                      : `Limited to ${accessRegionIds.length} region${accessRegionIds.length === 1 ? '' : 's'}. Their home region must be one of them.`}
                  </p>
                </div>
              </div>
            )}
            <div className="space-y-2">
              <label className="flex items-center justify-between text-sm">
                <span>Active</span>
                <input
                  type="checkbox" className="h-4 w-4" checked={isActive}
                  onChange={(e) => setIsActive(e.target.checked)} disabled={isSelf}
                  data-testid="toggle-user-active"
                />
              </label>
              {isEdit && (
                <label className="flex items-center justify-between text-sm">
                  <span>Locked</span>
                  <input
                    type="checkbox" className="h-4 w-4" checked={isLocked}
                    onChange={(e) => setIsLocked(e.target.checked)}
                    data-testid="toggle-user-locked"
                  />
                </label>
              )}
              <label className="flex items-center justify-between text-sm">
                <span>Restricted partner (App-Stack overlay)</span>
                <input
                  type="checkbox" className="h-4 w-4" checked={isRestrictedPartner}
                  onChange={(e) => setIsRestrictedPartner(e.target.checked)}
                  data-testid="toggle-user-restricted-partner"
                />
              </label>
            </div>
          </div>
        </form>

        <DialogFooter>
          <Button variant="ghost" onClick={() => onOpenChange(false)} disabled={submitting}>
            Cancel
          </Button>
          <Button onClick={handleSave} disabled={submitting} data-testid="btn-save-user">
            <Save className="mr-2 h-4 w-4" /> {isEdit ? 'Save Changes' : 'Create User'}
          </Button>
        </DialogFooter>
      </DialogContent>

      {/* Shared quick-create (rule 12) — same modal the account/deal forms use.
          Creating a region selects it immediately and refreshes the picker. */}
      <RegionQuickCreateModal
        open={showNewRegion}
        onClose={() => setShowNewRegion(false)}
        onCreated={(r) => {
          setRegionReloadKey((k) => k + 1);
          setRegionId(r.id);
          guard.clear();
        }}
      />
    </Dialog>
  );
};

// AE ramp (0113): tenure = days since the hire date; cohorts Days 1–90 (0–90),
// Days 91–180, Days 181+. Display of date arithmetic only — the server derives
// the same from the stored date for every figure that counts.
const DAY_MS = 86_400_000;
const localIsoToday = (): string => {
  const d = new Date();
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
};
const tenureLine = (hireDate: string, today: string = localIsoToday()): string | null => {
  if (!/^\d{4}-\d{2}-\d{2}$/.test(hireDate)) return null;
  // Both parse as UTC midnight, so the difference is a whole number of days.
  const days = Math.round((Date.parse(today) - Date.parse(hireDate)) / DAY_MS);
  if (Number.isNaN(days)) return null;
  if (days < 0) {
    const n = -days;
    return `Starts in ${n} day${n === 1 ? '' : 's'}`;
  }
  const cohort = days <= 90 ? 'Days 1–90' : days <= 180 ? 'Days 91–180' : 'Days 181+';
  return `Day ${days} · cohort ${cohort}`;
};

// Icon-prefixed text field that mirrors the widget used inside LoginModal's
// RegisterView. Kept local to Settings.tsx so the two forms feel identical
// without forcing a shared component file. If a third form ever wants the
// same widget, extract this to components/ui/.
const AdminTextField = ({
  label, type = 'text', icon: Icon, value, onChange, placeholder, autoFocus, disabled, testid, autoComplete,
  helper, transform, error, markProps,
}: {
  label: string;
  type?: string;
  icon: typeof User;
  value: string;
  onChange: (v: string) => void;
  placeholder?: string;
  autoFocus?: boolean;
  disabled?: boolean;
  testid?: string;
  // Tell the browser what to do with autofill on this field. Defaults to
  // undefined (browser heuristic). Pass "new-password" on password inputs
  // for new/reset flows, "off" on text fields the admin is filling fresh.
  autoComplete?: string;
  /** Subtle hint shown below the field — explains format constraints. */
  helper?: string;
  /** Live transformer applied on every keystroke (e.g. slugify username). */
  transform?: (v: string) => string;
  /** A message that belongs ON SCREEN: an async or server-side verdict the
   *  user has no other way of learning ("that username is taken"). Paints the
   *  border and replaces `helper` below the field.
   *
   *  NOT for a submit refusal — those come through `markProps` from
   *  useFieldGuard and are deliberately not printed (see <FieldError>): the
   *  refusal already toasts, and a toast plus a border plus a paragraph is the
   *  same answer three times. */
  error?: string;
  /** Spread from useFieldGuard().mark(field) — lets a refused save highlight,
   *  focus and scroll to this field instead of only toasting at it. */
  markProps?: Record<string, unknown>;
}) => (
  <div>
    <label className="mb-1.5 block text-xs font-medium text-muted-foreground">{label}</label>
    <div className="relative">
      <Icon className="absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-muted-foreground" />
      <input
        type={type}
        value={value}
        onChange={(e) => onChange(transform ? transform(e.target.value) : e.target.value)}
        placeholder={placeholder}
        autoFocus={autoFocus}
        disabled={disabled}
        data-testid={testid}
        autoComplete={autoComplete}
        {...markProps}
        className={cn(
          'h-10 w-full rounded-lg border bg-background pl-9 pr-3 text-sm outline-none focus:ring-2 focus:ring-ring disabled:bg-muted/40',
          // Either source paints it. `error` is a visible verdict; aria-invalid
          // is a guarded refusal, which shows the border and says the rest in
          // the toast. Reading only `error` meant a refusal could not be
          // highlighted without also being printed.
          //
          // INVALID_FIELD rather than a copy of its classes, through cn() rather
          // than a template literal: the base sets `focus:ring-ring`
          // unconditionally, so the red ring has to WIN that merge instead of
          // sitting beside it and hoping the stylesheet order agrees.
          error || markProps?.['aria-invalid'] ? INVALID_FIELD : 'border-input',
        )}
      />
    </div>
    {(error || helper) && (
      <p className={`mt-1 text-xs ${error ? 'text-destructive' : 'text-muted-foreground'}`}>
        {error ?? helper}
      </p>
    )}
  </div>
);

// ─── Lead Statuses tab (Phase 1 thin-slice of Leads redesign) ──────────────
//
// Admin-editable display attributes for the backend LeadStatus enum.
// `code` is read-only and locked to the enum (src/models/lead.py::LeadStatus);
// the admin can rename / recolor / reorder / pick which 4 surface as KPI
// cards on the Leads page. Writes hit PATCH /api/v1/lead-statuses/{id} and
// are role-gated server-side to org_admin / super_admin.

// Color swatches map to the same Tailwind tokens the Leads page reads.
const LEAD_STATUS_COLOR_OPTIONS: { value: string; label: string; chip: string }[] = [
  { value: 'info',        label: 'Blue (info)',      chip: 'bg-info/20 text-info' },
  { value: 'warning',     label: 'Amber (warning)',  chip: 'bg-warning/20 text-warning' },
  { value: 'success',     label: 'Green (success)',  chip: 'bg-success/20 text-success' },
  { value: 'destructive', label: 'Red (destructive)', chip: 'bg-destructive/20 text-destructive' },
  { value: 'primary',     label: 'Purple (primary)', chip: 'bg-primary/20 text-primary' },
  { value: 'muted',       label: 'Grey (muted)',     chip: 'bg-muted text-muted-foreground' },
];

const LeadStatusesTab = () => {
  const state = useRemoteData<LeadStatusDisplayRow[]>(
    ['settings', 'lead-statuses'],
    () => LeadStatusesApi.list(),
  );
  return (
    <RemoteBoundary
      state={state}
      emptyTitle="No lead statuses configured"
      emptyMessage="No lead statuses configured yet. The standard set is seeded automatically on first load — reload this page, and contact your administrator if it stays empty."
    >
      {(rows) => <LeadStatusesInner initial={rows} />}
    </RemoteBoundary>
  );
};

const LeadStatusesInner = ({ initial }: { initial: LeadStatusDisplayRow[] }) => {
  // Local working copy — we PATCH per-row on Save so admins can edit several
  // labels without each one triggering a network round-trip per keystroke.
  const [rows, setRows] = useState<LeadStatusDisplayRow[]>(() =>
    [...initial].sort((a, b) => a.sort_order - b.sort_order),
  );
  const [dirty, setDirty] = useState<Record<string, boolean>>({});
  const [savingId, setSavingId] = useState<string | null>(null);

  useEffect(() => {
    setRows([...initial].sort((a, b) => a.sort_order - b.sort_order));
    setDirty({});
  }, [initial]);

  const patchRow = (id: string, partial: Partial<LeadStatusDisplayRow>) => {
    setRows((prev) => prev.map((r) => (r.id === id ? { ...r, ...partial } : r)));
    setDirty((d) => ({ ...d, [id]: true }));
  };

  const handleSaveRow = async (id: string) => {
    const row = rows.find((r) => r.id === id);
    const original = initial.find((r) => r.id === id);
    if (!row || !original) return;
    setSavingId(id);
    try {
      const saved = await LeadStatusesApi.update(id, {
        label: row.label,
        color: row.color,
        sort_order: row.sort_order,
        show_as_kpi_card: row.show_as_kpi_card,
        is_active: row.is_active,
      });
      setRows((prev) => prev.map((r) => (r.id === id ? saved : r)));
      setDirty((d) => {
        const next = { ...d };
        delete next[id];
        return next;
      });
      toast.success(`Saved "${saved.label}"`);
    } catch (err) {
      // Roll back to the original row from the boundary's snapshot.
      setRows((prev) => prev.map((r) => (r.id === id ? original : r)));
      setDirty((d) => {
        const next = { ...d };
        delete next[id];
        return next;
      });
      toast.error(formatApiError(err, 'Failed to save lead status'));
    } finally {
      setSavingId(null);
    }
  };

  const kpiCount = rows.filter((r) => r.show_as_kpi_card && r.is_active).length;

  return (
    <motion.div initial={{ opacity: 0 }} animate={{ opacity: 1 }} className="space-y-4">
      <div className="rounded-xl border border-border bg-card p-5 shadow-card">
        <div className="flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between">
          <div>
            <h3 className="text-base font-semibold">Lead Statuses</h3>
            <p className="text-xs text-muted-foreground mt-1">
              Rename, recolor, reorder, and pick which statuses surface as KPI cards on the Leads page.
              The status <span className="font-mono text-xs">code</span> is locked to the workflow
              state machine and cannot be changed.
            </p>
          </div>
          <div className="text-xs">
            <span className="font-medium text-foreground">{kpiCount}</span>
            <span className="text-muted-foreground"> showing as KPI cards</span>
          </div>
        </div>
      </div>

      <div className="overflow-x-auto rounded-xl border border-border bg-card shadow-card">
        <table className="w-full min-w-[960px] text-sm">
          <colgroup>
            <col className="w-[12%]" />
            <col />
            <col className="w-[22%]" />
            <col className="w-[72px]" />
            <col className="w-[92px]" />
            <col className="w-[76px]" />
            <col className="w-[96px]" />
          </colgroup>
          <thead className="bg-muted/40 text-xs uppercase tracking-wide text-muted-foreground">
            <tr>
              <th className="px-4 py-2 text-left align-middle whitespace-nowrap">Code</th>
              <th className="px-4 py-2 text-left align-middle whitespace-nowrap">Label</th>
              <th className="px-4 py-2 text-left align-middle whitespace-nowrap">Color</th>
              <th className="px-4 py-2 text-center align-middle whitespace-nowrap">Sort</th>
              <th className="px-4 py-2 text-center align-middle whitespace-nowrap">KPI card</th>
              <th className="px-4 py-2 text-center align-middle whitespace-nowrap">Active</th>
              <th className="px-4 py-2 text-center align-middle whitespace-nowrap">Save</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((row) => {
              const colorChip = LEAD_STATUS_COLOR_OPTIONS.find((o) => o.value === row.color)?.chip
                ?? 'bg-muted text-muted-foreground';
              const isDirty = !!dirty[row.id];
              const isSaving = savingId === row.id;
              return (
                <tr key={row.id} className="border-t border-border">
                  <td className="px-4 py-2 align-middle">
                    <span className="font-mono text-xs text-muted-foreground break-all">{row.code}</span>
                  </td>
                  <td className="px-4 py-2 align-middle">
                    <Input
                      value={row.label}
                      onChange={(e) => patchRow(row.id, { label: e.target.value })}
                      className="h-8"
                    />
                  </td>
                  <td className="px-4 py-2 align-middle">
                    <div className="flex items-center gap-2">
                      <div className="flex w-[112px] shrink-0 justify-center">
                        <span
                          className={`inline-flex max-w-full items-center justify-center truncate rounded-full px-2 py-0.5 text-xs font-medium ${colorChip}`}
                          title={row.label || row.code}
                        >
                          {row.label || row.code}
                        </span>
                      </div>
                      <select
                        value={row.color}
                        onChange={(e) => patchRow(row.id, { color: e.target.value })}
                        className="h-8 min-w-0 flex-1 rounded-md border border-input bg-background px-2 text-xs outline-none focus:ring-2 focus:ring-ring"
                      >
                        {LEAD_STATUS_COLOR_OPTIONS.map((opt) => (
                          <option key={opt.value} value={opt.value}>{opt.label}</option>
                        ))}
                      </select>
                    </div>
                  </td>
                  <td className="px-4 py-2 align-middle text-center">
                    <input
                      type="number" min={0} max={1000}
                      value={row.sort_order}
                      onChange={(e) => patchRow(row.id, { sort_order: Number(e.target.value) })}
                      className="mx-auto h-8 w-14 rounded-md border border-input bg-background px-2 text-center text-sm outline-none focus:ring-2 focus:ring-ring"
                    />
                  </td>
                  <td className="px-4 py-2 align-middle text-center">
                    <input
                      type="checkbox"
                      checked={row.show_as_kpi_card}
                      onChange={(e) => patchRow(row.id, { show_as_kpi_card: e.target.checked })}
                      className="h-4 w-4 accent-primary"
                    />
                  </td>
                  <td className="px-4 py-2 align-middle text-center">
                    <input
                      type="checkbox"
                      checked={row.is_active}
                      onChange={(e) => patchRow(row.id, { is_active: e.target.checked })}
                      className="h-4 w-4 accent-primary"
                    />
                  </td>
                  <td className="px-4 py-2 align-middle text-center">
                    <Button
                      size="sm"
                      onClick={() => handleSaveRow(row.id)}
                      disabled={!isDirty || isSaving}
                    >
                      {isSaving ? 'Saving…' : 'Save'}
                    </Button>
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>

      <p className="text-xs text-muted-foreground">
        Changes apply across the org. The Leads page refetches on next load — open it in a new tab to see the update.
      </p>
    </motion.div>
  );
};

// ─── Lead Sources tab (Phase 1 slice 2 of Leads redesign) ──────────────────
//
// Admin-editable display attributes for the backend SourceChannel enum.
// Mirrors the Lead Statuses pattern: `code` is read-only (locked to the
// enum); label/icon/sort/active are PATCHable per row. Writes are role-
// gated server-side to org_admin / super_admin.

const LeadSourcesTab = () => {
  const state = useRemoteData<LeadSourceRow[]>(
    ['settings', 'lead-sources'],
    () => LeadSourcesApi.list(),
  );
  return (
    <RemoteBoundary
      state={state}
      emptyTitle="No lead sources configured"
      emptyMessage="No lead sources configured yet. The standard set is seeded automatically on first load — reload this page, and contact your administrator if it stays empty."
    >
      {(rows) => <LeadSourcesInner initial={rows} />}
    </RemoteBoundary>
  );
};

const LeadSourcesInner = ({ initial }: { initial: LeadSourceRow[] }) => {
  const guard = useFieldGuard<'code' | 'label'>();
  const [rows, setRows] = useState<LeadSourceRow[]>(() =>
    [...initial].sort((a, b) => a.sort_order - b.sort_order),
  );
  const [dirty, setDirty] = useState<Record<string, boolean>>({});
  const [savingId, setSavingId] = useState<string | null>(null);
  const [deletingId, setDeletingId] = useState<string | null>(null);
  const [confirmDelete, setConfirmDelete] = useState<{ id: string; label: string } | null>(null);
  // When the backend blocks a delete with 409 because leads still use the
  // source, we capture the affected lead names here so the dialog can
  // show *exactly which leads* are blocking the action (not just a count).
  const [blockedBy, setBlockedBy] = useState<{ subjects: string[]; total: number } | null>(null);
  const [showAddModal, setShowAddModal] = useState(false);
  const [creating, setCreating] = useState(false);
  const [draftCode, setDraftCode] = useState('');
  const [draftLabel, setDraftLabel] = useState('');

  const openAddModal = () => {
    setDraftCode('');
    setDraftLabel('');
    setShowAddModal(true);
  };

  const handleCreateSource = async () => {
    const code = draftCode.trim().toLowerCase();
    const label = draftLabel.trim();
    if (code.length < 2 || !/^[a-z0-9][a-z0-9_]*$/.test(code)) {
      return guard.block('code', 'Code must be lowercase letters / digits / underscore (e.g. "event_2026").');
    }
    if (label.length < 1) return guard.block('label', 'Label is required.');
    guard.clear();
    setCreating(true);
    try {
      const saved = await LeadSourcesApi.create({
        code,
        label,
        is_active: true,
      });
      setRows((prev) => [...prev, saved].sort((a, b) => a.sort_order - b.sort_order));
      setShowAddModal(false);
      toast.success(`Added "${saved.label}"`);
    } catch (err) {
      toast.error(formatApiError(err, 'Failed to add source'));
    } finally {
      setCreating(false);
    }
  };

  const handleDeleteSource = (id: string, label: string) => {
    setBlockedBy(null);
    setConfirmDelete({ id, label });
  };

  const closeConfirmDelete = () => {
    setConfirmDelete(null);
    setBlockedBy(null);
  };

  const confirmDeleteSource = async () => {
    if (!confirmDelete) return;
    const { id } = confirmDelete;
    setDeletingId(id);
    try {
      await LeadSourcesApi.delete(id);
      setRows((prev) => prev.filter((r) => r.id !== id));
      closeConfirmDelete();
      toast.success('Source deleted');
    } catch (err) {
      // 409 with affected_leads → show *which* leads block the delete
      // inside the dialog (don't close). Other errors → toast + close.
      type ErrDetails = { affected_leads?: { id: string; subject: string }[]; leads_in_use?: number };
      type AxiosLike = { response?: { status?: number; data?: { error?: { details?: ErrDetails } } } };
      const ax = err as AxiosLike;
      const status = ax?.response?.status;
      const details = ax?.response?.data?.error?.details;
      if (status === 409 && Array.isArray(details?.affected_leads)) {
        setBlockedBy({
          subjects: details.affected_leads.map((l) => l.subject ?? '(untitled)'),
          total: typeof details.leads_in_use === 'number' ? details.leads_in_use : details.affected_leads.length,
        });
      } else {
        toast.error(formatApiError(err, 'Failed to delete source'));
      }
    } finally {
      setDeletingId(null);
    }
  };

  useEffect(() => {
    setRows([...initial].sort((a, b) => a.sort_order - b.sort_order));
    setDirty({});
  }, [initial]);

  const patchRow = (id: string, partial: Partial<LeadSourceRow>) => {
    setRows((prev) => prev.map((r) => (r.id === id ? { ...r, ...partial } : r)));
    setDirty((d) => ({ ...d, [id]: true }));
  };

  const handleSaveRow = async (id: string) => {
    const row = rows.find((r) => r.id === id);
    const original = initial.find((r) => r.id === id);
    if (!row || !original) return;
    setSavingId(id);
    try {
      const saved = await LeadSourcesApi.update(id, {
        label: row.label,
        sort_order: row.sort_order,
        is_active: row.is_active,
      });
      setRows((prev) => prev.map((r) => (r.id === id ? saved : r)));
      setDirty((d) => {
        const next = { ...d };
        delete next[id];
        return next;
      });
      toast.success(`Saved "${saved.label}"`);
    } catch (err) {
      setRows((prev) => prev.map((r) => (r.id === id ? original : r)));
      setDirty((d) => {
        const next = { ...d };
        delete next[id];
        return next;
      });
      toast.error(formatApiError(err, 'Failed to save lead source'));
    } finally {
      setSavingId(null);
    }
  };

  const activeCount = rows.filter((r) => r.is_active).length;

  return (
    <motion.div initial={{ opacity: 0 }} animate={{ opacity: 1 }} className="space-y-4">
      <div className="rounded-xl border border-border bg-card p-5 shadow-card">
        <div className="flex flex-col gap-2 sm:flex-row sm:items-start sm:justify-between">
          <div>
            <h3 className="text-base font-semibold">Lead Sources</h3>
            <p className="text-xs text-muted-foreground mt-1 max-w-2xl">
              Rename, reorder, and toggle which sources appear in the Create Lead dropdown.
              Use <span className="font-medium">Add source</span> to register a new code for your
              org. Any source can be deleted while no leads still reference it — otherwise the
              delete is blocked. Use the Active toggle to hide a source from the dropdown without
              removing it.
            </p>
          </div>
          <div className="flex items-center gap-3 shrink-0">
            <div className="text-xs whitespace-nowrap">
              <span className="font-medium text-foreground">{activeCount}</span>
              <span className="text-muted-foreground"> active in dropdown</span>
            </div>
            <Button size="sm" onClick={openAddModal}>+ Add source</Button>
          </div>
        </div>
      </div>

      <div className="overflow-hidden rounded-xl border border-border bg-card shadow-card">
        <table className="w-full text-sm">
          <thead className="bg-muted/40 text-xs uppercase tracking-wide text-muted-foreground">
            <tr>
              <th className="px-4 py-2 text-left">Label</th>
              <th className="px-4 py-2 text-left">Code</th>
              <th className="px-4 py-2 text-left">Display order</th>
              <th className="px-4 py-2 text-center">Active</th>
              <th className="px-4 py-2 text-right">Save</th>
              <th className="px-4 py-2 text-right">Delete</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((row) => {
              const isDirty = !!dirty[row.id];
              const isSaving = savingId === row.id;
              return (
                <tr key={row.id} className="border-t border-border">
                  <td className="px-4 py-2">
                    <Input
                      value={row.label}
                      onChange={(e) => patchRow(row.id, { label: e.target.value })}
                      className="h-8"
                    />
                  </td>
                  <td className="px-4 py-2">
                    <span className="font-mono text-xs text-muted-foreground">{row.code}</span>
                    {row.is_system && (
                      <span className="ml-2 rounded bg-muted px-1.5 py-0.5 text-xs uppercase tracking-wide text-muted-foreground">
                        system
                      </span>
                    )}
                  </td>
                  <td className="px-4 py-2 text-left">
                    <input
                      type="number" min={0} max={1000}
                      value={row.sort_order}
                      onChange={(e) => patchRow(row.id, { sort_order: Number(e.target.value) })}
                      title="Lower numbers appear higher in the Create Lead dropdown."
                      className="h-8 w-16 rounded-md border border-input bg-background px-2 text-left text-sm outline-none focus:ring-2 focus:ring-ring"
                    />
                  </td>
                  <td className="px-4 py-2 text-center">
                    <input
                      type="checkbox"
                      checked={row.is_active}
                      onChange={(e) => patchRow(row.id, { is_active: e.target.checked })}
                      className="h-4 w-4 accent-primary"
                    />
                  </td>
                  <td className="px-4 py-2 text-right">
                    <Button
                      size="sm"
                      onClick={() => handleSaveRow(row.id)}
                      disabled={!isDirty || isSaving}
                    >
                      {isSaving ? 'Saving…' : 'Save'}
                    </Button>
                  </td>
                  <td className="px-4 py-2 text-right">
                    <Button
                      size="sm"
                      variant="ghost"
                      onClick={() => handleDeleteSource(row.id, row.label)}
                      disabled={deletingId === row.id}
                      title="Delete this source (only allowed if no leads currently reference it)."
                      aria-label={`Delete ${row.label}`}
                      className="text-destructive hover:bg-destructive/10 disabled:text-muted-foreground"
                    >
                      {deletingId === row.id
                        ? <span className="text-xs">…</span>
                        : <Trash2 className="h-4 w-4" />}
                    </Button>
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>

      <p className="text-xs text-muted-foreground">
        Changes apply across the org. Reload the Leads page to see updated labels.
      </p>

      <ConfirmDialog
        open={!!confirmDelete}
        title={blockedBy ? "Can't delete — leads still using this source" : "Delete lead source"}
        destructive={!blockedBy}
        busy={!!confirmDelete && deletingId === confirmDelete.id}
        confirmLabel={blockedBy ? 'OK' : 'Delete'}
        icon={<Trash2 className={`h-5 w-5 ${blockedBy ? 'text-warning' : 'text-destructive'}`} />}
        message={blockedBy ? (
          <>
            <p>
              <span className="font-semibold">{blockedBy.total}</span> lead{blockedBy.total === 1 ? '' : 's'}
              {' still reference '}
              <span className="font-semibold">"{confirmDelete?.label}"</span>:
            </p>
            <ul className="max-h-44 list-disc list-inside space-y-0.5 overflow-auto rounded-lg border border-border bg-muted/30 p-3 text-xs">
              {blockedBy.subjects.map((s, i) => (
                <li key={i} className="truncate">{s || '(untitled lead)'}</li>
              ))}
              {blockedBy.total > blockedBy.subjects.length && (
                <li className="italic text-muted-foreground">
                  + {blockedBy.total - blockedBy.subjects.length} more
                </li>
              )}
            </ul>
            <p className="text-xs text-muted-foreground">
              Reassign those leads to another source or close them first.
              Or use the Active toggle to hide this source from the dropdown
              without deleting it.
            </p>
          </>
        ) : (
          <>
            <p>Delete <span className="font-semibold">"{confirmDelete?.label}"</span>?</p>
            <div className="rounded-lg border border-destructive/20 bg-card dark:bg-destructive/5 p-3 text-xs text-muted-foreground">
              Removes the source from the Create Lead dropdown across the org.
              If any leads still use this source, the delete is blocked
              (no leads are orphaned) — reassign or close them first.
              Prefer to keep historical references? Use the Active toggle
              to hide it from the dropdown without deleting.
            </div>
          </>
        )}
        onConfirm={blockedBy ? closeConfirmDelete : confirmDeleteSource}
        onClose={closeConfirmDelete}
      />

      {/* Add new source modal */}
      <Dialog open={showAddModal} onOpenChange={(o) => { if (!o && !creating) setShowAddModal(false); }}>
        <DialogContent className="max-w-md">
          <DialogHeader>
            <DialogTitle className="text-lg font-bold">Add Lead Source</DialogTitle>
          </DialogHeader>
          <div className="space-y-3">
                <div>
                  <label className="text-xs font-medium text-muted-foreground mb-1 block">Label *</label>
                  <Input
                    value={draftLabel}
                    onChange={(e) => setDraftLabel(e.target.value)}
                    placeholder="e.g. Industry Event 2026"
                    autoFocus
                    {...guard.mark('label')}
                    className={guard.bad('label')}
                  />
                  <FieldError guard={guard} field="label" />
                </div>
                <div>
                  <label className="text-xs font-medium text-muted-foreground mb-1 block">Code *</label>
                  <Input
                    value={draftCode}
                    onChange={(e) => setDraftCode(e.target.value)}
                    placeholder="e.g. event_2026"
                    {...guard.mark('code')}
                    className={guard.bad('code')}
                  />
                  <FieldError guard={guard} field="code" />
                  <p className="mt-1 text-xs text-muted-foreground">
                    Lowercase letters, digits, underscores. Becomes the stable code stored on every lead using this source.
                  </p>
                </div>
              </div>
              <div className="flex justify-end gap-3 mt-6">
                <Button variant="outline" onClick={() => setShowAddModal(false)} disabled={creating}>
                  Cancel
                </Button>
                <Button onClick={handleCreateSource} disabled={creating || !draftCode.trim() || !draftLabel.trim()}>
                  {creating ? 'Adding…' : 'Add source'}
                </Button>
              </div>
        </DialogContent>
      </Dialog>

      {/* ─── Sub-Channels section — FR-L-06 second level of the taxonomy.
          Lives on the same Lead Sources tab (admin gated by the same role
          set) so the two levels of the source picker are managed
          together. Backend route: /api/v1/lead-sub-channels. */}
      <LeadSubChannelsSection sourceRows={rows} />
    </motion.div>
  );
};

// ─── Sub-Channels per Source — FR-L-06 (Option A: nested under Lead Sources tab) ─
//
// Per-channel catalog of campaign-specific tags. Same admin-CRUD pattern
// as LeadSourcesInner but parented by source_channel — each top-level
// source can have N sub-channels under it.

const LeadSubChannelsSection = ({ sourceRows }: { sourceRows: LeadSourceRow[] }) => {
  const state = useRemoteData<LeadSubChannelRow[]>(
    ['settings', 'lead-sub-channels'],
    () => LeadSubChannelsApi.list(),
  );

  // Only render the section once the source list is loaded too — we
  // group sub-channels by their parent code's label.
  return (
    <RemoteBoundary
      state={state}
      emptyTitle="No sub-channels yet"
      emptyMessage="Add LinkedIn, Google Ads, Webinar, etc. under each source channel — they'll appear as autocomplete suggestions on the Create-Lead form."
    >
      {(rows) => <LeadSubChannelsInner sourceRows={sourceRows} initial={rows} />}
    </RemoteBoundary>
  );
};

const LeadSubChannelsInner = ({
  sourceRows,
  initial,
}: {
  sourceRows: LeadSourceRow[];
  initial: LeadSubChannelRow[];
}) => {
  const guard = useFieldGuard<'channel' | 'label'>();
  const [rows, setRows] = useState<LeadSubChannelRow[]>(() =>
    [...initial].sort(
      (a, b) =>
        a.source_channel.localeCompare(b.source_channel) ||
        a.sort_order - b.sort_order ||
        a.label.localeCompare(b.label),
    ),
  );
  const [dirty, setDirty] = useState<Record<string, boolean>>({});
  const [savingId, setSavingId] = useState<string | null>(null);
  const [deletingId, setDeletingId] = useState<string | null>(null);
  const [confirmDelete, setConfirmDelete] = useState<{ id: string; label: string; channel: string } | null>(null);
  const [blockedBy, setBlockedBy] = useState<{ subjects: string[]; total: number } | null>(null);
  const [showAddModal, setShowAddModal] = useState(false);
  const [creating, setCreating] = useState(false);
  const [draftChannel, setDraftChannel] = useState('');
  const [draftLabel, setDraftLabel] = useState('');

  useEffect(() => {
    setRows([...initial].sort(
      (a, b) =>
        a.source_channel.localeCompare(b.source_channel) ||
        a.sort_order - b.sort_order ||
        a.label.localeCompare(b.label),
    ));
    setDirty({});
  }, [initial]);

  // Only active parent channels are pickable when adding a new sub-channel.
  const activeChannels = sourceRows
    .filter((s) => s.is_active)
    .sort((a, b) => a.sort_order - b.sort_order);

  const channelLabel = (code: string) =>
    sourceRows.find((s) => s.code === code)?.label ?? code;

  // Group sub-channel rows by parent channel for the rendered tables.
  const grouped: Record<string, LeadSubChannelRow[]> = {};
  rows.forEach((r) => {
    (grouped[r.source_channel] ??= []).push(r);
  });

  const patchRow = (id: string, partial: Partial<LeadSubChannelRow>) => {
    setRows((prev) => prev.map((r) => (r.id === id ? { ...r, ...partial } : r)));
    setDirty((d) => ({ ...d, [id]: true }));
  };

  const handleSaveRow = async (id: string) => {
    const row = rows.find((r) => r.id === id);
    const original = initial.find((r) => r.id === id);
    if (!row || !original) return;
    setSavingId(id);
    try {
      const saved = await LeadSubChannelsApi.update(id, {
        label: row.label,
        sort_order: row.sort_order,
        is_active: row.is_active,
      });
      setRows((prev) => prev.map((r) => (r.id === id ? saved : r)));
      setDirty((d) => { const next = { ...d }; delete next[id]; return next; });
      toast.success(`Saved "${saved.label}"`);
    } catch (err) {
      setRows((prev) => prev.map((r) => (r.id === id ? original : r)));
      setDirty((d) => { const next = { ...d }; delete next[id]; return next; });
      toast.error(formatApiError(err, 'Failed to save sub-channel'));
    } finally {
      setSavingId(null);
    }
  };

  const openAddModal = (channelHint?: string) => {
    setDraftChannel(channelHint ?? activeChannels[0]?.code ?? '');
    setDraftLabel('');
    setShowAddModal(true);
  };

  const handleCreateSubChannel = async () => {
    const label = draftLabel.trim();
    if (!draftChannel) return guard.block('channel', 'Pick a source channel.');
    if (label.length < 1) return guard.block('label', 'Label is required.');
    guard.clear();
    setCreating(true);
    try {
      const saved = await LeadSubChannelsApi.create({
        source_channel: draftChannel,
        label,
        is_active: true,
      });
      setRows((prev) => [...prev, saved].sort(
        (a, b) =>
          a.source_channel.localeCompare(b.source_channel) ||
          a.sort_order - b.sort_order ||
          a.label.localeCompare(b.label),
      ));
      setShowAddModal(false);
      toast.success(`Added "${saved.label}"`);
    } catch (err) {
      toast.error(formatApiError(err, 'Failed to add sub-channel'));
    } finally {
      setCreating(false);
    }
  };

  const handleDelete = (id: string, label: string, channel: string) => {
    setBlockedBy(null);
    setConfirmDelete({ id, label, channel });
  };
  const closeConfirmDelete = () => {
    setConfirmDelete(null);
    setBlockedBy(null);
  };
  const confirmDeleteRow = async () => {
    if (!confirmDelete) return;
    setDeletingId(confirmDelete.id);
    try {
      await LeadSubChannelsApi.delete(confirmDelete.id);
      setRows((prev) => prev.filter((r) => r.id !== confirmDelete.id));
      closeConfirmDelete();
      toast.success('Sub-channel deleted');
    } catch (err) {
      type ErrDetails = { affected_leads?: { id: string; subject: string }[]; leads_in_use?: number };
      type AxiosLike = { response?: { status?: number; data?: { error?: { details?: ErrDetails } } } };
      const ax = err as AxiosLike;
      const status = ax?.response?.status;
      const details = ax?.response?.data?.error?.details;
      if (status === 409 && Array.isArray(details?.affected_leads)) {
        setBlockedBy({
          subjects: details.affected_leads.map((l) => l.subject ?? '(untitled)'),
          total: typeof details.leads_in_use === 'number' ? details.leads_in_use : details.affected_leads.length,
        });
      } else {
        toast.error(formatApiError(err, 'Failed to delete sub-channel'));
      }
    } finally {
      setDeletingId(null);
    }
  };

  const totalCount = rows.length;
  const activeCount = rows.filter((r) => r.is_active).length;

  return (
    <div className="space-y-4 mt-6 border-t border-border pt-6">
      <div className="rounded-xl border border-border bg-card p-5 shadow-card">
        <div className="flex flex-col gap-2 sm:flex-row sm:items-start sm:justify-between">
          <div>
            <h3 className="text-base font-semibold">Sub-Channels per Source</h3>
            <p className="text-xs text-muted-foreground mt-1 max-w-2xl">
              Optional second-level taxonomy (FR-L-06). Add the specific origins
              under each source — e.g. <span className="font-medium">LinkedIn</span>,
              <span className="font-medium"> Google Ads</span>, <span className="font-medium">Hubspot Webinar</span>
              {' '}under <span className="italic">Inbound Marketing</span>; <span className="font-medium">Cold Email</span>,
              <span className="font-medium"> Cold Call</span> under <span className="italic">Outbound Marketing</span>.
              These appear as autocomplete suggestions on the Create-Lead form
              so reps don't type freeform variations like &quot;LinkedIn&quot; vs &quot;linked in&quot;.
              Free-text entry remains allowed for ad-hoc campaign tags.
            </p>
          </div>
          <div className="flex items-center gap-3 shrink-0">
            <div className="text-xs whitespace-nowrap">
              <span className="font-medium text-foreground">{activeCount}</span>
              <span className="text-muted-foreground"> active</span>
              <span className="text-muted-foreground"> · {totalCount} total</span>
            </div>
            <Button size="sm" onClick={() => openAddModal()} disabled={activeChannels.length === 0}>
              + Add sub-channel
            </Button>
          </div>
        </div>
      </div>

      {/* One mini-table per parent channel. Channels with no sub-channels
          render a small placeholder + per-channel Add button. */}
      <div className="space-y-4">
        {activeChannels.map((parent) => {
          const childRows = grouped[parent.code] ?? [];
          return (
            <div key={parent.code} className="overflow-hidden rounded-xl border border-border bg-card shadow-card">
              <div className="flex items-center justify-between border-b border-border px-4 py-2 bg-muted/30">
                <div className="flex items-center gap-2">
                  <span className="text-sm font-semibold">{parent.label}</span>
                  <span className="rounded bg-muted px-1.5 py-0.5 text-xs uppercase tracking-wide text-muted-foreground">
                    {childRows.length} sub-channel{childRows.length === 1 ? '' : 's'}
                  </span>
                </div>
                <Button size="sm" variant="ghost" onClick={() => openAddModal(parent.code)}>+ Add</Button>
              </div>
              {childRows.length === 0 ? (
                <p className="px-4 py-4 text-xs text-muted-foreground italic">
                  No sub-channels under {parent.label} yet. Add one with the + button above.
                </p>
              ) : (
                <table className="w-full text-sm">
                  <thead className="bg-muted/20 text-xs uppercase tracking-wide text-muted-foreground">
                    <tr>
                      <th className="px-4 py-2 text-left">Label</th>
                      <th className="px-4 py-2 text-left">Order</th>
                      <th className="px-4 py-2 text-center">Active</th>
                      <th className="px-4 py-2 text-right">Save</th>
                      <th className="px-4 py-2 text-right">Delete</th>
                    </tr>
                  </thead>
                  <tbody>
                    {childRows.map((row) => {
                      const isDirty = !!dirty[row.id];
                      const isSaving = savingId === row.id;
                      return (
                        <tr key={row.id} className="border-t border-border">
                          <td className="px-4 py-2">
                            <Input
                              value={row.label}
                              onChange={(e) => patchRow(row.id, { label: e.target.value })}
                              className="h-8"
                            />
                          </td>
                          <td className="px-4 py-2 text-left">
                            <input
                              type="number" min={0} max={1000}
                              value={row.sort_order}
                              onChange={(e) => patchRow(row.id, { sort_order: Number(e.target.value) })}
                              className="h-8 w-16 rounded-md border border-input bg-background px-2 text-left text-sm outline-none focus:ring-2 focus:ring-ring"
                            />
                          </td>
                          <td className="px-4 py-2 text-center">
                            <input
                              type="checkbox"
                              checked={row.is_active}
                              onChange={(e) => patchRow(row.id, { is_active: e.target.checked })}
                              className="h-4 w-4 accent-primary"
                            />
                          </td>
                          <td className="px-4 py-2 text-right">
                            <Button size="sm" onClick={() => handleSaveRow(row.id)} disabled={!isDirty || isSaving}>
                              {isSaving ? 'Saving…' : 'Save'}
                            </Button>
                          </td>
                          <td className="px-4 py-2 text-right">
                            <Button
                              size="sm"
                              variant="ghost"
                              onClick={() => handleDelete(row.id, row.label, row.source_channel)}
                              disabled={deletingId === row.id}
                              className="text-destructive hover:bg-destructive/10 disabled:text-muted-foreground"
                              aria-label={`Delete ${row.label}`}
                            >
                              {deletingId === row.id
                                ? <span className="text-xs">…</span>
                                : <Trash2 className="h-4 w-4" />}
                            </Button>
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              )}
            </div>
          );
        })}
      </div>

      <ConfirmDialog
        open={!!confirmDelete}
        title={blockedBy ? "Can't delete — leads still using this sub-channel" : "Delete sub-channel"}
        destructive={!blockedBy}
        busy={!!confirmDelete && deletingId === confirmDelete.id}
        confirmLabel={blockedBy ? 'OK' : 'Delete'}
        icon={<Trash2 className={`h-5 w-5 ${blockedBy ? 'text-warning' : 'text-destructive'}`} />}
        message={blockedBy ? (
          <>
            <p>
              <span className="font-semibold">{blockedBy.total}</span> lead{blockedBy.total === 1 ? '' : 's'}
              {' still reference '}
              <span className="font-semibold">"{confirmDelete?.label}"</span> under{' '}
              <span className="font-semibold">{confirmDelete ? channelLabel(confirmDelete.channel) : ''}</span>:
            </p>
            <ul className="max-h-44 list-disc list-inside space-y-0.5 overflow-auto rounded-lg border border-border bg-muted/30 p-3 text-xs">
              {blockedBy.subjects.map((s, i) => (
                <li key={i} className="truncate">{s || '(untitled lead)'}</li>
              ))}
              {blockedBy.total > blockedBy.subjects.length && (
                <li className="italic text-muted-foreground">
                  + {blockedBy.total - blockedBy.subjects.length} more
                </li>
              )}
            </ul>
            <p className="text-xs text-muted-foreground">
              Reassign those leads to a different sub-channel first, or use the
              Active toggle to hide this row from the suggestions without deleting it.
            </p>
          </>
        ) : (
          <>
            <p>Delete <span className="font-semibold">"{confirmDelete?.label}"</span> under <span className="font-semibold">{confirmDelete ? channelLabel(confirmDelete.channel) : ''}</span>?</p>
            <div className="rounded-lg border border-destructive/20 bg-card dark:bg-destructive/5 p-3 text-xs text-muted-foreground">
              Removes the sub-channel from the Create-Lead combobox suggestions.
              Blocked if any leads still reference it — reassign them first or use
              the Active toggle to hide without removing.
            </div>
          </>
        )}
        onConfirm={blockedBy ? closeConfirmDelete : confirmDeleteRow}
        onClose={closeConfirmDelete}
      />

      <Dialog open={showAddModal} onOpenChange={(o) => { if (!o && !creating) setShowAddModal(false); }}>
        <DialogContent className="max-w-md">
          <DialogHeader>
            <DialogTitle className="text-lg font-bold">Add Sub-Channel</DialogTitle>
          </DialogHeader>
          <div className="space-y-3">
                <div>
                  <label className="text-xs font-medium text-muted-foreground mb-1 block">Source channel *</label>
                  <select
                    value={draftChannel}
                    onChange={(e) => setDraftChannel(e.target.value)}
                    {...guard.mark('channel')}
                    className={cn('h-9 w-full rounded-md border border-input bg-background px-2 text-sm outline-none focus:ring-2 focus:ring-ring',
                                  guard.bad('channel'))}
                  >
                    {activeChannels.map((c) => (
                      <option key={c.code} value={c.code}>
                        {c.label}
                      </option>
                    ))}
                  </select>
                  <FieldError guard={guard} field="channel" />
                </div>
                <div>
                  <label className="text-xs font-medium text-muted-foreground mb-1 block">Label *</label>
                  <Input
                    value={draftLabel}
                    onChange={(e) => setDraftLabel(e.target.value)}
                    {...guard.mark('label')}
                    className={guard.bad('label')}
                    placeholder="e.g. LinkedIn, Google Ads, Webinar"
                    autoFocus
                  />
                  <p className="mt-1 text-xs text-muted-foreground">
                    Exactly the string that lands on the Lead's source_sub_channel column.
                  </p>
                </div>
              </div>
              <div className="flex justify-end gap-3 mt-6">
                <Button variant="outline" onClick={() => setShowAddModal(false)} disabled={creating}>
                  Cancel
                </Button>
                <Button onClick={handleCreateSubChannel} disabled={creating || !draftChannel || !draftLabel.trim()}>
                  {creating ? 'Adding…' : 'Add sub-channel'}
                </Button>
              </div>
        </DialogContent>
      </Dialog>
    </div>
  );
};

// ─── Regions tab ─────────────────────────────────────────────────────────────
// Mirrors the Lead Sources pattern: full CRUD with an in-use guard at delete
// (regions are referenced by accounts / leads / opportunities / users, so the
// backend returns 409 with affected samples — the dialog renders those by
// name so the admin can triage).

const RegionsTab = () => {
  const state = useRemoteData<RegionRow[]>(
    ['settings', 'regions'],
    () => RegionsApi.list(),
  );
  return (
    <RemoteBoundary
      state={state}
      emptyTitle="No regions configured"
      emptyMessage="No regions found. Add one with the + Add region button."
    >
      {(rows) => <RegionsInner initial={rows} />}
    </RemoteBoundary>
  );
};

type RegionBlockerSamples = {
  accounts?: { id: string; label: string }[];
  leads?: { id: string; label: string }[];
  opportunities?: { id: string; label: string }[];
  users?: { id: string; label: string }[];
};

const RegionsInner = ({ initial }: { initial: RegionRow[] }) => {
  const guard = useFieldGuard<'code' | 'name'>();
  const [rows, setRows] = useState<RegionRow[]>(() => [...initial].sort((a, b) => a.code.localeCompare(b.code)));
  const [dirty, setDirty] = useState<Record<string, boolean>>({});
  const [savingId, setSavingId] = useState<string | null>(null);
  const [deletingId, setDeletingId] = useState<string | null>(null);
  const [confirmDelete, setConfirmDelete] = useState<{ id: string; code: string; name: string } | null>(null);
  const [blockedBy, setBlockedBy] = useState<{ samples: RegionBlockerSamples; total: number } | null>(null);
  const [showAddModal, setShowAddModal] = useState(false);
  const [creating, setCreating] = useState(false);
  const [draftCode, setDraftCode] = useState('');
  const [draftName, setDraftName] = useState('');
  const [draftCurrency, setDraftCurrency] = useState('USD');

  useEffect(() => {
    setRows([...initial].sort((a, b) => a.code.localeCompare(b.code)));
    setDirty({});
  }, [initial]);

  const patchRow = (id: string, partial: Partial<RegionRow>) => {
    setRows((prev) => prev.map((r) => (r.id === id ? { ...r, ...partial } : r)));
    setDirty((d) => ({ ...d, [id]: true }));
  };

  const handleSaveRow = async (id: string) => {
    const row = rows.find((r) => r.id === id);
    const original = initial.find((r) => r.id === id);
    if (!row || !original) return;
    setSavingId(id);
    try {
      const saved = await RegionsApi.update(id, {
        name: row.name,
        default_currency: row.default_currency,
        is_active: row.is_active,
      });
      setRows((prev) => prev.map((r) => (r.id === id ? saved : r)));
      setDirty((d) => { const next = { ...d }; delete next[id]; return next; });
      toast.success(`Saved "${saved.code}"`);
    } catch (err) {
      setRows((prev) => prev.map((r) => (r.id === id ? original : r)));
      setDirty((d) => { const next = { ...d }; delete next[id]; return next; });
      toast.error(formatApiError(err, 'Failed to save region'));
    } finally {
      setSavingId(null);
    }
  };

  const openAddModal = () => {
    setDraftCode('');
    setDraftName('');
    setDraftCurrency('USD');
    setShowAddModal(true);
  };

  const handleCreateRegion = async () => {
    const code = draftCode.trim().toUpperCase();
    const name = draftName.trim();
    if (!/^[A-Z0-9][A-Z0-9-]*$/.test(code) || code.length < 2) {
      return guard.block('code', 'Code must be uppercase letters / digits / hyphen (e.g. "EU" or "APAC-N").');
    }
    if (name.length < 1) return guard.block('name', 'Name is required.');
    guard.clear();
    setCreating(true);
    try {
      const saved = await RegionsApi.create({ code, name, default_currency: draftCurrency, is_active: true });
      setRows((prev) => [...prev, saved].sort((a, b) => a.code.localeCompare(b.code)));
      setShowAddModal(false);
      toast.success(`Added "${saved.name} — ${saved.code}"`);
    } catch (err) {
      toast.error(formatApiError(err, 'Failed to add region'));
    } finally {
      setCreating(false);
    }
  };

  const handleDeleteRegion = (id: string, code: string, name: string) => {
    setBlockedBy(null);
    setConfirmDelete({ id, code, name });
  };

  const closeConfirmDelete = () => {
    setConfirmDelete(null);
    setBlockedBy(null);
  };

  const confirmDeleteRegion = async () => {
    if (!confirmDelete) return;
    const { id } = confirmDelete;
    setDeletingId(id);
    try {
      await RegionsApi.delete(id);
      setRows((prev) => prev.filter((r) => r.id !== id));
      closeConfirmDelete();
      toast.success('Region deleted');
    } catch (err) {
      type ErrDetails = { affected_samples?: RegionBlockerSamples; total_in_use?: number };
      type AxiosLike = { response?: { status?: number; data?: { error?: { details?: ErrDetails } } } };
      const ax = err as AxiosLike;
      const status = ax?.response?.status;
      const details = ax?.response?.data?.error?.details;
      if (status === 409 && details?.affected_samples) {
        setBlockedBy({
          samples: details.affected_samples,
          total: typeof details.total_in_use === 'number' ? details.total_in_use : 0,
        });
      } else {
        toast.error(formatApiError(err, 'Failed to delete region'));
      }
    } finally {
      setDeletingId(null);
    }
  };

  const activeCount = rows.filter((r) => r.is_active).length;

  const renderSampleSection = (title: string, items?: { id: string; label: string }[]) => {
    if (!items || items.length === 0) return null;
    return (
      <div className="space-y-1">
        <p className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">{title}</p>
        <ul className="list-disc list-inside text-xs space-y-0.5">
          {items.map((i) => <li key={i.id} className="truncate">{i.label || '(unnamed)'}</li>)}
        </ul>
      </div>
    );
  };

  return (
    <motion.div initial={{ opacity: 0 }} animate={{ opacity: 1 }} className="space-y-4">
      {/* The currency datalist that used to live here is gone: both inputs it
          fed are now <select>s over REGION_CURRENCY_OPTIONS, so there is no
          free-text path that can produce a code the API rejects. */}
      <div className="rounded-xl border border-border bg-card p-5 shadow-card">
        <div className="flex flex-col gap-2 sm:flex-row sm:items-start sm:justify-between">
          <div>
            <h3 className="text-base font-semibold">Regions</h3>
            <p className="text-xs text-muted-foreground mt-1 max-w-2xl">
              Manage the regions that appear in every Create Lead / Opportunity /
              Account picker. Use <span className="font-medium">Add region</span> to
              register a new code; any region can be deleted while no records
              still reference it — otherwise the delete is blocked. Use the
              Active toggle to hide a region from the dropdowns without removing it.
            </p>
          </div>
          <div className="flex items-center gap-3 shrink-0">
            <div className="text-xs whitespace-nowrap">
              <span className="font-medium text-foreground">{activeCount}</span>
              <span className="text-muted-foreground"> active in pickers</span>
            </div>
            <Button size="sm" onClick={openAddModal}>+ Add region</Button>
          </div>
        </div>
      </div>

      <div className="overflow-hidden rounded-xl border border-border bg-card shadow-card">
        <table className="w-full text-sm">
          <thead className="bg-muted/40 text-xs uppercase tracking-wide text-muted-foreground">
            <tr>
              <th className="px-4 py-2 text-left">Name</th>
              <th className="px-4 py-2 text-left">Code</th>
              <th className="px-4 py-2 text-left">Default currency</th>
              <th className="px-4 py-2 text-center">Active</th>
              <th className="px-4 py-2 text-right">Save</th>
              <th className="px-4 py-2 text-right">Delete</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((row) => {
              const isDirty = !!dirty[row.id];
              const isSaving = savingId === row.id;
              return (
                <tr key={row.id} className="border-t border-border">
                  <td className="px-4 py-2">
                    <Input
                      value={row.name}
                      onChange={(e) => patchRow(row.id, { name: e.target.value })}
                      className="h-8"
                    />
                  </td>
                  <td className="px-4 py-2">
                    <span className="font-mono text-xs text-muted-foreground">{row.code}</span>
                  </td>
                  <td className="px-4 py-2">
                    {/* Select, not a free-text datalist: the API allow-lists
                        region currencies, so "any code accepted" was wrong and
                        most suggestions 422'd on save. */}
                    <select
                      value={row.default_currency}
                      onChange={(e) => patchRow(row.id, { default_currency: e.target.value })}
                      title="Currencies the API accepts for a region."
                      className="h-8 w-40 rounded-md border border-input bg-background px-2 text-sm outline-none focus:ring-2 focus:ring-ring"
                    >
                      {/* A region saved before the allow-list existed may hold
                          a code that is no longer offered — keep it visible
                          rather than silently re-pointing the row. */}
                      {!isRegionCurrency(row.default_currency) && (
                        <option value={row.default_currency}>{row.default_currency} (unsupported)</option>
                      )}
                      {REGION_CURRENCY_OPTIONS.map((c) => (
                        <option key={c.code} value={c.code}>{formatCurrencyOption(c)}</option>
                      ))}
                    </select>
                  </td>
                  <td className="px-4 py-2 text-center">
                    <input
                      type="checkbox"
                      checked={row.is_active}
                      onChange={(e) => patchRow(row.id, { is_active: e.target.checked })}
                      className="h-4 w-4 accent-primary"
                    />
                  </td>
                  <td className="px-4 py-2 text-right">
                    <Button size="sm" onClick={() => handleSaveRow(row.id)} disabled={!isDirty || isSaving}>
                      {isSaving ? 'Saving…' : 'Save'}
                    </Button>
                  </td>
                  <td className="px-4 py-2 text-right">
                    <Button
                      size="sm"
                      variant="ghost"
                      onClick={() => handleDeleteRegion(row.id, row.code, row.name)}
                      disabled={deletingId === row.id}
                      title="Delete this region (only allowed if no records currently reference it)."
                      aria-label={`Delete ${row.code}`}
                      className="text-destructive hover:bg-destructive/10 disabled:text-muted-foreground"
                    >
                      {deletingId === row.id ? <span className="text-xs">…</span> : <Trash2 className="h-4 w-4" />}
                    </Button>
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>

      <p className="text-xs text-muted-foreground">
        Changes apply across the org. Reload the Create Lead / Opportunity
        pages to see updated names / currencies on existing pickers.
      </p>

      <ConfirmDialog
        open={!!confirmDelete}
        title={blockedBy ? "Can't delete — region still in use" : "Delete region"}
        destructive={!blockedBy}
        busy={!!confirmDelete && deletingId === confirmDelete.id}
        confirmLabel={blockedBy ? 'OK' : 'Delete'}
        icon={<Trash2 className={`h-5 w-5 ${blockedBy ? 'text-warning' : 'text-destructive'}`} />}
        message={blockedBy ? (
          <>
            <p>
              <span className="font-semibold">{blockedBy.total}</span> record{blockedBy.total === 1 ? '' : 's'}
              {' still reference '}
              <span className="font-semibold">"{confirmDelete?.code}"</span>:
            </p>
            <div className="max-h-56 space-y-2 overflow-auto rounded-lg border border-border bg-muted/30 p-3">
              {renderSampleSection('Accounts', blockedBy.samples.accounts)}
              {renderSampleSection('Leads', blockedBy.samples.leads)}
              {renderSampleSection('Opportunities', blockedBy.samples.opportunities)}
              {renderSampleSection('Users', blockedBy.samples.users)}
            </div>
            <p className="text-xs text-muted-foreground">
              Reassign or close those records first, or use the Active toggle to
              hide this region from the pickers without deleting it.
            </p>
          </>
        ) : (
          <>
            <p>Delete <span className="font-semibold">"{confirmDelete?.name} — {confirmDelete?.code}"</span>?</p>
            <div className="rounded-lg border border-destructive/20 bg-card dark:bg-destructive/5 p-3 text-xs text-muted-foreground">
              Removes the region from every Create form across the org. If any
              account, lead, opportunity, or user still references it, the delete
              is blocked (no records are orphaned). Use the Active toggle to hide
              it from the dropdowns without deleting.
            </div>
          </>
        )}
        onConfirm={blockedBy ? closeConfirmDelete : confirmDeleteRegion}
        onClose={closeConfirmDelete}
      />

      <Dialog open={showAddModal} onOpenChange={(o) => { if (!o && !creating) setShowAddModal(false); }}>
        <DialogContent className="max-w-md">
          <DialogHeader>
            <DialogTitle className="text-lg font-bold">Add Region</DialogTitle>
          </DialogHeader>
          <div className="space-y-3">
                <div>
                  <label className="text-xs font-medium text-muted-foreground mb-1 block">Name *</label>
                  <Input value={draftName} onChange={(e) => setDraftName(e.target.value)} placeholder="e.g. Europe" autoFocus
                    {...guard.mark('name')} className={guard.bad('name')} />
                  <FieldError guard={guard} field="name" />
                </div>
                <div className="grid grid-cols-2 gap-3">
                  <div>
                    <label className="text-xs font-medium text-muted-foreground mb-1 block">Code *</label>
                    <Input
                      value={draftCode}
                      onChange={(e) => setDraftCode(e.target.value.toUpperCase())}
                      placeholder="e.g. EU"
                      {...guard.mark('code')}
                      className={cn('font-mono uppercase', guard.bad('code'))}
                    />
                    <FieldError guard={guard} field="code" />
                    <p className="mt-1 text-xs text-muted-foreground">Uppercase letters / digits / hyphen.</p>
                  </div>
                  <div>
                    <label className="text-xs font-medium text-muted-foreground mb-1 block">Default currency *</label>
                    <select
                      value={draftCurrency}
                      onChange={(e) => setDraftCurrency(e.target.value)}
                      className="h-9 w-full rounded-md border border-input bg-background px-3 text-sm outline-none focus:ring-2 focus:ring-ring"
                      data-testid="select-new-region-currency"
                    >
                      {REGION_CURRENCY_OPTIONS.map((c) => (
                        <option key={c.code} value={c.code}>{formatCurrencyOption(c)}</option>
                      ))}
                    </select>
                    <p className="mt-1 text-xs text-muted-foreground">
                      Used as the default currency for deals in this region.
                    </p>
                  </div>
                </div>
              </div>
              <div className="mt-6 flex justify-end gap-3">
                <Button variant="outline" onClick={() => setShowAddModal(false)} disabled={creating}>Cancel</Button>
                <Button onClick={handleCreateRegion} disabled={creating || !draftCode.trim() || !draftName.trim()}>
                  {creating ? 'Adding…' : 'Add region'}
                </Button>
              </div>
        </DialogContent>
      </Dialog>
    </motion.div>
  );
};

// ─── Service Offerings tab ─────────────────────────────────────────────────
// Mirrors RegionsTab: table with inline edit + Add modal + ConfirmDialog
// for delete. Backed by GET/POST/PATCH/DELETE /api/v1/service-offerings.
// The Opportunity Create wizard's ServiceOfferingPicker reads from the same
// endpoint; the cross-page React-Query invalidation here makes new
// offerings appear in the picker instantly without a hard reload.

const ServiceOfferingsTab = () => {
  const state = useRemoteData<ServiceOfferingRow[]>(
    ['settings', 'service-offerings'],
    () => ServiceOfferingsApi.list({ include_inactive: true }) as Promise<ServiceOfferingRow[]>,
    { isEmpty: () => false },
  );
  return (
    <RemoteBoundary
      state={state}
      emptyTitle="No service offerings"
      emptyMessage="Add the first service offering to populate the Opportunity Create dropdowns."
    >
      {(rows) => <ServiceOfferingsTabInner initialRows={rows} />}
    </RemoteBoundary>
  );
};

const ServiceOfferingsTabInner = ({ initialRows }: { initialRows: ServiceOfferingRow[] }) => {
  const guard = useFieldGuard<'code' | 'name'>();
  const qc = useQueryClient();
  const [rows, setRows] = useState<ServiceOfferingRow[]>(initialRows);
  // Tracks per-row pending edits — keyed by row.id, values are the
  // partial patch (name / is_active) the user has typed/toggled.
  const [dirty, setDirty] = useState<Record<string, Partial<ServiceOfferingRow>>>({});
  const [savingId, setSavingId] = useState<string | null>(null);

  const [showAddModal, setShowAddModal] = useState(false);
  const [draftCode, setDraftCode] = useState('');
  const [draftName, setDraftName] = useState('');
  const [creating, setCreating] = useState(false);

  const [confirmDelete, setConfirmDelete] = useState<ServiceOfferingRow | null>(null);
  const [deletingId, setDeletingId] = useState<string | null>(null);
  const [blockedBy, setBlockedBy] = useState<{ counts: Record<string, number>; samples: Record<string, { id: string; label: string }[]> } | null>(null);

  useEffect(() => { setRows(initialRows); }, [initialRows]);

  const patchRow = (id: string, patch: Partial<ServiceOfferingRow>) => {
    setRows((prev) => prev.map((r) => (r.id === id ? { ...r, ...patch } : r)));
    setDirty((d) => ({ ...d, [id]: { ...d[id], ...patch } }));
  };

  const saveRow = async (id: string) => {
    const patch = dirty[id];
    if (!patch) return;
    const original = initialRows.find((r) => r.id === id);
    const row = rows.find((r) => r.id === id);
    if (!row) return;
    setSavingId(id);
    try {
      const saved = await ServiceOfferingsApi.update(id, {
        name: row.name,
        is_active: row.is_active,
      });
      setRows((prev) => prev.map((r) => (r.id === id ? saved : r)));
      setDirty((d) => { const next = { ...d }; delete next[id]; return next; });
      qc.invalidateQueries({ queryKey: ['service-offerings'] });
      toast.success(`Saved "${saved.code}"`);
    } catch (err) {
      // Roll back optimistic edits on failure.
      if (original) setRows((prev) => prev.map((r) => (r.id === id ? original : r)));
      setDirty((d) => { const next = { ...d }; delete next[id]; return next; });
      toast.error(formatApiError(err, 'Failed to save service offering'));
    } finally {
      setSavingId(null);
    }
  };

  const submitNew = async () => {
    const code = draftCode.trim().toUpperCase();
    const name = draftName.trim();
    if (code.length < 1) return guard.block('code', 'Code is required.');
    if (name.length < 1) return guard.block('name', 'Name is required.');
    guard.clear();
    setCreating(true);
    try {
      const saved = await ServiceOfferingsApi.create({ code, name, is_active: true });
      setRows((prev) => [...prev, saved].sort((a, b) => a.code.localeCompare(b.code)));
      setShowAddModal(false);
      setDraftCode('');
      setDraftName('');
      qc.invalidateQueries({ queryKey: ['service-offerings'] });
      toast.success(`Added "${saved.code} — ${saved.name}"`);
    } catch (err) {
      toast.error(formatApiError(err, 'Failed to add service offering'));
    } finally {
      setCreating(false);
    }
  };

  const confirmDeleteRow = async () => {
    if (!confirmDelete) return;
    const id = confirmDelete.id;
    setDeletingId(id);
    try {
      await ServiceOfferingsApi.remove(id);
      setRows((prev) => prev.filter((r) => r.id !== id));
      setConfirmDelete(null);
      setBlockedBy(null);
      qc.invalidateQueries({ queryKey: ['service-offerings'] });
      toast.success(`Deleted "${confirmDelete.code}"`);
    } catch (err) {
      // The backend returns a 409 with in-use counts + samples; surface them
      // so the admin can decide who to reassign before retrying.
      const e = err as { details?: { in_use_counts?: Record<string, number>; affected_samples?: Record<string, { id: string; label: string }[]> } };
      if (e?.details?.in_use_counts) {
        setBlockedBy({
          counts: e.details.in_use_counts,
          samples: e.details.affected_samples ?? {},
        });
      } else {
        toast.error(formatApiError(err, 'Failed to delete service offering'));
        setConfirmDelete(null);
      }
    } finally {
      setDeletingId(null);
    }
  };

  return (
    <motion.div initial={{ opacity: 0 }} animate={{ opacity: 1 }} className="space-y-4">
      <div className="rounded-xl border border-border bg-card p-5 shadow-card">
        <div className="flex flex-col gap-2 sm:flex-row sm:items-start sm:justify-between">
          <div>
            <h3 className="text-base font-semibold">Service Offerings</h3>
            <p className="text-xs text-muted-foreground mt-1 max-w-2xl">
              Manage the service offerings that appear in every Opportunity Create
              and Lead Convert dropdown. Use <span className="font-medium">Add offering</span> to
              register a new one; <span className="font-medium">toggle Active</span> to hide
              an offering from new deals without deleting it (preserves historical
              pipeline data). Delete is blocked while opportunities still reference
              the row.
            </p>
          </div>
          <Button onClick={() => setShowAddModal(true)} size="sm" className="shrink-0">
            <Plus className="h-3.5 w-3.5 mr-1" /> Add offering
          </Button>
        </div>
      </div>

      <div className="rounded-xl border border-border bg-card overflow-hidden">
        <table className="w-full text-sm">
          <thead className="bg-muted/30 text-xs uppercase tracking-wide text-muted-foreground">
            <tr>
              <th className="px-4 py-2 text-left">Name</th>
              <th className="px-4 py-2 text-left">Code</th>
              <th className="px-4 py-2 text-center">Active</th>
              <th className="px-4 py-2 text-right">Save</th>
              <th className="px-4 py-2 text-right">Delete</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((row) => {
              const isDirty = !!dirty[row.id];
              const isSaving = savingId === row.id;
              return (
                <tr key={row.id} className="border-t border-border">
                  <td className="px-4 py-2">
                    <input
                      value={row.name}
                      onChange={(e) => patchRow(row.id, { name: e.target.value })}
                      className="h-8 w-full rounded-md border border-input bg-background px-2 text-sm outline-none focus:ring-2 focus:ring-ring"
                    />
                  </td>
                  <td className="px-4 py-2 font-mono text-xs text-muted-foreground">{row.code}</td>
                  <td className="px-4 py-2 text-center">
                    <input
                      type="checkbox"
                      checked={row.is_active}
                      onChange={(e) => patchRow(row.id, { is_active: e.target.checked })}
                      className="h-4 w-4"
                    />
                  </td>
                  <td className="px-4 py-2 text-right">
                    <Button
                      size="sm"
                      variant={isDirty ? 'default' : 'outline'}
                      disabled={!isDirty || isSaving}
                      onClick={() => saveRow(row.id)}
                    >
                      {isSaving ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Save className="h-3.5 w-3.5" />}
                    </Button>
                  </td>
                  <td className="px-4 py-2 text-right">
                    <Button
                      size="sm"
                      variant="ghost"
                      className="text-destructive hover:text-destructive"
                      onClick={() => { setBlockedBy(null); setConfirmDelete(row); }}
                    >
                      <Trash2 className="h-3.5 w-3.5" />
                    </Button>
                  </td>
                </tr>
              );
            })}
            {rows.length === 0 && (
              <tr>
                <td colSpan={5} className="px-4 py-6 text-center text-muted-foreground italic">
                  No service offerings yet. Click <span className="font-medium">Add offering</span> to create the first one.
                </td>
              </tr>
            )}
          </tbody>
        </table>
      </div>
      <p className="text-xs text-muted-foreground">
        Changes apply across the org. Reload the Opportunity Create page to see
        renamed offerings on existing pickers.
      </p>

      <ConfirmDialog
        open={!!confirmDelete}
        title={blockedBy ? "Can't delete — offering still in use" : 'Delete service offering'}
        destructive={!blockedBy}
        busy={!!confirmDelete && deletingId === confirmDelete.id}
        confirmLabel={blockedBy ? 'OK' : 'Delete'}
        icon={<Trash2 className={`h-5 w-5 ${blockedBy ? 'text-warning' : 'text-destructive'}`} />}
        message={blockedBy ? (
          <div className="space-y-2 text-sm">
            <p>
              The offering <span className="font-mono font-semibold">{confirmDelete?.code}</span>{' '}
              cannot be deleted because it is still referenced by:
            </p>
            <ul className="ml-4 list-disc text-xs text-muted-foreground">
              {Object.entries(blockedBy.counts).filter(([, c]) => c > 0).map(([k, c]) => (
                <li key={k}><span className="font-medium text-foreground">{c}</span> {k.replace(/_/g, ' ')}</li>
              ))}
            </ul>
            {blockedBy.samples.opportunities && blockedBy.samples.opportunities.length > 0 && (
              <p className="text-xs text-muted-foreground">
                Affected opportunities (first 10):{' '}
                <span className="text-foreground">{blockedBy.samples.opportunities.map((s) => s.label).join(', ')}</span>
              </p>
            )}
            <p className="text-xs text-muted-foreground">
              Reassign or close those opportunities first, or toggle the offering
              to <span className="font-medium">Inactive</span> to hide it from new deals.
            </p>
          </div>
        ) : (
          <p>
            Delete <span className="font-mono font-semibold">{confirmDelete?.code} — {confirmDelete?.name}</span>?
            This permanently removes the offering from the catalogue. Historical
            opportunities that referenced it cannot, so the in-use guard will
            block the request if any still do.
          </p>
        )}
        onCancel={() => { setConfirmDelete(null); setBlockedBy(null); }}
        onConfirm={blockedBy ? () => { setConfirmDelete(null); setBlockedBy(null); } : confirmDeleteRow}
      />

      <Dialog open={showAddModal} onOpenChange={(open) => !creating && setShowAddModal(open)}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>Add service offering</DialogTitle>
          </DialogHeader>
          <p className="text-xs text-muted-foreground">
            Adds a new offering to <span className="font-medium text-foreground">Settings → Service Offerings</span>{' '}
            and makes it available in every Opportunity Create / Lead Convert dropdown across the org.
          </p>
          <div className="space-y-3 mt-3">
            <div>
              <label className="text-xs font-medium text-muted-foreground mb-1 block">Name *</label>
              <input
                value={draftName}
                onChange={(e) => setDraftName(e.target.value)}
                autoFocus
                placeholder="e.g. AI/ML Solutions"
                {...guard.mark('name')}
                className={cn('w-full rounded-lg border border-border bg-background px-3 py-2 text-sm outline-none focus:border-primary',
                              guard.bad('name'))}
              />
              <FieldError guard={guard} field="name" />
            </div>
            <div>
              <label className="text-xs font-medium text-muted-foreground mb-1 block">Code *</label>
              <input
                value={draftCode}
                // Auto-clean as the user types — matches the inline modal on
                // the Opportunity wizard so behavior is identical regardless
                // of where the offering is created from.
                onChange={(e) => setDraftCode(
                  e.target.value
                    .toUpperCase()
                    .replace(/\s+/g, '_')
                    .replace(/[^A-Z0-9_-]/g, '')
                )}
                placeholder="e.g. AI"
                {...guard.mark('code')}
                className={cn('w-full rounded-lg border border-border bg-background px-3 py-2 text-sm outline-none focus:border-primary font-mono uppercase',
                              guard.bad('code'))}
              />
              <FieldError guard={guard} field="code" />
              <p className="mt-1 text-xs text-muted-foreground">
                Uppercase letters, digits, hyphen, underscore. Spaces are auto-converted to underscores. Immutable after creation.
              </p>
            </div>
          </div>
          <DialogFooter>
            <Button variant="outline" onClick={() => setShowAddModal(false)} disabled={creating}>
              Cancel
            </Button>
            <Button onClick={submitNew} disabled={creating || !draftCode.trim() || !draftName.trim()}>
              {creating ? <><Loader2 className="h-3.5 w-3.5 mr-1 animate-spin" /> Adding…</> : 'Add offering'}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </motion.div>
  );
};

export default Settings;
