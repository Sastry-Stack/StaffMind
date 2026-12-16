import { useCallback, useEffect, useRef, useState, useSyncExternalStore } from 'react';
import { useAuth } from '../../contexts/AuthContext';
import { Link, useLocation, useNavigate } from 'react-router-dom';
import { motion, AnimatePresence } from 'framer-motion';
import { ThemeToggle } from './ThemeToggle';
import { NotificationCenter } from './NotificationCenter';
import { BookmarksMenu } from './BookmarksMenu';
import {
  Users, Settings, ChevronLeft,
  Search, Zap, MessagesSquare, CalendarDays, Briefcase,
  TrendingUp, Bot, Menu, Building, Mail, BookOpen,
  Trash2,
  Upload, Handshake, ChevronDown, Tag,
  Megaphone, GitPullRequest,
  Brain, Globe, Sun, Cpu, SlidersHorizontal,
  LayoutGrid, Activity, Moon, HelpCircle, Compass, MapPin, Check, RotateCcw,
  ChevronRight, History, ClipboardList, Eye, Gauge
} from 'lucide-react';
import { DIVISION_LABEL, staffingCanAccess, useDivision, type Division } from '@/lib/division';
import type { LucideIcon } from 'lucide-react';
import { BRAND_NAME, documentTitle } from '@/lib/brand';
import { CommandPalette } from '../CommandPalette';
import { Tooltip, TooltipContent, TooltipTrigger } from '../ui/tooltip';
import {
  Dialog, DialogContent, DialogHeader, DialogTitle, DialogDescription
} from '../ui/dialog';
import { TimezonePicker } from '../settings/TimezonePicker';
import { UserMenu } from './UserMenu';
import { RouteErrorBoundary } from '../RouteErrorBoundary';
import {
  DropdownMenu, DropdownMenuContent, DropdownMenuItem,
  DropdownMenuLabel, DropdownMenuSeparator, DropdownMenuTrigger,
} from '../ui/dropdown-menu';
import { subscribeUserTimeZone, getUserTimeZone, formatTimeWithSeconds } from '@/lib/format';
import { cn } from '@/lib/utils';
// The SAME map App.tsx gates routes with -- the sidebar filter and the router
// cannot disagree while they read one object (see lib/roleGates.ts).
import { ROLE_GATES, platformAdminCanAccess } from '@/lib/roleGates';
import { roleLabel } from '@/lib/roles';
import { useResearchEnabled } from '@/lib/useOrgSettings';
import { ProductTourProvider, useProductTour } from '../tour/ProductTour';
import { APP_TOUR } from '../tour/tourSteps';
import { TourButton } from './TourMenu';

// ─── The 8-destination navigation (005 §1 / Enterprise Experience 1.0 W3) ──
//
// HARD MAXIMUM 8 primary destinations. Settings is pinned at the BOTTOM as a
// utility area (Azure/Linear pattern) — it is admin/config, not daily flow, so
// it does not consume a primary slot. Pages that lost a nav seat survive as
// ROUTES (deep links & redirects keep working) and appear as sub-entries of
// the destination that owns them.
//
//   1 Today            /today            (everyone — the front door)
//   2 My Pipeline      /opportunities    + Leads
//   3 My Customers     /accounts         + Contacts
//   4 My Revenue       /book-of-business + Forecasting, Quota, Regional, Reports
//   5 My Actions       /activities       + Approvals
//   6 Ask StaffMind       /ai-assistant
//   7 Mission Control  /mission-control  (leadership)
//   8 AI Operations    /ai-agents        (leadership/admin — Wave 5 enriches
//                      the SAME route into the full AI Operations Center)
//   ── utility ──
//     Settings         /settings         + ALL admin/catalog screens
//
// Wave 3 changes: legacy Dashboard REMOVED (ADR-008 — Mission Control
// supersedes it); Reports folded into My Revenue; AI Operations promoted from
// a Settings child to a primary destination (route unchanged). Per-role gating
// (below) keeps every role at ≤8 primary destinations. A 9th primary requires a
// governance decision (005 §1.1 principle #63).
/** Today's date + wall clock for the sidebar's front-door row.
 *
 *  A COMPONENT, not a hook in AppLayout: it owns its own 1s interval so the
 *  ticking seconds re-render this one span, whereas a timer in the layout
 *  would re-render the entire app shell — and every page inside it — once a
 *  second. It recomputes the date on the same tick, so an app left open
 *  overnight never shows yesterday beside a link called "Today".
 *
 *  `tz` is the change SIGNAL (re-run when the preference changes); the shared
 *  formatter reads the same preference internally, so time and date agree.
 *  tabular-nums keeps the fixed-width sidebar from shifting as digits change. */
function TodayStamp({
  tz, compact = false, className = '',
}: { tz: string; compact?: boolean; className?: string }) {
  const compute = useCallback(() => {
    const now = new Date();
    return {
      date: now.toLocaleDateString(undefined, {
        timeZone: tz,
        // COMPACT omits the weekday. The 260px sidebar leaves the label about
        // 190px; with the weekday the single line needs ~200px and the trailing
        // "PM" was clipped off the edge. The row is literally called "Today",
        // so the weekday is the least informative part to drop — and the full
        // form (weekday included) is still on hover via `title`.
        ...(compact ? {} : { weekday: 'short' as const }),
        month: 'short', day: 'numeric', year: 'numeric',
      }),
      full: now.toLocaleString(undefined, {
        timeZone: tz, weekday: 'long', month: 'long', day: 'numeric', year: 'numeric',
      }),
      time: formatTimeWithSeconds(now),
    };
  }, [tz, compact]);
  const [stamp, setStamp] = useState(compute);
  useEffect(() => {
    setStamp(compute());
    const id = window.setInterval(() => setStamp(compute()), 1000);
    return () => window.clearInterval(id);
  }, [compute]);

  return (
    <span
      title={compact ? stamp.full : undefined}
      className={`tabular-nums whitespace-nowrap ${className}`}
    >
      {stamp.date} · {stamp.time}
    </span>
  );
}

