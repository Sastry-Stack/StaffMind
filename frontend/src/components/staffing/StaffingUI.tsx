/**
 * Staffing UI kit — the building blocks of the signed-off V1 screens
 * (StaffMind-for-Staffing-V1-Screens): breadcrumb header, section panel, chip bar,
 * avatar, activity timeline, agreement and status pills.
 *
 * Stat tiles are the app's ONE MetricCard (rule 12); dialogs are shadcn; the
 * timeline reads the ONE composed feed (GET /staffing/timeline).
 */
import type { ReactNode } from 'react';
import { Link } from 'react-router-dom';
import {
  ArrowLeft, CalendarCheck, CalendarDays, CheckCircle2, CircleDot, ClipboardCheck, ClipboardList, GitBranch,
  Mail, MessageSquare, Phone, StickyNote, UserCheck, UserPlus, X, XCircle, Zap,
} from 'lucide-react';
import { useRemoteData } from '@/lib/api/useRemoteData';
import { StaffingScreens, type StaffingTimelineItem } from '@/lib/api/endpoints';

import { cn } from '@/lib/utils';

// ─── Avatar ──────────────────────────────────────────────────────────────────

const AVATAR_TONES = [
  'bg-blue-600', 'bg-emerald-600', 'bg-violet-600', 'bg-orange-600', 'bg-rose-600', 'bg-teal-600', 'bg-indigo-600',
];
export const initials = (name?: string | null) =>
  (name ?? '').split(/\s+/).filter(Boolean).map((p) => p[0]).slice(0, 2).join('').toUpperCase() || '—';

export const Avatar = ({ name, size = 'sm' }: { name?: string | null; size?: 'sm' | 'md' }) => {
  const n = name ?? '';
  const tone = AVATAR_TONES[[...n].reduce((s, ch) => s + ch.charCodeAt(0), 0) % AVATAR_TONES.length];
  return (
    <span className={cn(
      'inline-flex shrink-0 items-center justify-center rounded-full font-semibold text-white',
      size === 'sm' ? 'h-6 w-6 text-xs' : 'h-9 w-9 text-xs', tone,
    )} aria-hidden>
      {initials(n)}
    </span>
  );
};

export const OwnerCell = ({ name }: { name?: string | null }) =>
  name ? (
    <span className="inline-flex items-center gap-2"><Avatar name={name} /><span>{name}</span></span>
  ) : (
    <span className="rounded-full bg-amber-500/15 px-2 py-0.5 text-xs font-medium text-amber-700 dark:text-amber-300">
      Not assigned
    </span>
  );

// ─── Header + panel ──────────────────────────────────────────────────────────

/** "Accounts › AT&T" with "Back to Accounts" on the right (detail views). */
export const Crumbs = ({ section, current, onBack }: { section: string; current: string; onBack: () => void }) => (
  <div className="flex items-center gap-3">
    <nav className="text-sm text-muted-foreground" aria-label="Breadcrumb">
      <button onClick={onBack} className="hover:text-foreground">{section}</button>
      <span className="mx-1.5">›</span>
      <span className="font-semibold text-foreground">{current}</span>
    </nav>
    <button onClick={onBack}
      className="ml-auto inline-flex items-center gap-1.5 rounded-lg border border-border bg-card px-3 py-1.5 text-sm hover:bg-accent">
      <ArrowLeft className="h-3.5 w-3.5" /> Back to {section}
    </button>
  </div>
);

export const Panel = ({
  title, icon: Icon, action, children, className,
}: {
  title: string;
  icon?: React.ComponentType<{ className?: string }>;
  action?: ReactNode;
  children: ReactNode;
  className?: string;
}) => (
  <section className={cn('rounded-xl border border-border bg-card p-4', className)}>
    <div className="mb-2 flex h-5 items-center gap-2">
      <h2 className="inline-flex min-w-0 items-center gap-1.5 truncate whitespace-nowrap text-xs font-semibold uppercase tracking-wide text-muted-foreground">
        {Icon && <Icon className="h-3.5 w-3.5" />}{title}
      </h2>
      {action && <div className="ml-auto shrink-0 whitespace-nowrap">{action}</div>}
    </div>
    {children}
  </section>
);

/** Small grey pill ("Closed", "T&M / Consulting", "COBOL"). */
export const Pill = ({ children, tone = 'neutral', className }: {
  children: ReactNode; tone?: 'neutral' | 'green' | 'blue' | 'amber' | 'red' | 'violet'; className?: string;
}) => {
  const t = {
    neutral: 'bg-muted text-muted-foreground',
    green: 'bg-emerald-500/15 text-emerald-700 dark:text-emerald-300',
    blue: 'bg-blue-500/15 text-blue-700 dark:text-blue-300',
    amber: 'bg-amber-500/15 text-amber-700 dark:text-amber-300',
    red: 'bg-red-500/15 text-red-700 dark:text-red-300',
    violet: 'bg-violet-500/15 text-violet-700 dark:text-violet-300',
  }[tone];
  return <span className={cn('inline-flex items-center rounded-full px-2 py-0.5 text-xs font-medium', t, className)}>{children}</span>;
};

