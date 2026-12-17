import { Suspense, useCallback, useEffect, useRef, useState, useSyncExternalStore } from 'react';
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
import { PageLoader } from './PageLoader';
import {
  DropdownMenu, DropdownMenuContent, DropdownMenuItem,
  DropdownMenuLabel, DropdownMenuSeparator, DropdownMenuTrigger,
} from '../ui/dropdown-menu';
import { subscribeUserTimeZone, getUserTimeZone, formatTimeWithSeconds } from '@/lib/format';
import { cn } from '@/lib/utils';
import { ROLE_GATES, platformAdminCanAccess } from '@/lib/roleGates';
import { roleLabel } from '@/lib/roles';
import { useResearchEnabled } from '@/lib/useOrgSettings';
import { ProductTourProvider, useProductTour } from '../tour/ProductTour';
import { APP_TOUR } from '../tour/tourSteps';
import { TourButton } from './TourMenu';

function TodayStamp({
  tz, compact = false, className = '',
}: { tz: string; compact?: boolean; className?: string }) {
  const compute = useCallback(() => {
    const now = new Date();
    return {
      date: now.toLocaleDateString(undefined, {
        timeZone: tz,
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
  activeMatch?: string[];
  requiresResearch?: boolean;
};
type NavGroup = { heading?: string; items: NavItem[] };

const isNavItemActive = (row: NavItem, pathname: string): boolean =>
  pathname === row.path ||
  (row.activeMatch?.some((p) => pathname === p || pathname.startsWith(p + '/')) ?? false);

const PRIMARY_NAV: NavGroup[] = [
  { items: [{ path: '/today', label: 'Today', icon: Sun }] },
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
    items: [
      { path: '/ai-assistant', label: 'Ask StaffMind', icon: Bot },
      { path: '/following', label: 'Following', icon: Eye, requiresResearch: true },
    ],
  },
];

const STAFFING_NAV: NavGroup[] = [
  { items: [{ path: '/today', label: 'Today', icon: Sun }] },
  {
    heading: 'Sales',
    items: [
      { path: '/leads', label: 'Leads', icon: Zap },
      { path: '/requirements', label: 'Opportunities', icon: ClipboardList },
      { path: '/activities', label: 'Activities', icon: CalendarDays },
    ],
  },
  {
    heading: 'Customers',
    items: [
      { path: '/accounts', label: 'Accounts', icon: Building },
      { path: '/contacts', label: 'Contacts', icon: Users },
      { path: '/following', label: 'Following', icon: Eye, requiresResearch: true },
    ],
  },
];

const AUDIT_LOG_ITEM: NavItem = {
  path: '/audit-log', label: 'Audit Log', icon: History,
};

const PLATFORM_SETTINGS_ITEM: NavItem = {
  path: '/settings/platform', label: 'Platform Settings', icon: Building,
};

const SETTINGS_ITEM: NavItem = {
  path: '/settings', label: 'Settings', icon: Settings,
  children: [
    { path: '/settings', label: 'Org settings', icon: SlidersHorizontal },
    { path: '/settings/users', label: 'Users', icon: Users },
    { path: '/settings/pairings', label: 'Sales Pairings', icon: Handshake },
    { path: '/settings/bob-upload', label: 'Delivery Snapshot', icon: Upload },
    { path: '/settings/lead-statuses', label: 'Lead Statuses', icon: Tag },
    { path: '/settings/lead-sources', label: 'Lead Sources', icon: Megaphone },
    { path: '/settings/ai-models', label: 'AI Models', icon: Bot },
    { path: '/settings/regions', label: 'Regions', icon: Globe },
    { path: '/settings/service-offerings', label: 'Service Offerings', icon: Briefcase },
    { path: '/settings/bulk-import', label: 'Bulk Import', icon: Upload },
    { path: '/settings/email-integration', label: 'Email Integration', icon: Mail },
    { path: '/settings/email-digests', label: 'Email Digests', icon: Mail },
    { path: '/settings/email-hub', label: 'Email Hub', icon: Mail },
    { path: '/settings/deleted-records', label: 'Deleted Records', icon: Trash2 },
    { path: '/settings/staffing-benchmarks', label: 'Staffing Benchmarks', icon: Gauge },
    { path: '/settings/knowledge-base', label: 'Knowledge Base', icon: Brain },
    { path: '/settings/platform', label: 'Platform', icon: Building },
  ],
};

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
  const searchTriggerRef = useRef<HTMLButtonElement>(null);
  const [tzOpen, setTzOpen] = useState(false);
  const displayTz = useSyncExternalStore(subscribeUserTimeZone, getUserTimeZone, getUserTimeZone);
  const location = useLocation();
  const navigate = useNavigate();
  const { logout, user } = useAuth();
  const { isStaffing, canSwitch, division, setDivision } = useDivision();
  const NAV = isStaffing ? STAFFING_NAV : PRIMARY_NAV;
  const switchDivision = (d: Division) => {
    if (d === division) return;
    setDivision(d);
    window.location.assign('/today');
  };

  const role = user?.role ?? '';
  const researchOn = useResearchEnabled();
  const displayName = user?.name?.trim() || user?.email || '—';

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
  const prettyRole = roleLabel(role);

  const canAccess = (path: string) => {
    if (role === 'platform_admin') return platformAdminCanAccess(path);
    if (isStaffing && !staffingCanAccess(path, role)) return false;
    if (path === '/settings/staffing-benchmarks' && !isStaffing) return false;
    const allowed = ROLE_GATES[path];
    if (!allowed) return true;
    return allowed.includes(role);
  };

  type VisibleItem = NavItem & { linkPath: string; children: NavItem[] };
  const toVisible = (items: NavItem[]): VisibleItem[] =>
    items.flatMap((item) => {
      if (item.requiresResearch && !researchOn) return [];
      const children = (item.children ?? []).filter((c) => canAccess(c.path));
      const parentOk = canAccess(item.path);
      if (!parentOk && children.length === 0) return [];
      return [{ ...item, linkPath: parentOk ? item.path : children[0].path, children }];
    });
  const visibleGroups = NAV
    .map((g) => ({ heading: g.heading, items: toVisible(g.items) }))
    .filter((g) => g.items.length > 0);
  const visibleSettings = role === 'platform_admin'
    ? toVisible([PLATFORM_SETTINGS_ITEM])
    : toVisible([AUDIT_LOG_ITEM, SETTINGS_ITEM]);

  const [expandedItems, setExpandedItems] = useState<string[]>([]);
  const toggleItem = (path: string) => {
    setExpandedItems(prev =>
      prev.includes(path) ? prev.filter(p => p !== path) : [...prev, path]
    );
  };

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
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [location.pathname]);

  const renderNavLink = (row: NavItem) => {
    const isActive = isNavItemActive(row, location.pathname);
    const link = (
      <Link
        key={row.path}
        to={row.path}
        data-tour={row.path === '/today' ? 'nav-today' : undefined}
        onClick={() => setMobileOpen(false)}
        className={`group relative flex items-center gap-3 rounded-lg px-3 py-2 text-sm font-medium transition-all ${
          collapsed ? 'justify-center' : ''
        } ${
          isActive ? 'text-sidebar-accent-foreground'
          : row.path === '/today' ? 'border border-sidebar-border text-sidebar-foreground hover:bg-sidebar-accent hover:text-sidebar-accent-foreground'
          : 'text-sidebar-foreground hover:bg-sidebar-accent/60 hover:text-sidebar-accent-foreground'
        }`}
      >
        {isActive && (
          <motion.div
            layoutId="sidebar-active"
            className="absolute inset-0 rounded-md bg-sidebar-accent shadow-[inset_2px_0_0_hsl(var(--sidebar-primary))]"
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
              {row.path === '/today' && (
                <TodayStamp tz={displayTz} compact className="block text-xs font-normal opacity-70" />
              )}
            </motion.span>
          )}
        </AnimatePresence>
      </Link>
    );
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

  const renderSection = (item: VisibleItem) => {
    const isOpen = !collapsed && expandedItems.includes(item.path);

    const renderRow = (row: NavItem, linkTo: string, child = false, caret = false) => {
      const isActive = isNavItemActive(row, location.pathname);
      const link = (
        <Link
          to={linkTo}
          onClick={() => {
            setMobileOpen(false);
            if (caret && !collapsed) toggleItem(item.path);
          }}
          className={`group relative flex flex-1 items-center gap-3 rounded-lg py-2 text-sm font-medium transition-all ${
            collapsed ? 'justify-center px-3' : child ? 'pl-9 pr-3' : 'px-3'
          } ${
            isActive
              ? 'text-sidebar-accent-foreground'
              : 'text-sidebar-foreground hover:bg-sidebar-accent/60 hover:text-sidebar-accent-foreground'
          }`}
        >
          {isActive && (
            <motion.div
              layoutId="sidebar-active"
              className="absolute inset-0 rounded-md bg-sidebar-accent shadow-[inset_2px_0_0_hsl(var(--sidebar-primary))]"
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
              className="absolute right-1.5 rounded-md p-1 text-sidebar-foreground/70 hover:bg-sidebar-accent hover:text-sidebar-accent-foreground"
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
              <div className="ml-5 border-l border-sidebar-border pl-1 space-y-0.5">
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

      <motion.aside
        initial={false}
        animate={{ width: collapsed ? 72 : 260 }}
        className={`fixed inset-y-0 left-0 z-50 flex flex-col border-r border-sidebar-border bg-sidebar text-sidebar-foreground transition-transform lg:relative lg:translate-x-0 ${
          mobileOpen ? 'translate-x-0' : '-translate-x-full'
        }`}
      >
        <div className="flex h-16 items-center gap-2 border-b border-sidebar-border px-3">
          <Link
            to="/today"
            onClick={() => setMobileOpen(false)}
            aria-label={`${BRAND_NAME} — go to Today`}
            title="Go to Today"
            className={cn(
              'flex min-w-0 items-center rounded-lg outline-none focus-visible:ring-2 focus-visible:ring-ring',
              collapsed ? 'w-full justify-center gap-0' : 'gap-2',
            )}
          >
            <span
              aria-hidden={collapsed}
              className={cn(
                'overflow-hidden whitespace-nowrap text-lg font-semibold tracking-tight text-sidebar-accent-foreground',
                'transition-[max-width,opacity] duration-200 ease-out',
                collapsed ? 'max-w-0 opacity-0' : 'max-w-[200px] opacity-100',
              )}
            >
              <span className="block">{BRAND_NAME}</span>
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
        </div>

        <button
          type="button"
          onClick={() => setCollapsed((c) => !c)}
          aria-label={collapsed ? 'Expand sidebar' : 'Collapse sidebar'}
          aria-expanded={!collapsed}
          title={collapsed ? 'Expand sidebar' : 'Collapse sidebar'}
          data-testid="sidebar-toggle"
          className="absolute top-5 -right-3 z-10 hidden h-6 w-6 items-center justify-center rounded-full border border-border bg-card text-muted-foreground shadow-sm transition-colors hover:bg-accent hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring lg:flex"
        >
          {collapsed ? <ChevronRight className="h-3.5 w-3.5" /> : <ChevronLeft className="h-3.5 w-3.5" />}
        </button>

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
                <p className="px-3 pb-1 text-xs font-medium text-sidebar-foreground/50">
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

        {visibleSettings.length > 0 && role !== 'platform_admin' && (
          <div className="max-h-[45vh] shrink-0 space-y-0.5 overflow-y-auto border-t border-sidebar-border p-3">
            {visibleSettings.map((item) => renderSection(item))}
          </div>
        )}

        <div className="shrink-0 border-t border-sidebar-border p-3">
          <UserMenu
            trigger={
              <button
                aria-label="Account menu"
                className={`flex w-full items-center rounded-lg p-2 transition-colors hover:bg-sidebar-accent ${
                  collapsed ? 'justify-center' : 'gap-2 text-left'
                }`}
              >
                <span className="flex h-8 w-8 shrink-0 items-center justify-center rounded-full gradient-primary text-xs font-bold text-primary-foreground">
                  {initials}
                </span>
                {!collapsed && (
                  <>
                    <span className="flex min-w-0 flex-1 flex-col">
                      <span className="truncate text-sm font-medium text-sidebar-accent-foreground">{displayName}</span>
                      <span className="truncate text-xs text-sidebar-foreground/70">{prettyRole}</span>
                    </span>
                    <ChevronDown className="h-4 w-4 shrink-0 text-sidebar-foreground/70" />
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

      <div className="flex flex-1 flex-col overflow-hidden">
        <header className="relative z-40 flex h-14 shrink-0 items-center justify-between gap-4 border-b border-border bg-card px-4 lg:px-6">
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
              <div className="h-9 w-80 rounded-md border border-input bg-background pl-9 pr-3 text-sm flex items-center text-muted-foreground cursor-pointer hover:border-primary/40 transition-colors">
                Search... <kbd className="ml-auto rounded border border-border bg-muted px-1.5 py-0.5 text-xs font-mono">⌘K</kbd>
              </div>
            </button>
            )}
            {!isStaffing && <TourButton />}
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

        <main className="relative flex-1 overflow-y-auto">
          <motion.div
            key={`${location.pathname}::${displayTz}`}
            initial={{ opacity: 0 }}
            animate={{ opacity: 1 }}
            transition={{ duration: 0.12 }}
            className="mx-auto w-full max-w-[1600px] px-4 py-4 lg:px-8 lg:py-6"
          >
            <RouteErrorBoundary resetKey={location.pathname}>
              <Suspense fallback={<PageLoader />}>{children}</Suspense>
            </RouteErrorBoundary>
          </motion.div>
        </main>
      </div>
    </div>
    </ProductTourProvider>
  );
};