type NavItem = {
  path: string;
  label: string;
  icon: LucideIcon;
  children?: NavItem[];
  // Extra path PREFIXES that should also light up this nav item. Most detail
  // pages stay on the list's own path with a query param (`/leads?lead_id=`),
  // so an exact match is enough — but the Deal Workspace lives on its own
  // `/deals/:id` route, so without this the sidebar goes dark the moment you
  // open an opportunity (nothing highlighted at all, unlike every other
  // entity's detail view).
  activeMatch?: string[];
  /** A company-research surface: rendered only while the org has research on. */
  requiresResearch?: boolean;
};
type NavGroup = { heading?: string; items: NavItem[] };

const isNavItemActive = (row: NavItem, pathname: string): boolean =>
  pathname === row.path ||
  (row.activeMatch?.some((p) => pathname === p || pathname.startsWith(p + '/')) ?? false);

// D365-standard navigation — plain section headers with flat, entity-named
// links (no "My X" parents, no confusing labels). "My Pipeline" was actually
// Opportunities; Leads/Opportunities are now equal siblings under Sales, and
// Accounts/Contacts under Customers — the same grouping Dynamics 365 uses, so
// there is zero ambiguity for users coming from D365. Role-gating (canAccess)
// hides any leaf/group a user can't reach; a group with no visible leaves is
// dropped entirely.
const PRIMARY_NAV: NavGroup[] = [
  // Today is the front door — every role, ungrouped at the top.
  { items: [{ path: '/today', label: 'Today', icon: Sun }] },
  // SALES BEFORE CUSTOMERS (org, 2026-08-24). The order follows the working
  // day rather than the data model: a seller opens this app to move deals, and
  // reaches Accounts/Contacts in service of that. Leads -> Opportunities ->
  // Revenue now reads top-to-bottom as the funnel it is.
  {
    heading: 'Sales',
    items: [
      { path: '/leads', label: 'Leads', icon: Zap },
      { path: '/opportunities', label: 'Opportunities', icon: Briefcase, activeMatch: ['/deals'] },
    ],
  },
  {
    heading: 'Customers',
    items: [
      { path: '/accounts', label: 'Accounts', icon: Building },
      { path: '/contacts', label: 'Contacts', icon: Users },
    ],
  },
  {
    // V1 nav polish (2026-07-12): Revenue answers ONE question — "are we on
    // track?" Revenue Attainment + Forecast are the two destinations. Quota
    // Attainment, Regional Performance and Reports were the same numbers sliced
    // by a different lens; they leave the primary nav (routes preserved for
    // deep links) and become drill-downs/filters within Revenue Attainment in a
    // follow-up. No KPI or chart is duplicated across primary destinations.
    heading: 'Revenue',
    items: [
      { path: '/revenue-attainment', label: 'Revenue Attainment', icon: BookOpen },
      { path: '/forecasting', label: 'Forecast', icon: TrendingUp },
    ],
  },
  {
    heading: 'Work',
    items: [
      { path: '/activities', label: 'Activities', icon: CalendarDays },
      { path: '/approvals', label: 'Approvals', icon: GitPullRequest },
    ],
  },
  {
    // AgentOps — the AI operations workspace and a genuine differentiator.
    // KEPT, but reduced to the operational essentials so it reads like an ops
    // console, not a dashboard zoo: health + cost (Overview), execution history
    // + failures (Activity), the roster + trust + governance (Agents), and the
    // nightly audit (Autonomous Ops). The experimental Network / Process-Flow /
    // Impact telemetry views were deleted (2026-07-12) — noise, not operations;
    // their routes now redirect to the overview. Admin-gated below; invisible to
    // business users.
    items: [
      {
        path: '/agent-ops', label: 'AgentOps', icon: Cpu,
        children: [
          { path: '/agent-ops', label: 'Overview', icon: LayoutGrid },
          { path: '/agent-ops/activity', label: 'Activity', icon: Activity },
          { path: '/agent-ops/agents', label: 'Agents', icon: Bot },
          { path: '/agent-ops/autonomous', label: 'Autonomous Ops', icon: Moon },
        ],
      },
    ],
  },
  {
    // Ask StaffMind — one conversational entry point (self-scoped, every role).
    // Mission Control left the primary nav: it re-narrated numbers Today and
    // Revenue Attainment already own; its route is preserved and it folds into
    // a role-aware Today in a follow-up.
    items: [
      { path: '/ai-assistant', label: 'Ask StaffMind', icon: Bot },
      // Following — companies and people watched for news. Shown only while
      // the org has company research switched on (see `researchOn` below).
      { path: '/following', label: 'Following', icon: Eye, requiresResearch: true },
    ],
  },
];

// STAFFING DIVISION navigation (2026-11-25). The same D365-standard shape —
// Today pinned, plain headings, flat entity links — with the Staffing StaffMind's
// destinations only. Accounts / Contacts / Leads are the SAME destinations as
// Services (same URLs); the page renders its Staffing view. Requirements is
// Staffing's own: it replaces Opportunities.
const STAFFING_NAV: NavGroup[] = [
  { items: [{ path: '/today', label: 'Today', icon: Sun }] },
  {
    heading: 'Sales',
    items: [
      { path: '/leads', label: 'Leads', icon: Zap },
      { path: '/requirements', label: 'Opportunities', icon: ClipboardList },
      // 2026-12-11 (Srikanth: "under leads, under opportunities, one more
      // section, activity"). Same page as Services; the server shows each
      // division only its own activities. Hidden for recruiters by
      // staffingCanAccess.
      { path: '/activities', label: 'Activities', icon: CalendarDays },
    ],
  },
  {
    heading: 'Customers',
    items: [
      { path: '/accounts', label: 'Accounts', icon: Building },
      { path: '/contacts', label: 'Contacts', icon: Users },
      // Company research's watchlist — hidden while research is off
      // (`requiresResearch`), the same entry the Services nav carries.
      { path: '/following', label: 'Following', icon: Eye, requiresResearch: true },
    ],
  },
];