// Keyed by the server's emitted lead status (staffingShared.LEAD_STATUSES).
export const LEAD_PILL: Record<string, 'green' | 'blue' | 'neutral' | 'red'> = {
  closed_won: 'green', working: 'blue', new: 'neutral', closed_lost: 'red',
};
export const LeadPill = ({ status, label }: { status: string; label?: string | null }) => (
  <Pill tone={LEAD_PILL[status] ?? 'neutral'}>{label ?? status}</Pill>
);
/** An opportunity's or role's STATUS - open or closed. Not a stage: a stage
 *  passed here read "Closed" for every stage but Open (the recruiter's "Your
 *  work" showed Sourcing / Interviewing roles as Closed). Use `StagePill`. */
export const ReqPill = ({ status }: { status: string }) => (
  <Pill tone={status === 'open' ? 'blue' : 'neutral'}>{status === 'open' ? 'Open' : 'Closed'}</Pill>
);

/** The ONE wording of a role's / opportunity's stage on screen. */
export const STAGE_LABEL: Record<string, string> = {
  open: 'Open', sourcing: 'Sourcing', submitted: 'Submitted', interviewing: 'Interviewing',
  offer: 'Offer', closed: 'Closed',
};
const STAGE_TONE: Record<string, 'neutral' | 'blue' | 'amber' | 'violet' | 'green'> = {
  open: 'neutral', sourcing: 'blue', submitted: 'blue', interviewing: 'amber', offer: 'violet', closed: 'neutral',
};
/** A stage, as a coloured pill. `label` when the server sent one. */
export const StagePill = ({ stage, label }: { stage: string; label?: string | null }) => (
  <Pill tone={STAGE_TONE[stage] ?? 'neutral'}>{label ?? STAGE_LABEL[stage] ?? stage}</Pill>
);

const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
/** "Nov 20" — the screens' short date. */
export const shortDate = (iso?: string | null) => {
  if (!iso) return '—';
  const d = new Date(iso.length === 10 ? `${iso}T00:00:00` : iso);
  return Number.isNaN(d.getTime()) ? '—' : `${MONTHS[d.getMonth()]} ${d.getDate()}`;
};
export const monthYear = (iso?: string | null) => {
  if (!iso) return '';
  const d = new Date(`${iso.slice(0, 10)}T00:00:00`);
  return `${MONTHS[d.getMonth()]} ${d.getFullYear()}`;
};
export const daysAgo = (iso?: string | null): number | null => {
  if (!iso) return null;
  const t = Date.parse(iso);
  return Number.isFinite(t) ? Math.max(0, Math.floor((Date.now() - t) / 86_400_000)) : null;
};
/** "Today" / "1 day ago" / "5 days ago". */
export const agoLong = (iso?: string | null) => {
  const d = daysAgo(iso);
  if (d === null) return 'Never';
  return d === 0 ? 'Today' : d === 1 ? '1 day ago' : `${d} days ago`;
};
/** "1d ago" — compact, for lines that already carry a lot. */
export const agoShort = (iso?: string | null) => {
  const d = daysAgo(iso);
  if (d === null) return '';
  return d === 0 ? 'today' : `${d}d ago`;
};

/** Agreement badge from the server's derived state + the stored dates. */
export const AgreementPill = ({
  status, state, endDate, long = false,
}: { status?: string | null; state?: string | null; endDate?: string | null; long?: boolean }) => {
  const s = state ?? (status === 'msa_active' ? 'active' : status ?? 'none');
  if (s === 'active') {
    return <Pill tone="green">{long && endDate ? `MSA · active until ${monthYear(endDate)}` : 'MSA · active'}</Pill>;
  }
  if (s === 'expiring') return <Pill tone="amber">MSA · expires {shortDate(endDate)}</Pill>;
  if (s === 'expired') return <Pill tone="red">MSA · expired</Pill>;
  if (s === 'previously_pursued') return <Pill>Previously pursued</Pill>;
  if (s === 'personal_connect') return <Pill tone="violet">Personal connect</Pill>;
  return <Pill>No agreement</Pill>;
};

// ─── Chip bar ("TYPE  All 10  T&M / Consulting 6 …   STATUS  New 3 …") ──────

export type Chip = { key: string; label: string; count?: number };
/** A drill-down filter shown above a list — "Account: AT&T ×" — so the user
 *  always sees why the list is narrowed, and can clear it in one click. */
export const DrillChip = ({
  label, hint, onClear, testid,
}: { label: ReactNode; hint?: ReactNode; onClear: () => void; testid?: string }) => (
  <div className="flex items-center gap-2 text-sm" data-testid={testid}>
    <span className="inline-flex items-center gap-1.5 rounded-full border border-primary bg-primary/10 px-2.5 py-1 text-xs font-medium text-primary">
      {label}
      <button type="button" onClick={onClear} aria-label="Clear this filter" className="rounded-full hover:opacity-70">
        <X className="h-3.5 w-3.5" />
      </button>
    </span>
    {hint && <span className="text-xs text-muted-foreground">{hint}</span>}
  </div>
);