// Utility area — pinned at the bottom of the sidebar, not a primary slot. ONE
// collapsed admin entry (005 §1.1 #8) — catalogs, imports, org config, AI
// governance. Wave 6 restructures the Settings page itself into the Admin
// Center; the nav grouping here stays stable.
// Audit Log sits in the SAME pinned bottom block as Settings, immediately above
// it (org request 2026-08-25). Deliberately its own entry rather than a Settings
// tab: it configures nothing. It is the read-only surface you open to answer
// "who changed this, and when" across the org, and burying an investigation tool
// inside a config page made it something you had to already know about to find.
// A utility entry, so the 8 primary destinations (rule 10) are untouched.
const AUDIT_LOG_ITEM: NavItem = {
  path: '/audit-log', label: 'Audit Log', icon: History,
};

//: The platform operator's entire navigation. Flat, not a group — see the
//: comment where `visibleSettings` is built.
const PLATFORM_SETTINGS_ITEM: NavItem = {
  path: '/settings/platform', label: 'Platform Settings', icon: Building,
};

const SETTINGS_ITEM: NavItem = {
  path: '/settings', label: 'Settings', icon: Settings,
  children: [
    // The default landing tab of the Settings page itself (org config,
    // dedup thresholds, fiscal year) — previously reachable only by opening
    // the parent "Settings" link and landing on its first tab, with no
    // left-nav entry of its own. Listed first so the left-nav is a superset
    // of the in-page tab strip (Org settings / Users / Sales Pairings /
    // BoB Upload / Lead Statuses / Lead Sources / Regions / Service
    // Offerings all live under this one tabbed page).
    { path: '/settings', label: 'Org settings', icon: SlidersHorizontal },
    { path: '/settings/users', label: 'Users', icon: Users },
    { path: '/settings/pairings', label: 'Sales Pairings', icon: Handshake },
    { path: '/settings/bob-upload', label: 'Delivery Snapshot', icon: Upload },
    { path: '/settings/lead-statuses', label: 'Lead Statuses', icon: Tag },
    { path: '/settings/lead-sources', label: 'Lead Sources', icon: Megaphone },
    { path: '/settings/ai-models', label: 'AI Models', icon: Bot },
    { path: '/settings/regions', label: 'Regions', icon: Globe },
    { path: '/settings/service-offerings', label: 'Service Offerings', icon: Briefcase },
    // 2026-07-11 nav-consistency fix — these four now live at /settings/*
    // (folded into Settings tabs; old /bulk-import etc. URLs redirect here).
    { path: '/settings/bulk-import', label: 'Bulk Import', icon: Upload },
    // The tab existed but had no nav entry, so the only way to reach the
    // outbound-email settings (and its "send test email" button — the fastest
    // answer to "is email broken?") was to already know the URL.
    { path: '/settings/email-integration', label: 'Email Integration', icon: Mail },
    { path: '/settings/email-digests', label: 'Email Digests', icon: Mail },
    { path: '/settings/email-hub', label: 'Email Hub', icon: Mail },
    { path: '/settings/deleted-records', label: 'Deleted Records', icon: Trash2 },
    // AE ramp benchmarks (0113) — Talent Solutions only (see canAccess).
    { path: '/settings/staffing-benchmarks', label: 'Staffing Benchmarks', icon: Gauge },
    { path: '/settings/knowledge-base', label: 'Knowledge Base', icon: Brain },
    // The platform control plane. Last in the list, and for a platform
    // operator it is the ONLY child that survives `canAccess` — so their
    // Settings row opens straight here rather than on an Org settings tab
    // they have no organization to configure.
    { path: '/settings/platform', label: 'Platform', icon: Building },
  ],
};

/** First-run: run the basics tour once, ever. Deferred a beat so the header and
 *  sidebar have laid out — measuring a target mid-mount puts the spotlight in
 *  the wrong place. */
function TourAutoStart() {
  const { startOnce } = useProductTour();
  useEffect(() => {
    const id = window.setTimeout(() => startOnce(APP_TOUR), 900);
    return () => window.clearTimeout(id);
  }, [startOnce]);
  return null;
}

export const AppLayout = ({ children }: { children: React.ReactNode }) => {
  const [collapsed, setCollapsed] = useState(false);
  const [mobileOpen, setMobileOpen] = useState(false);
  // Anchors the CommandPalette dropdown under this header search box —
  // it's part of this persistent header, so it stays mounted (and
  // measurable) regardless of which page opened the palette via Ctrl+K.
  const searchTriggerRef = useRef<HTMLButtonElement>(null);
  // Personal timezone preference — reachable by EVERY role from the avatar menu
  // (admin Settings is org-config-only; a rep/exec must still set their zone).
  const [tzOpen, setTzOpen] = useState(false);
  // The active display zone as reactive state — dates render through a module
  // var (not props), so subscribe here and remount the page on change so the
  // preference applies to every already-mounted view, not just the next nav.
  const displayTz = useSyncExternalStore(subscribeUserTimeZone, getUserTimeZone, getUserTimeZone);
  const location = useLocation();
  const navigate = useNavigate();
  const { logout, user } = useAuth();
  // Business division (lib/division.ts): Staffing users get the Staffing menu;
  // an administrator may switch which division they are looking at.
  const { isStaffing, canSwitch, division, setDivision } = useDivision();
  const NAV = isStaffing ? STAFFING_NAV : PRIMARY_NAV;
  const switchDivision = (d: Division) => {
    if (d === division) return;
    setDivision(d);
    // A full reload, not a client navigation: every mounted page, cache and
    // in-flight request belongs to the division being left.
    window.location.assign('/today');
  };

  // BUG-001 / BUG-007 — derive real identity + role-gated nav from the
  // authenticated user. No "John Doe" placeholders, no admin-route leakage
  // for sales reps.
  const role = user?.role ?? '';
  // False while the settings load, on error and while off — so a research
  // link never flashes on (the same rule as every research button).
  const researchOn = useResearchEnabled();
  const displayName = user?.name?.trim() || user?.email || '—';

  // Document title from the nav map — ONE place for all 24 pages (19 of
  // them never set a title; tab switching + history were unlabeled).
  // Longest matching path wins so /reports/quota beats /reports. Pages
  // with their own useDocumentTitle call still override (they run later).
  useEffect(() => {
    const allItems = [...PRIMARY_NAV, ...STAFFING_NAV].flatMap((g) =>
      g.items.flatMap((i) => [i, ...(i.children ?? [])]),
    );
    const match = allItems
      .filter((i) => location.pathname === i.path || location.pathname.startsWith(i.path + '/'))
      .sort((a, b) => b.path.length - a.path.length)[0];
    const extra: Record<string, string> = {
      '/deals': 'Deal Workspace',
      '/settings': 'Settings',
    };
    const extraMatch = Object.entries(extra).find(([p]) =>
      location.pathname === p || location.pathname.startsWith(p + '/'),
    );
    const label = match?.label ?? extraMatch?.[1];
    document.title = documentTitle(label);
  }, [location.pathname]);
  const displayEmail = user?.email ?? '—';
  const initials = (() => {
    const parts = (user?.name ?? '').trim().split(/\s+/).filter(Boolean);
    if (parts.length >= 2) return (parts[0][0] + parts[parts.length - 1][0]).toUpperCase();
    if (parts.length === 1 && parts[0].length > 0) return parts[0].slice(0, 2).toUpperCase();
    if (user?.email) return user.email.slice(0, 2).toUpperCase();
    return '—';
  })();
  // The role's name from the one label list (lib/roles.ts).
  const prettyRole = roleLabel(role);

  // Role-gating mirror of App.tsx ProtectedRoute — keep the shared entries
  // in sync. Role identifiers MUST match the backend `UserRole` enum
  // (src/models/user.py). Entries marked NAV-ONLY have NO App.tsx route
  // gate on purpose: their routes stay open (legacy bookmarks, redirect
  // targets) but the entry is hidden from daily nav per 005 §1.2 /
  // CTO-REVIEW-V1 C-9 (admin/catalog/legacy screens out of daily flow).
  //
  // The gates themselves (and REPORT_VIEWER) now live in lib/roleGates.ts and
  // are shared with App.tsx's router. This file used to keep its own copy with
  // an instruction to hand-mirror the other; three entries had already drifted,
  // and an unlisted path reads as ALLOWED below — so the sidebar rendered links
  // that ProtectedRoute then bounced.
  //
  // A path deliberately left OUT of the map is still treated as open here, which
  // remains how genuinely ungated destinations (legacy bookmarks, redirect
  // targets) stay reachable.
  const canAccess = (path: string) => {
    // A platform operator is allow-listed, not gated — see PLATFORM_ADMIN_PATHS.
    // Without this the "absent from ROLE_GATES means open" default below would
    // show them Leads, Accounts and the rest: pages that render empty because
    // their org holds no business data, which reads as a broken product rather
    // than a deliberate boundary.
    if (role === 'platform_admin') return platformAdminCanAccess(path);
    // Staffing view: only the Staffing destinations (+ admin Settings).
    if (isStaffing && !staffingCanAccess(path, role)) return false;
    // The benchmarks tab only exists in the Talent Solutions view.
    if (path === '/settings/staffing-benchmarks' && !isStaffing) return false;
    const allowed = ROLE_GATES[path];
    if (!allowed) return true;
    return allowed.includes(role);
  };

  // BUG-007 — hide sidebar entries the current role cannot access. A parent
  // destination stays visible when ANY of its children is accessible (e.g.
  // a sales_manager can't open /settings but CAN open /settings/pairings);
  // in that case the parent row links to the first accessible child so a
  // click never bounces off ProtectedRoute. Scenario 19 (005 §13): a rep's
  // nav carries no admin/catalog/leadership entry at all.
  type VisibleItem = NavItem & { linkPath: string; children: NavItem[] };
  const toVisible = (items: NavItem[]): VisibleItem[] =>
    items.flatMap((item) => {
      if (item.requiresResearch && !researchOn) return [];
      const children = (item.children ?? []).filter((c) => canAccess(c.path));
      const parentOk = canAccess(item.path);
      if (!parentOk && children.length === 0) return [];
      return [{ ...item, linkPath: parentOk ? item.path : children[0].path, children }];
    });
  // D365-style groups — filter each group's leaves by access; drop any group
  // that ends up empty (e.g. a rep sees no Intelligence leadership items).
  // toVisible() handles BOTH flat leaves and collapsible parents (Agent Ops):
  // it filters children by access and computes a linkPath fallback so a parent
  // whose own path is gated still opens its first accessible child.
  const visibleGroups = NAV
    .map((g) => ({ heading: g.heading, items: toVisible(g.items) }))
    .filter((g) => g.items.length > 0);
  // Audit Log first so it renders ABOVE Settings in the pinned utility block.
  //
  // A platform operator gets ONE flat entry instead. Routing them through the
  // collapsible Settings group would render "Settings ▸ Platform" — a
  // disclosure triangle over a single child, which is a menu pretending to be
  // a choice. Their nav has exactly one destination, so it should look like
  // one, and the label says what it is rather than making them open a section
  // to find out.
  const visibleSettings = role === 'platform_admin'
    ? toVisible([PLATFORM_SETTINGS_ITEM])
    : toVisible([AUDIT_LOG_ITEM, SETTINGS_ITEM]);

  // Sub-entries collapse by default; the section owning the current route
  // auto-expands, and the caret on a parent row toggles it manually.
  const [expandedItems, setExpandedItems] = useState<string[]>([]);
  const toggleItem = (path: string) => {
    setExpandedItems(prev =>
      prev.includes(path) ? prev.filter(p => p !== path) : [...prev, path]
    );
  };

  // Auto-expand the section that OWNS the current route — but only ON NAVIGATION,
  // by seeding `expandedItems`. `isOpen` (below) then reads `expandedItems` ALONE
  // and never force-opens an "active" section, so a manual caret-collapse STICKS
  // until the next navigation. (Previously `isOpen` OR-ed in `sectionActive`,
  // which pinned the current section permanently open — you couldn't collapse
  // Settings while standing on a Settings page.)
  useEffect(() => {
    const sections = [...visibleGroups.flatMap((g) => g.items), ...visibleSettings];
    const owner = sections.find(
      (it) =>
        it.children.length > 0 &&
        (it.path === location.pathname || it.children.some((c) => c.path === location.pathname)),
    );
    if (owner) {
      setExpandedItems((prev) => (prev.includes(owner.path) ? prev : [...prev, owner.path]));
    }
    // Section lists derive from stable role data; re-run only when the route changes.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [location.pathname]);

  // Flat nav link — a single entity destination (D365-style). No caret, no
  // children. Used for every primary-nav leaf under its section heading.
  const renderNavLink = (row: NavItem) => {
    const isActive = isNavItemActive(row, location.pathname);
    const link = (
      <Link
        key={row.path}
        to={row.path}
        data-tour={row.path === '/today' ? 'nav-today' : undefined}
        onClick={() => setMobileOpen(false)}
        className={`group relative flex items-center gap-3 rounded-lg px-3 py-2 text-sm font-medium transition-all ${
          // Collapsed rail is icon-only, so the icon must sit on the rail's
          // axis (fixed 2026-08-25). Without this the flex row defaults to
          // flex-start and left-aligned the 18px icon inside a full-width
          // highlight box — the active pill looked off-centre because it was.
          collapsed ? 'justify-center' : ''
        } ${
          isActive ? 'bg-primary/10 text-primary'
          // Today sits alone at the top with no section header above it
          // (CLAUDE.md: pinned, ungrouped) and carries a second (timestamp)
          // line, so at rest it read as a static clock widget rather than a
          // nav button — every other item's "this is clickable" cue only
          // appears on hover. Give Today a faint permanent border so its
          // button-shape doesn't depend on the reader hovering first.
          : row.path === '/today' ? 'border border-border/60 text-muted-foreground hover:bg-accent hover:text-accent-foreground'
          : 'text-muted-foreground hover:bg-accent hover:text-accent-foreground'
        }`}
      >
        {isActive && (
          <motion.div
            layoutId="sidebar-active"
            className="absolute inset-0 rounded-lg bg-primary/10"
            transition={{ type: 'spring', bounce: 0.2, duration: 0.6 }}
          />
        )}
        <row.icon className="relative shrink-0 h-4.5 w-4.5" />
        <AnimatePresence>
          {!collapsed && (
            <motion.span
              initial={{ opacity: 0, width: 0 }}
              animate={{ opacity: 1, width: 'auto' }}
              exit={{ opacity: 0, width: 0 }}
              className="relative overflow-hidden whitespace-nowrap"
            >
              {row.label}
              {/* Today is the front door and the only dated destination —
                  showing the date here answers "what day is it?" without
                  opening the page. */}
              {row.path === '/today' && (
                <TodayStamp tz={displayTz} compact className="block text-xs font-normal opacity-70" />
              )}
            </motion.span>
          )}
        </AnimatePresence>
      </Link>
    );
    // Collapsed rail is icon-only — surface the label on hover via a portaled
    // Radix tooltip (the nav's overflow can't clip it). Expanded shows the
    // label already, so no tooltip.
    if (!collapsed) return link;
    return (
      <Tooltip key={row.path} delayDuration={0}>
        <TooltipTrigger asChild>{link}</TooltipTrigger>
        <TooltipContent side="right" sideOffset={8}>
          {row.path === '/today'
            ? <span className="flex items-center gap-1.5">{row.label}<TodayStamp tz={displayTz} className="opacity-80" /></span>
            : row.label}
        </TooltipContent>
      </Tooltip>
    );
  };

  // Renders one nav section (parent row + collapsible children). Shared by the
  // primary destination list and the pinned Settings utility so both look and
  // behave identically.
  const renderSection = (item: VisibleItem) => {
    const isOpen = !collapsed && expandedItems.includes(item.path);

    const renderRow = (row: NavItem, linkTo: string, child = false, caret = false) => {
      const isActive = isNavItemActive(row, location.pathname);
      const link = (
        <Link
          to={linkTo}
          onClick={() => {
            setMobileOpen(false);
            // A parent-with-children row: clicking the label toggles its
            // sub-entries too (not just the caret). On first navigation the
            // auto-expand effect opens the owning section; clicking the label
            // again while already on it collapses/expands (the effect only
            // fires on a path change, so the toggle sticks).
            if (caret && !collapsed) toggleItem(item.path);
          }}
          className={`group relative flex flex-1 items-center gap-3 rounded-lg py-2 text-sm font-medium transition-all ${
            // Same centring rule as the primary rows above — the collapsed rail
            // has one axis and every icon belongs on it. (Child rows never
            // render while collapsed, so their indent is an expanded-only case.)
            collapsed ? 'justify-center px-3' : child ? 'pl-9 pr-3' : 'px-3'
          } ${
            isActive
              ? 'bg-primary/10 text-primary'
              : 'text-muted-foreground hover:bg-accent hover:text-accent-foreground'
          }`}
        >
          {isActive && (
            <motion.div
              layoutId="sidebar-active"
              className="absolute inset-0 rounded-lg bg-primary/10"
              transition={{ type: 'spring', bounce: 0.2, duration: 0.6 }}
            />
          )}
          <row.icon className={`relative shrink-0 ${child ? 'h-4 w-4' : 'h-4.5 w-4.5'}`} />
          <AnimatePresence>
            {!collapsed && (
              <motion.span
                initial={{ opacity: 0, width: 0 }}
                animate={{ opacity: 1, width: 'auto' }}
                exit={{ opacity: 0, width: 0 }}
                className="relative overflow-hidden whitespace-nowrap"
              >
                {row.label}
              </motion.span>
            )}
          </AnimatePresence>
        </Link>
      );
      return (
        <div key={row.path} className="relative flex items-center">
          {/* Collapsed rail is icon-only — a Radix tooltip (portaled, so the
              nav's overflow can't clip it) surfaces the label on hover. When
              expanded the label is already visible, so no tooltip. */}
          {collapsed ? (
            <Tooltip delayDuration={0}>
              <TooltipTrigger asChild>{link}</TooltipTrigger>
              <TooltipContent side="right" sideOffset={8}>{row.label}</TooltipContent>
            </Tooltip>
          ) : (
            link
          )}
          {caret && !collapsed && (
            <button
              type="button"
              onClick={() => toggleItem(item.path)}
              aria-label={`${isOpen ? 'Collapse' : 'Expand'} ${item.label} sub-entries`}
              aria-expanded={isOpen}
              className="absolute right-1.5 rounded-md p-1 text-muted-foreground hover:bg-accent hover:text-foreground"
            >
              <motion.div animate={{ rotate: isOpen ? 0 : -90 }} transition={{ duration: 0.2 }}>
                <ChevronDown className="h-3.5 w-3.5" />
              </motion.div>
            </button>
          )}
        </div>
      );
    };

    return (
      <div key={item.path} className="space-y-0.5">
        {renderRow(item, item.linkPath, false, item.children.length > 0)}
        <AnimatePresence initial={false}>
          {isOpen && item.children.length > 0 && (
            <motion.div
              initial={{ height: 0, opacity: 0 }}
              animate={{ height: 'auto', opacity: 1 }}
              exit={{ height: 0, opacity: 0 }}
              transition={{ duration: 0.2 }}
              className="overflow-hidden"
            >
              <div className="ml-5 border-l border-border/60 pl-1 space-y-0.5">
                {item.children.map((c) => renderRow(c, c.path, true))}
              </div>
            </motion.div>
          )}
        </AnimatePresence>
      </div>
    );
  };

  return (
    <ProductTourProvider>
    <div className="flex h-screen overflow-hidden bg-background">
      {!isStaffing && <CommandPalette anchorRef={searchTriggerRef} />}
      {!isStaffing && <TourAutoStart />}
      {/* Mobile overlay */}
      <AnimatePresence>
        {mobileOpen && (
          <motion.div
            initial={{ opacity: 0 }}
            animate={{ opacity: 1 }}
            exit={{ opacity: 0 }}
            className="fixed inset-0 z-40 bg-background/80 backdrop-blur-sm lg:hidden"
            onClick={() => setMobileOpen(false)}
          />
        )}
      </AnimatePresence>

      {/* Sidebar */}
      <motion.aside
        initial={false}
        animate={{ width: collapsed ? 72 : 260 }}
        className={`fixed inset-y-0 left-0 z-50 flex flex-col border-r border-border bg-card transition-transform lg:relative lg:translate-x-0 ${
          mobileOpen ? 'translate-x-0' : '-translate-x-full'
        }`}
      >
        {/* Logo = HOME LINK, always (UAT fix 2026-08-25).
            It used to be a dead `disabled` button when expanded, and the
            sidebar's only EXPAND toggle when collapsed — so clicking the
            product logo never took you home from anywhere in the app, which
            is the one thing a logo is universally expected to do. The toggle
            has its own control now (see the edge chevron below), which is what
            frees this slot to be the link it always looked like.
            Both halves (mark + wordmark) are inside the one <Link>, the way
            every product header behaves — clicking the words is not a miss.
            `setMobileOpen(false)` because on mobile this lives in an overlay
            drawer: navigating without closing it leaves the drawer covering
            the page you just asked for. */}
        <div className="flex h-16 items-center gap-2 border-b border-border px-3">
          <Link
            to="/today"
            onClick={() => setMobileOpen(false)}
            aria-label={`${BRAND_NAME} — go to Today`}
            title="Go to Today"
            className={cn(
              'flex min-w-0 items-center rounded-lg outline-none focus-visible:ring-2 focus-visible:ring-ring',
              // Collapsed: sit the mark on the same axis as the nav icons below
              // it, or the rail reads as two columns. `gap-0` matters because
              // the wordmark is always rendered (max-w-0) — an 8px gap to a
              // zero-width sibling would shove the mark 4px off the axis.
              collapsed ? 'w-full justify-center gap-0' : 'gap-2',
            )}
          >
            {/* A CSS transition on an ALWAYS-RENDERED node, deliberately not
                AnimatePresence (fixed 2026-08-25). The wordmark used to be
                conditionally mounted and animated `width: 0 -> 'auto'`, which
                cost a remount plus Framer's measure pass: probed at ~60-90ms
                after the click with the node absent from the DOM entirely, then
                popping in already opaque. Collapsing looked fine because hiding
                is forgiving; opening read as a lag then a jump.
                max-width (not width) is the point — there is nothing to
                measure, so the browser transitions it on the same frame the
                class flips, in step with the rail's own width animation.
                aria-hidden while collapsed so the accessible name stays the
                Link's own label rather than being doubled by clipped text. */}
            <span
              aria-hidden={collapsed}
              className={cn(
                'overflow-hidden whitespace-nowrap text-lg font-bold tracking-tight',
                'transition-[max-width,opacity] duration-200 ease-out',
                collapsed ? 'max-w-0 opacity-0' : 'max-w-[200px] opacity-100',
              )}
            >
              <span className="block">{BRAND_NAME}</span>
              {/* UNDER the wordmark, not beside it. As a pill on the same row
                  it competed with the logo for a 200px budget and clipped it
                  to "BizzBu" — the brand losing an argument with a label about
                  the brand. Stacked, it costs no horizontal space at all.

                  Plain MUTED text, not a chip and not an accent colour: this
                  is a quiet statement of context, and a tinted pill beside a
                  logo reads as a badge on the product name — a claim about
                  the brand rather than a note about the view. `leading-none`
                  keeps it compact, and a small top margin stops the two
                  lines touching — set tight, they read as one clipped word.

                  Inside the animated wrapper so it collapses WITH the
                  wordmark; the collapsed rail shows the short code instead
                  (rendered separately below). */}
              {(canSwitch || isStaffing) && (
                <span
                  data-testid="division-indicator"
                  title={`You are viewing the ${DIVISION_LABEL[division]} side of the business`}
                  className="mt-1 block text-xs font-medium leading-none text-muted-foreground"
                >
                  {DIVISION_LABEL[division]}
                </span>
              )}
            </span>
          </Link>
          {/* WHICH SIDE OF THE BUSINESS THIS IS.

              The account menu is where you CHANGE division; this is where you
              SEE it without going looking. Two different jobs: an admin who
              switched to Staffing and then forgot needs the answer in their
              peripheral vision, not two clicks away — otherwise the product
              reads as broken ("where did my opportunities go?").

              Shown only when it could be OTHERWISE: you can switch (an admin
              sees both), or you are in the non-default division. For a
              Services-only org — most of them — this renders nothing, because
              a permanent "Services" label is noise explaining a distinction
              that org does not have.

              Collapsed, the words do not fit, so it becomes a short code; the
              signal has to survive the rail, which is the state an admin who
              lives in the product is most often in. Still 12px: the density
              rule does not get an exception for being short of room.

              Deliberately NOT a second accent colour per division. One brand —
              two palettes starts to read as two products rather than two sides
              of one. */}
          {/* Nothing in the collapsed rail. An abbreviation nobody asked for
              is a second thing to decode next to a logo that already
              identifies the product; the label returns in full the moment the
              sidebar opens, and the account menu always states it. */}
        </div>

        {/* The sidebar toggle — ONE control, both directions, riding the right
            border at header height.
            Why here and not in the header row: the toggle previously had no
            control at all in the collapsed state (the logo absorbed the job),
            and the 72px rail minus padding leaves ~48px — not enough for the
            logo and a real touch target side by side. Stacking one underneath
            would re-introduce exactly the vertical cost an earlier pass removed
            when it moved this out of its own bottom row. An edge control costs
            zero height and zero width in either state.
            Desktop-only (`lg:flex`), matching the previous collapse button:
            on mobile the sidebar is a drawer with its own Menu/overlay. */}
        <button
          type="button"
          onClick={() => setCollapsed((c) => !c)}
          aria-label={collapsed ? 'Expand sidebar' : 'Collapse sidebar'}
          aria-expanded={!collapsed}
          title={collapsed ? 'Expand sidebar' : 'Collapse sidebar'}
          data-testid="sidebar-toggle"
          // top-5 centres the 24px control in the 64px (h-16) header row.
          className="absolute top-5 -right-3 z-10 hidden h-6 w-6 items-center justify-center rounded-full border border-border bg-card text-muted-foreground shadow-sm transition-colors hover:bg-accent hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring lg:flex"
        >
          {collapsed ? <ChevronRight className="h-3.5 w-3.5" /> : <ChevronLeft className="h-3.5 w-3.5" />}
        </button>

        {/* D365-standard navigation — plain section headers with flat,
            entity-named links. Groups drop out when a role sees none of
            their leaves. */}
        {/* `min-h-0` is load-bearing, not decorative. A flex child defaults to
            min-height:auto, so this nav refused to shrink below its own content:
            it grew past the viewport and `overflow-y-auto` never engaged, which
            is why the expanded Settings group was CLIPPED at the bottom
            ("Knowledge Base" cut in half) with no scrollbar. With the floor
            removed the nav bounds itself to the sidebar and scrolls internally. */}
        {/* A platform operator has exactly ONE destination, and the pinned
            bottom block would leave it hugging the account row with an empty
            rail above — reading as a nav that failed to load rather than one
            with nothing else in it. With no primary groups to render, this
            flexible area is empty, so centring the single entry inside it puts
            the only thing they can click where the eye already is. */}
        <nav
          data-tour="nav-primary"
          className={`min-h-0 flex-1 overflow-y-auto p-3${
            role === 'platform_admin' ? ' flex flex-col justify-center' : ''
          }`}
        >
          {role === 'platform_admin' && (
            <div className="space-y-0.5">
              {visibleSettings.map((item) => renderSection(item))}
            </div>
          )}
          {visibleGroups.map((group, gi) => (
            <div key={group.heading ?? `g${gi}`} className={gi > 0 ? 'mt-4' : ''}>
              {group.heading && !collapsed && (
                <p className="px-3 pb-1 text-[11px] font-semibold uppercase tracking-wider text-muted-foreground/60">
                  {group.heading}
                </p>
              )}
              <div className="space-y-0.5">
                {group.items.map((item) =>
                  item.children.length > 0 ? renderSection(item) : renderNavLink(item),
                )}
              </div>
            </div>
          ))}
        </nav>

        {/* Utility area — Settings pinned at the bottom (admin/config, not a
            primary destination). Hidden entirely for roles with no access. */}
        {/* Settings gets its OWN scroll area. Expanded, this block holds 14
            sub-items; because it sat outside the scrollable nav above and could
            not scroll, it grew tall, squeezed the primary nav (which is the only
            flexible sibling) and had its own last entries clipped off the bottom
            of the screen with no way to reach them.
            `shrink-0` stops it being squeezed in turn, and the max-height caps how
            much of the rail it may claim before scrolling internally — so the
            primary nav keeps usable space and every settings entry stays
            reachable. */}
        {visibleSettings.length > 0 && role !== 'platform_admin' && (
          <div className="max-h-[45vh] shrink-0 space-y-0.5 overflow-y-auto border-t border-border p-3">
            {visibleSettings.map((item) => renderSection(item))}
          </div>
        )}

        {/* Account — persistent identity in the rail (name + role visible at
            rest, which the top-right avatar hides until clicked). Renders the
            SAME shared UserMenu; opens up (expanded) or to the side (collapsed).
            Always shown — every role has an identity, unlike admin-only
            Settings above. */}
        {/* shrink-0: the identity row is the one thing that must never be
            squeezed away — it is how a user knows who they are signed in as. */}
        <div className="shrink-0 border-t border-border p-3">
          <UserMenu
            trigger={
              <button
                aria-label="Account menu"
                className={`flex w-full items-center rounded-lg p-2 transition-colors hover:bg-accent ${
                  collapsed ? 'justify-center' : 'gap-2 text-left'
                }`}
              >
                <span className="flex h-8 w-8 shrink-0 items-center justify-center rounded-full gradient-primary text-xs font-bold text-primary-foreground">
                  {initials}
                </span>
                {!collapsed && (
                  <>
                    <span className="flex min-w-0 flex-1 flex-col">
                      <span className="truncate text-sm font-medium">{displayName}</span>
                      <span className="truncate text-xs text-muted-foreground">{prettyRole}</span>
                    </span>
                    <ChevronDown className="h-4 w-4 shrink-0 text-muted-foreground" />
                  </>
                )}
              </button>
            }
            side={collapsed ? 'right' : 'top'}
            align={collapsed ? 'end' : 'start'}
            displayName={displayName}
            displayEmail={displayEmail}
            prettyRole={prettyRole}
            canAccessSettings={canAccess('/settings')}
            division={division}
            divisionLabel={DIVISION_LABEL[division]}
            onSwitchDivision={canSwitch ? switchDivision : undefined}
            onOpenTimezone={() => setTimeout(() => setTzOpen(true), 0)}
            onLogout={() => { logout(); navigate('/'); }}
          />
        </div>
      </motion.aside>

      {/* Main content */}
      <div className="flex flex-1 flex-col overflow-hidden">
        {/* Top bar
            `backdrop-blur-sm` on the header creates a stacking
            context, which traps the NotificationCenter popover's
            `z-50` inside the header's local layer. Without an
            explicit z-index on the header itself, the sibling
            main-content region (later in DOM) paints on top and
            the notification popover appears to be pushed under
            deck cards below. Setting `relative z-40` here lifts
            the whole header stack above the main-content region
            so the popover overlays cards properly. */}
        <header className="relative z-40 flex h-16 shrink-0 items-center justify-between gap-4 border-b border-border bg-card/50 px-4 backdrop-blur-sm lg:px-6">
          <div className="flex items-center gap-3">
            <button
              onClick={() => setMobileOpen(true)}
              className="rounded-lg p-2 text-muted-foreground hover:bg-accent lg:hidden"
            >
              <Menu className="h-5 w-5" />
            </button>
            {!isStaffing && (
            <button
              ref={searchTriggerRef}
              onClick={() => window.dispatchEvent(new KeyboardEvent('keydown', { key: 'k', metaKey: true }))}
              className="relative hidden items-center gap-2 sm:flex"
            >
              <Search data-tour="global-search" className="absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-muted-foreground" />
              <div className="h-9 w-72 rounded-lg border border-input bg-background pl-9 pr-4 text-sm flex items-center text-muted-foreground cursor-pointer hover:border-primary/30 transition-colors">
                Search... <kbd className="ml-auto rounded border border-border bg-muted px-1.5 py-0.5 text-xs font-mono">⌘K</kbd>
              </div>
            </button>
            )}
            {!isStaffing && <TourButton />}
            {/* The division moved into the ACCOUNT MENU (UserMenu). It was a
                Services|Staffing tab pair pinned beside the logo: the most
                prominent control in the product, for a setting only an admin
                may change and nobody changes twice a day. It belongs with the
                rest of "who am I and what am I looking at". */}
          </div>
          <div className="flex items-center gap-2">
            <ThemeToggle />
            <BookmarksMenu />
            <span data-tour="notifications"><NotificationCenter /></span>
            {!isStaffing && (
            <button
              data-tour="ask-staffmind"
              onClick={() => navigate('/ai-assistant')}
              aria-label="Open Ask StaffMind"
              title="Ask StaffMind"
              className="rounded-lg p-2 text-muted-foreground transition-colors hover:bg-accent"
            >
              <MessagesSquare className="h-5 w-5" />
            </button>
            )}
            {/* Top-right avatar — the D365/Salesforce-standard account control.
                Renders the ONE shared UserMenu (same menu as the sidebar-footer
                identity block; see UserMenu). */}
            <UserMenu
              trigger={
                <button
                  data-tour="account-menu"
                  aria-label="Account menu"
                  className="ml-2 flex h-9 w-9 items-center justify-center rounded-full gradient-primary text-xs font-bold text-primary-foreground cursor-pointer ring-offset-background transition-opacity hover:opacity-90"
                >
                  {initials}
                </button>
              }
              side="bottom"
              align="end"
              displayName={displayName}
              displayEmail={displayEmail}
              prettyRole={prettyRole}
              canAccessSettings={canAccess('/settings')}
              division={division}
              divisionLabel={DIVISION_LABEL[division]}
              onSwitchDivision={canSwitch ? switchDivision : undefined}
              onOpenTimezone={() => setTimeout(() => setTzOpen(true), 0)}
              onLogout={() => { logout(); navigate('/'); }}
            />
            {/* Timezone preference dialog — controlled, ONE instance shared by
                both UserMenu triggers (portaled, so JSX location is irrelevant). */}
            <Dialog open={tzOpen} onOpenChange={setTzOpen}>
              <DialogContent className="sm:max-w-lg">
                <DialogHeader>
                  <DialogTitle>Timezone</DialogTitle>
                  <DialogDescription>
                    Set the zone all dates &amp; times display in. Applies instantly across the app.
                  </DialogDescription>
                </DialogHeader>
                <TimezonePicker embedded />
              </DialogContent>
            </Dialog>
          </div>
        </header>

        {/* Page content */}
        {/* `relative`: an absolutely positioned descendant with no positioned
            ancestor (a screen-reader-only label, say) is otherwise placed
            against the BODY — it stretched the document past the window and
            the whole layout, sidebar included, scrolled up with it. */}
        <main className="relative flex-1 overflow-y-auto">
          <motion.div
            key={`${location.pathname}::${displayTz}`}
            initial={{ opacity: 0, y: 8 }}
            animate={{ opacity: 1, y: 0 }}
            transition={{ duration: 0.3 }}
            className="px-4 py-3 lg:px-6 lg:py-4"
          >
            {/* Contain a page render error to the content area — the sidebar +
                header shell stay usable (a single bad page must never blank the
                whole app). Resets on navigation. */}
            <RouteErrorBoundary resetKey={location.pathname}>
              {children}
            </RouteErrorBoundary>
          </motion.div>
        </main>
      </div>
    </div>
    </ProductTourProvider>
  );
};