export const ChipBar = ({
  groups,
}: {
  groups: { label: string; chips: Chip[]; value: string; onChange: (v: string) => void; allLabel?: string; allCount?: number }[];
}) => (
  <div className="flex flex-wrap items-center gap-x-4 gap-y-2 rounded-xl border border-border bg-card px-4 py-3">
    {groups.map((g) => (
      <div key={g.label} className="flex flex-wrap items-center gap-1.5">
        <span className="mr-1 text-xs font-semibold uppercase tracking-wide text-muted-foreground">{g.label}</span>
        {g.allLabel !== undefined && (
          <ChipButton active={!g.value} onClick={() => g.onChange('')} label={g.allLabel} count={g.allCount} />
        )}
        {g.chips.map((c) => (
          <ChipButton key={c.key} active={g.value === c.key} label={c.label} count={c.count}
            onClick={() => g.onChange(g.value === c.key ? '' : c.key)} />
        ))}
      </div>
    ))}
  </div>
);

const ChipButton = ({ active, label, count, onClick }: { active: boolean; label: string; count?: number; onClick: () => void }) => (
  <button type="button" onClick={onClick} aria-pressed={active}
    className={cn(
      'inline-flex items-center gap-1 rounded-full border px-2.5 py-1 text-xs font-medium transition-colors',
      active ? 'border-primary bg-primary/10 text-primary' : 'border-border bg-background text-foreground hover:bg-accent',
    )}>
    {label}{count !== undefined && <span className={cn('tabular-nums', active ? '' : 'text-muted-foreground')}>{count}</span>}
  </button>
);

// ─── Timeline ────────────────────────────────────────────────────────────────

const TL_ICON: Record<string, React.ComponentType<{ className?: string }>> = {
  call: Phone, email: Mail, meeting: CalendarDays, note: StickyNote, chat: MessageSquare, task: ClipboardCheck,
  other: CircleDot, lead: Zap, convert: GitBranch, closed: CheckCircle2, hiring_manager: UserCheck,
  contact: UserPlus, follow_up: CalendarCheck, status: CircleDot, user: UserCheck,
  requirement: ClipboardList, won: CheckCircle2, lost: XCircle,
};

/** The Activity panel — every call, meeting and note plus what happened to
 *  the records (lead created, converted, requirement closed…), newest first. */
export const ActivityFeed = ({
  kind, id, refreshKey, fullNames = false,
}: {
  kind: 'account' | 'contact' | 'lead' | 'requirement'; id: string; refreshKey?: number;
  /** Name the person in full on every entry - "who did what" (a lead). */
  fullNames?: boolean;
}) => {
  const st = useRemoteData(['staffing', 'timeline', kind, id, refreshKey ?? 0], () => StaffingScreens.timeline(kind, id), {
    isEmpty: () => false,
  });
  if (st.status === 'loading') return <p className="py-3 text-sm text-muted-foreground">Loading…</p>;
  if (st.status !== 'ok') return <p className="py-3 text-sm text-muted-foreground">Activity could not be loaded.</p>;
  const items = st.data;
  if (!items.length) return <p className="py-3 text-sm text-muted-foreground">No activity yet — use Log activity to record the first one.</p>;
  return (
    <ul className="divide-y divide-border/60" data-testid="staffing-activity">
      {items.map((it: StaffingTimelineItem, i: number) => {
        const Icon = TL_ICON[it.icon] ?? CircleDot;
        const when = it.kind === 'follow_up' || it.is_future ? shortDate(it.at)
          : (daysAgo(it.at) ?? 99) <= 7 ? agoShort(it.at) : shortDate(it.at);
        return (
          <li key={i} className="flex gap-3 py-2.5">
            <span className={cn('mt-0.5 flex h-7 w-7 shrink-0 items-center justify-center rounded-full',
              it.kind === 'follow_up' ? 'bg-violet-500/15 text-violet-600' : 'bg-primary/10 text-primary')}>
              <Icon className="h-3.5 w-3.5" />
            </span>
            {/* Wraps, never runs off the edge (2026-12-11): a meeting's pain
                points and projects made one line wider than the page. */}
            <div className="min-w-0 flex-1">
              <div className="break-words text-sm font-medium text-foreground">{it.title}</div>
              <div className="whitespace-normal break-words text-xs text-muted-foreground">
                {[it.detail, fullNames ? it.actor_name ?? it.actor : it.actor, when].filter(Boolean).join(' · ')}
              </div>
            </div>
          </li>
        );
      })}
    </ul>
  );
};

/** Link-styled entity name. */
export const EntityLink = ({ to, children }: { to: string; children: ReactNode }) => (
  <Link to={to} className="font-medium text-primary hover:underline">{children}</Link>
);

export const MetaItem = ({ label, children }: { label: string; children: ReactNode }) => (
  <span className="text-xs uppercase tracking-wide text-muted-foreground">
    {label} <span className="font-medium normal-case text-foreground">{children}</span>
  </span>
);



