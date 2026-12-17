import { useEffect, useState } from 'react';
import { Link, useNavigate, useSearchParams } from 'react-router-dom';
import { motion } from 'framer-motion';
import { PageHeader } from '@/components/enterprise';
import { Dialog, DialogContent, DialogHeader, DialogTitle, DialogDescription } from '@/components/ui/dialog';
import type { Activity } from '../lib/types';
import { formatDate, formatTime } from '@/lib/format';
import { useRemoteData } from '@/lib/api/useRemoteData';
import { RemoteBoundary } from '@/lib/api/RemoteBoundary';
import {
  Activities as ActivitiesApi,
  Opportunities as OpportunitiesApi,
  Leads as LeadsApi,
  Accounts as AccountsApi,
} from '@/lib/api/endpoints';
import { toActivity, unwrapList } from '@/lib/api/adapters';
import { toast } from 'sonner';

type LinkKind = 'none' | 'opportunity' | 'lead' | 'account';
type PickerOption = { id: string; label: string };
import {
  Calendar, CheckCircle2, Clock, AlertTriangle, Plus, Sparkles,
  Filter, Phone, Mail, Users, FileText, RefreshCw, StickyNote,
  List, CalendarDays, ChevronLeft, ChevronRight
} from 'lucide-react';
import { MeetingCaptureModal } from '@/components/meetings/MeetingCaptureModal';
import { MyTasksPanel } from '@/components/tasks/MyTasksPanel';
import { CheckSquare, X } from 'lucide-react';
import { useDivision } from '@/lib/division';
import { meetingsLabel, meetingsQuery, readMeetingsFilter, type MeetingsFilter } from '@/components/staffing/meetingsLink';

const typeConfig: Record<string, { icon: any; color: string; label: string }> = {
  call: { icon: Phone, color: 'bg-info/10 text-info', label: 'Call' },
  email: { icon: Mail, color: 'bg-primary/10 text-primary', label: 'Email' },
  meeting: { icon: Users, color: 'bg-success/10 text-success', label: 'Meeting' },
  note: { icon: StickyNote, color: 'bg-warning/10 text-warning', label: 'Note' },
  task: { icon: CheckCircle2, color: 'bg-chart-5/10 text-chart-5', label: 'Task' },
  'deal-update': { icon: RefreshCw, color: 'bg-muted text-muted-foreground', label: 'Deal Update' },
};

const statusConfig: Record<string, { icon: any; color: string }> = {
  completed: { icon: CheckCircle2, color: 'text-success' },
  pending: { icon: Clock, color: 'text-warning' },
  overdue: { icon: AlertTriangle, color: 'text-destructive' },
};

const daysInMonth = (year: number, month: number) => new Date(year, month + 1, 0).getDate();
const startDay = (year: number, month: number) => new Date(year, month, 1).getDay();
const monthNames = ['January', 'February', 'March', 'April', 'May', 'June', 'July', 'August', 'September', 'October', 'November', 'December'];

const ACTIVITY_PAGE = 200;
const ACTIVITY_MAX = 5000;

export const fetchAllActivities = async (
  filter: Record<string, string | boolean> = {},
): Promise<{ rows: Activity[]; truncated: boolean }> => {
  const rows: Activity[] = [];
  let offset = 0;
  for (;;) {
    const page = await ActivitiesApi.list({ ...filter, limit: ACTIVITY_PAGE, offset });
    const batch = unwrapList(page, toActivity);
    rows.push(...batch);
    const total = Number((page as { total?: number })?.total ?? NaN);
    if (batch.length < ACTIVITY_PAGE) return { rows, truncated: false };
    if (Number.isFinite(total) && rows.length >= total) return { rows, truncated: false };
    if (rows.length >= ACTIVITY_MAX) return { rows, truncated: true };
    offset += ACTIVITY_PAGE;
  }
};

const Activities = () => {
  const [params] = useSearchParams();
  const meetings = readMeetingsFilter(params);
  const state = useRemoteData(
    ['activities', 'list', meetings],
    () => fetchAllActivities(meetings ? meetingsQuery(meetings) : {}),
    { isEmpty: (d) => !meetings && (!d || d.rows.length === 0) },
  );
  return (
    <RemoteBoundary
      state={state}
      emptyTitle="No activities logged"
      emptyMessage="No calls, emails, meetings, or tasks recorded yet. Activities appear here as your team works in the CRM."
    >
      {(d) => <ActivitiesInner remoteActivities={d.rows} truncated={d.truncated} meetings={meetings} />}
    </RemoteBoundary>
  );
};

const ActivitiesInner = ({ remoteActivities, truncated = false, meetings = null }: {
  remoteActivities: Activity[];
  meetings?: MeetingsFilter | null;
  truncated?: boolean;
}) => {
  const [allActivities, setAllActivities] = useState<Activity[]>(remoteActivities);
  const [filter, setFilter] = useState<string>('all');

  useEffect(() => {
    setAllActivities(remoteActivities);
  }, [remoteActivities]);
  const [view, setView] = useState<'timeline' | 'calendar' | 'tasks'>('timeline');
  const _now = new Date();
  const [calMonth, setCalMonth] = useState(_now.getMonth());
  const [calYear, setCalYear] = useState(_now.getFullYear());
  const [calNavigated, setCalNavigated] = useState(false);
  const [dayDetailKey, setDayDetailKey] = useState<string | null>(null);
  const navigate = useNavigate();
  const { isStaffing } = useDivision();

  const linkForActivity = (a: Activity): string | null => {
    if (!a.relatedLink) return null;
    const { kind, id } = a.relatedLink;
    if (kind === 'requirement') return `/requirements?requirement_id=${id}`;
    if (kind === 'opportunity') return `/deals/${id}#activity-history`;
    if (kind === 'lead') return `/leads?lead_id=${id}#activity-history`;
    if (kind === 'account') return `/accounts?account_id=${id}#activity-history`;
    if (kind === 'contact') return `/contacts?contact_id=${id}#activity-history`;
    return null;
  };

  const openActivity = (a: Activity) => {
    const href = linkForActivity(a);
    if (href) navigate(href);
  };
  const [showLogModal, setShowLogModal] = useState(false);
  const [showCapture, setShowCapture] = useState(false);

  const [linkKind, setLinkKind] = useState<LinkKind>('none');
  const [linkId, setLinkId] = useState<string>('');
  const [oppOptions, setOppOptions] = useState<PickerOption[]>([]);
  const [leadOptions, setLeadOptions] = useState<PickerOption[]>([]);
  const [acctOptions, setAcctOptions] = useState<PickerOption[]>([]);
  const [optionsLoaded, setOptionsLoaded] = useState(false);
  useEffect(() => {
    if (!showLogModal || optionsLoaded) return;
    let cancelled = false;
    (async () => {
      try {
        const [oRes, lRes, aRes] = await Promise.all([
          OpportunitiesApi.list({ page_size: 50 }),
          LeadsApi.list({ page_size: 50 }),
          AccountsApi.list({ page_size: 50 }),
        ]);
        if (cancelled) return;
        const items = (res: unknown): Record<string, unknown>[] => {
          if (Array.isArray(res)) return res as Record<string, unknown>[];
          if (res && typeof res === 'object' && 'items' in res) {
            const arr = (res as { items?: unknown }).items;
            return Array.isArray(arr) ? (arr as Record<string, unknown>[]) : [];
          }
          return [];
        };
        const str = (v: unknown, fb = ''): string => (typeof v === 'string' ? v : fb);
        setOppOptions(items(oRes).map(r => ({
          id: str(r.id),
          label: str(r.name ?? r.opportunity_name, '(unnamed)'),
        })).filter(o => o.id));
        setLeadOptions(items(lRes).map(r => ({
          id: str(r.id),
          label: str(r.subject ?? r.name, '(unnamed lead)'),
        })).filter(o => o.id));
        setAcctOptions(items(aRes).map(r => ({
          id: str(r.id),
          label: str(r.name ?? r.account_name, '(unnamed account)'),
        })).filter(o => o.id));
      } catch {
      } finally {
        if (!cancelled) setOptionsLoaded(true);
      }
    })();
    return () => { cancelled = true; };
  }, [showLogModal, optionsLoaded]);

  const filtered = filter === 'all' ? allActivities : allActivities.filter(a => a.status === filter);

  const days = daysInMonth(calYear, calMonth);
  const start = startDay(calYear, calMonth);
  const calCells: (number | null)[] = [];
  for (let i = 0; i < start; i++) calCells.push(null);
  for (let d = 1; d <= days; d++) calCells.push(d);

  const localDateKey = (iso: string): string => {
    if (!iso) return '';
    const t = Date.parse(iso);
    if (!Number.isFinite(t)) return iso.slice(0, 10);
    const d = new Date(t);
    return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
  };

  const activitiesByDay: Map<string, Activity[]> = (() => {
    const map = new Map<string, Activity[]>();
    for (const a of allActivities) {
      const key = localDateKey(a.date);
      if (!key) continue;
      const bucket = map.get(key);
      if (bucket) bucket.push(a);
      else map.set(key, [a]);
    }
    return map;
  })();

  const getActivitiesForDay = (day: number): Activity[] => {
    const dateStr = `${calYear}-${String(calMonth + 1).padStart(2, '0')}-${String(day).padStart(2, '0')}`;
    return activitiesByDay.get(dateStr) ?? [];
  };

  useEffect(() => {
    if (view !== 'calendar' || calNavigated || allActivities.length === 0) return;
    const hasAny = Array.from(activitiesByDay.keys()).some((k) => {
      const [y, m] = k.split('-');
      return Number(y) === calYear && Number(m) - 1 === calMonth;
    });
    if (hasAny) return;
    let latestKey = '';
    let latestTs = -Infinity;
    for (const a of allActivities) {
      const t = Date.parse(a.date);
      if (Number.isFinite(t) && t > latestTs) {
        latestTs = t;
        latestKey = localDateKey(a.date);
      }
    }
    if (!latestKey) return;
    const [y, m] = latestKey.split('-');
    setCalYear(Number(y));
    setCalMonth(Number(m) - 1);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [view, allActivities]);

  const todayDay = _now.getDate();
  const todayMonth = _now.getMonth();
  const todayYear = _now.getFullYear();

  const handleLogActivity = async (e: React.FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    const fd = new FormData(e.currentTarget);
    const type = (fd.get('type') as string) || 'call';
    const title = (fd.get('title') as string) || 'New Activity';
    const description = (fd.get('description') as string) || '';
    const date = (fd.get('date') as string) || new Date().toISOString().split('T')[0];
    const status = (fd.get('status') as string) || 'pending';
    const linkLabel = (() => {
      if (linkKind === 'none' || !linkId) return '';
      const opts =
        linkKind === 'opportunity' ? oppOptions :
        linkKind === 'lead' ? leadOptions :
        acctOptions;
      return opts.find(o => o.id === linkId)?.label ?? '';
    })();

    const optimisticId = `ACT-OPT-${Date.now()}`;
    const optimistic: Activity = {
      id: optimisticId,
      type: type as Activity['type'],
      title,
      description,
      date,
      status: status as Activity['status'],
      user: 'You',
      relatedTo: linkLabel,
    };
    setAllActivities(prev => [optimistic, ...prev]);
    setShowLogModal(false);

    try {
      const body: Record<string, unknown> = {
        activity_type: type,
        subject: title,
        body: description,
        occurred_at: date ? new Date(date).toISOString() : new Date().toISOString(),
      };
      if (linkKind !== 'none' && linkId) {
        if (linkKind === 'opportunity') body.opportunity_id = linkId;
        else if (linkKind === 'lead') body.lead_id = linkId;
        else if (linkKind === 'account') body.account_id = linkId;
      }
      const saved = (await ActivitiesApi.create(body)) as Record<string, unknown>;
      const real = toActivity(saved);
      setAllActivities(prev => prev.map(a => (a.id === optimisticId ? real : a)));
      setLinkKind('none');
      setLinkId('');
      toast.success('Activity logged');
    } catch (err) {
      setAllActivities(prev => prev.filter(a => a.id !== optimisticId));
      const msg = err && typeof err === 'object' && 'message' in err
        ? String((err as { message?: string }).message ?? 'Failed to log activity')
        : 'Failed to log activity';
      toast.error(msg);
    }
  };

  return (
    <div className="space-y-6">
      <PageHeader
        title="Activities"
        icon={CalendarDays}
        className="mb-0"
        description="Track interactions, tasks, and follow-ups"
        actions={
          <>
            <div className="flex rounded-lg border border-border bg-card">
              <button
                onClick={() => setView('timeline')}
                className={`flex items-center gap-1.5 rounded-l-lg px-3 py-1.5 text-xs font-medium transition-all ${
                  view === 'timeline' ? 'bg-primary text-primary-foreground' : 'text-muted-foreground hover:bg-accent'
                }`}
              >
                <List className="h-3.5 w-3.5" /> Timeline
              </button>
              <button
                onClick={() => setView('calendar')}
                className={`flex items-center gap-1.5 px-3 py-1.5 text-xs font-medium transition-all ${
                  view === 'calendar' ? 'bg-primary text-primary-foreground' : 'text-muted-foreground hover:bg-accent'
                }`}
              >
                <CalendarDays className="h-3.5 w-3.5" /> Calendar
              </button>
              <button
                onClick={() => setView('tasks')}
                className={`flex items-center gap-1.5 rounded-r-lg px-3 py-1.5 text-xs font-medium transition-all ${
                  view === 'tasks' ? 'bg-primary text-primary-foreground' : 'text-muted-foreground hover:bg-accent'
                }`}
              >
                <CheckSquare className="h-3.5 w-3.5" /> Tasks
              </button>
            </div>
            {!isStaffing && (
              <>
                <button
                  onClick={() => setShowCapture(true)}
                  className="inline-flex items-center gap-1.5 rounded-lg border border-border bg-card px-4 py-2 text-sm font-medium hover:bg-accent"
                >
                  <Sparkles className="h-4 w-4 text-primary" /> Log a meeting
                </button>
                <button
                  onClick={() => setShowLogModal(true)}
                  className="inline-flex items-center gap-1.5 rounded-lg gradient-primary px-4 py-2 text-sm font-medium text-primary-foreground"
                >
                  <Plus className="h-4 w-4" /> Log Activity
                </button>
              </>
            )}
          </>
        }
      />

      {meetings && view !== 'tasks' && (
        <div className="flex flex-wrap items-center gap-2 text-sm" data-testid="meetings-filter">
          <span className="inline-flex items-center gap-1.5 rounded-full border border-primary/30 bg-primary/10 px-3 py-1 font-medium text-primary">
            {meetingsLabel(meetings)} · {allActivities.length}
            <button type="button" onClick={() => navigate('/activities')} aria-label="Show all activities"
              className="rounded-full p-0.5 hover:bg-primary/20" data-testid="meetings-filter-clear">
              <X className="h-3.5 w-3.5" />
            </button>
          </span>
          <span className="text-xs text-muted-foreground">from Today</span>
        </div>
      )}

      {view !== 'tasks' && (
        <div className="flex gap-2 flex-wrap">
          {['all', 'pending', 'overdue', 'completed'].map(status => (
            <button
              key={status}
              onClick={() => setFilter(status)}
              className={`rounded-lg px-3 py-1.5 text-xs font-medium transition-all capitalize ${
                filter === status
                  ? 'bg-primary text-primary-foreground'
                  : 'border border-border bg-card text-muted-foreground hover:bg-accent'
              }`}
            >
              {status} ({status === 'all' ? allActivities.length : allActivities.filter(a => a.status === status).length})
            </button>
          ))}
        </div>
      )}

      {truncated && (
        <div className="rounded-lg border border-amber-500/40 bg-amber-500/10 px-3 py-2 text-xs text-amber-900 dark:text-amber-200" role="status">
          Showing the most recent {allActivities.length.toLocaleString()} activities.
          There are more than this view loads, so the counts and calendar below
          are not the full picture — narrow by record to see everything.
        </div>
      )}

      {view === 'tasks' ? (
        <div className="rounded-xl border border-border bg-card p-5 shadow-card">
          <MyTasksPanel staffing={isStaffing} />
        </div>
      ) : view === 'calendar' ? (
        <motion.div initial={{ opacity: 0 }} animate={{ opacity: 1 }} className="rounded-xl border border-border bg-card p-5 shadow-card">
          <div className="mb-4 flex items-center justify-between">
            <button
              onClick={() => {
                setCalNavigated(true);
                if (calMonth === 0) { setCalMonth(11); setCalYear(y => y - 1); }
                else setCalMonth(m => m - 1);
              }}
              className="rounded-lg p-2 text-muted-foreground hover:bg-accent"
            >
              <ChevronLeft className="h-4 w-4" />
            </button>
            <div className="flex items-center gap-2">
              <h3 className="text-lg font-semibold">{monthNames[calMonth]} {calYear}</h3>
              {(calMonth !== todayMonth || calYear !== todayYear) && (
                <button
                  onClick={() => { setCalMonth(todayMonth); setCalYear(todayYear); setCalNavigated(true); }}
                  className="rounded-md border border-border bg-card px-2 py-0.5 text-xs font-medium text-muted-foreground hover:bg-accent"
                  title={`Jump to ${monthNames[todayMonth]} ${todayYear}`}
                >
                  Today
                </button>
              )}
            </div>
            <button
              onClick={() => {
                setCalNavigated(true);
                if (calMonth === 11) { setCalMonth(0); setCalYear(y => y + 1); }
                else setCalMonth(m => m + 1);
              }}
              className="rounded-lg p-2 text-muted-foreground hover:bg-accent"
            >
              <ChevronRight className="h-4 w-4" />
            </button>
          </div>

          <div className="grid grid-cols-7 gap-px mb-1">
            {['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'].map(d => (
              <div key={d} className="py-2 text-center text-xs font-semibold uppercase tracking-wider text-muted-foreground">{d}</div>
            ))}
          </div>

          <div className="grid grid-cols-7 gap-px">
            {calCells.map((day, i) => {
              const dayActivities = day ? getActivitiesForDay(day) : [];
              const isToday = day === todayDay && calMonth === todayMonth && calYear === todayYear;
              const dayKey = day
                ? `${calYear}-${String(calMonth + 1).padStart(2, '0')}-${String(day).padStart(2, '0')}`
                : '';
              return (
                <div
                  key={i}
                  className={`min-h-[90px] rounded-lg border p-1.5 transition-colors ${
                    day ? 'border-border bg-background hover:border-primary/20' : 'border-transparent'
                  } ${isToday ? 'border-primary/40 bg-primary/5' : ''}`}
                >
                  {day && (
                    <>
                      <span className={`inline-flex h-6 w-6 items-center justify-center rounded-full text-xs font-medium ${
                        isToday ? 'gradient-primary text-primary-foreground' : 'text-muted-foreground'
                      }`}>{day}</span>
                      <div className="mt-0.5 space-y-0.5">
                        {dayActivities.slice(0, 3).map(a => {
                          const cfg = typeConfig[a.type];
                          const href = linkForActivity(a);
                          const titleHint = a.relatedLink
                            ? `${a.title}\nOpen ${a.relatedLink.kind}: ${a.relatedLink.label}`
                            : a.title;
                          if (href) {
                            return (
                              <button
                                key={a.id}
                                type="button"
                                onClick={() => openActivity(a)}
                                title={titleHint}
                                className={`block w-full truncate rounded px-1 py-0.5 text-left text-xs font-medium hover:ring-1 hover:ring-primary/40 ${cfg.color}`}
                              >
                                {a.title}
                              </button>
                            );
                          }
                          return (
                            <button
                              key={a.id}
                              type="button"
                              onClick={() => setDayDetailKey(dayKey)}
                              title={`${a.title}\n(no linked entity — open day detail)`}
                              className={`block w-full truncate rounded px-1 py-0.5 text-left text-xs font-medium hover:ring-1 hover:ring-primary/40 ${cfg.color}`}
                            >
                              {a.title}
                            </button>
                          );
                        })}
                        {dayActivities.length > 3 && (
                          <button
                            type="button"
                            onClick={() => setDayDetailKey(dayKey)}
                            className="block w-full text-left text-xs font-medium text-primary hover:underline"
                            title="See all activities on this day"
                          >
                            +{dayActivities.length - 3} more
                          </button>
                        )}
                      </div>
                    </>
                  )}
                </div>
              );
            })}
          </div>
        </motion.div>
      ) : (
        <div className="relative">
          <div className="absolute left-6 top-0 bottom-0 w-px bg-border" />
          <div className="space-y-4">
            {filtered.map((activity, i) => {
              const config = typeConfig[activity.type];
              const status = statusConfig[activity.status];
              const Icon = config.icon;
              const StatusIcon = status.icon;

              return (
                <motion.div
                  key={activity.id}
                  initial={{ opacity: 0, x: -20 }}
                  animate={{ opacity: 1, x: 0 }}
                  transition={{ delay: i * 0.05 }}
                  className="relative flex gap-4 pl-12"
                >
                  <div className={`absolute left-3 flex h-7 w-7 items-center justify-center rounded-full ${config.color}`}>
                    <Icon className="h-3.5 w-3.5" />
                  </div>
                  <div className="flex-1 rounded-xl border border-border bg-card p-4 shadow-card transition-all hover:border-primary/20">
                    <div className="flex items-start justify-between">
                      <div>
                        <div className="flex items-center gap-2">
                          <p className="text-sm font-semibold">{activity.title}</p>
                          <span className={`rounded-full px-2 py-0.5 text-xs font-medium capitalize ${config.color}`}>{config.label}</span>
                        </div>
                        <p className="mt-1 text-xs text-muted-foreground">{activity.description}</p>
                      </div>
                      <div className="flex items-center gap-2 shrink-0">
                        <StatusIcon className={`h-4 w-4 ${status.color}`} />
                        <span className={`text-xs font-medium capitalize ${status.color}`}>{activity.status}</span>
                      </div>
                    </div>
                    <div className="mt-3 flex items-center gap-4 text-xs text-muted-foreground">
                      <div className="flex items-center gap-1">
                        <Calendar className="h-3 w-3" /> {formatDate(activity.date)}
                      </div>
                      <span>•</span>
                      <span>{activity.user}</span>
                      <span>•</span>
                      {activity.relatedLink && linkForActivity(activity) ? (
                        <Link
                          to={linkForActivity(activity) as string}
                          className="text-primary hover:underline"
                          title={`Open this ${activity.relatedLink.kind}`}
                        >
                          {activity.relatedLink.label}
                        </Link>
                      ) : (
                        <span className="text-primary">{activity.relatedTo}</span>
                      )}
                    </div>
                  </div>
                </motion.div>
              );
            })}
          </div>
        </div>
      )}

      {dayDetailKey && (() => {
          const rows = activitiesByDay.get(dayDetailKey) ?? [];
          const [y, m, d] = dayDetailKey.split('-').map(Number);
          const headerDate = new Date(y, (m ?? 1) - 1, d ?? 1);
          const headerLabel = `${monthNames[headerDate.getMonth()]} ${headerDate.getDate()}, ${headerDate.getFullYear()}`;
          return (
            <Dialog open onOpenChange={(o) => { if (!o) setDayDetailKey(null); }}>
              <DialogContent className="sm:max-w-lg">
                <DialogHeader>
                  <DialogTitle className="text-lg font-bold">{headerLabel}</DialogTitle>
                  <DialogDescription className="text-xs text-muted-foreground">
                    {rows.length} {rows.length === 1 ? 'activity' : 'activities'}
                  </DialogDescription>
                </DialogHeader>
                <div className="space-y-2 max-h-[60vh] overflow-y-auto pr-1">
                  {rows.map((a) => {
                    const cfg = typeConfig[a.type];
                    const Icon = cfg.icon;
                    const href = linkForActivity(a);
                    const tsLabel = (() => {
                      const t = Date.parse(a.date);
                      if (!Number.isFinite(t)) return '';
                      return formatTime(t);
                    })();
                    const body = (
                      <div className="flex items-start gap-3">
                        <div className={`flex h-8 w-8 shrink-0 items-center justify-center rounded-full ${cfg.color}`}>
                          <Icon className="h-3.5 w-3.5" />
                        </div>
                        <div className="min-w-0 flex-1">
                          <div className="flex items-center justify-between gap-2">
                            <p className="truncate text-sm font-semibold">{a.title}</p>
                            <span className="shrink-0 text-xs text-muted-foreground">{tsLabel}</span>
                          </div>
                          {a.description && (
                            <p className="mt-0.5 line-clamp-2 text-xs text-muted-foreground">{a.description}</p>
                          )}
                          <div className="mt-1 flex items-center gap-2 text-xs text-muted-foreground">
                            <span className="capitalize">{cfg.label}</span>
                            {a.relatedLink ? (
                              <>
                                <span>·</span>
                                <span className="text-primary">{a.relatedLink.label}</span>
                                <span>·</span>
                                <span className="capitalize text-muted-foreground/70">{a.relatedLink.kind}</span>
                              </>
                            ) : a.relatedTo ? (
                              <>
                                <span>·</span>
                                <span>{a.relatedTo}</span>
                              </>
                            ) : null}
                          </div>
                        </div>
                      </div>
                    );
                    if (href) {
                      return (
                        <Link
                          key={a.id}
                          to={href}
                          onClick={() => setDayDetailKey(null)}
                          className="block rounded-lg border border-border bg-background p-3 transition-colors hover:border-primary/40 hover:bg-accent/30"
                        >
                          {body}
                        </Link>
                      );
                    }
                    return (
                      <div
                        key={a.id}
                        className="rounded-lg border border-dashed border-border bg-background/50 p-3"
                        title="No linked entity to open"
                      >
                        {body}
                      </div>
                    );
                  })}
                  {rows.length === 0 && (
                    <p className="rounded-lg border border-dashed border-border bg-muted/20 px-3 py-4 text-center text-xs text-muted-foreground">
                      No activities on this day.
                    </p>
                  )}
                </div>
              </DialogContent>
            </Dialog>
          );
        })()}

      <Dialog open={showLogModal} onOpenChange={(o) => { if (!o) setShowLogModal(false); }}>
        <DialogContent className="sm:max-w-md">
          <DialogHeader>
            <DialogTitle className="text-lg font-bold">Log Activity</DialogTitle>
          </DialogHeader>
              <form onSubmit={handleLogActivity} className="space-y-4">
                <div>
                  <label className="mb-1 block text-xs font-medium text-muted-foreground">Activity Title *</label>
                  <input name="title" required className="h-9 w-full rounded-lg border border-input bg-background px-3 text-sm outline-none focus:ring-2 focus:ring-ring" placeholder="e.g. Follow-up call with Sarah" />
                </div>
                <div className="grid grid-cols-2 gap-3">
                  <div>
                    <label className="mb-1 block text-xs font-medium text-muted-foreground">Type</label>
                    <select name="type" className="h-9 w-full rounded-lg border border-input bg-background px-3 text-sm outline-none focus:ring-2 focus:ring-ring">
                      <option value="call">Call</option>
                      <option value="email">Email</option>
                      <option value="meeting">Meeting</option>
                      <option value="task">Task</option>
                      <option value="note">Note</option>
                    </select>
                  </div>
                  <div>
                    <label className="mb-1 block text-xs font-medium text-muted-foreground">Status</label>
                    <select name="status" className="h-9 w-full rounded-lg border border-input bg-background px-3 text-sm outline-none focus:ring-2 focus:ring-ring">
                      <option value="pending">Pending</option>
                      <option value="completed">Completed</option>
                      <option value="overdue">Overdue</option>
                    </select>
                  </div>
                </div>
                <div>
                  <label className="mb-1 block text-xs font-medium text-muted-foreground">Date</label>
                  <input name="date" type="date" defaultValue={new Date().toISOString().split('T')[0]} className="h-9 w-full rounded-lg border border-input bg-background px-3 text-sm outline-none focus:ring-2 focus:ring-ring" />
                </div>
                <div>
                  <label className="mb-1 block text-xs font-medium text-muted-foreground">
                    Link to (optional) <span className="text-muted-foreground/70">— deal OR lead OR account</span>
                  </label>
                  <div className="grid grid-cols-2 gap-2">
                    <select
                      value={linkKind}
                      onChange={(e) => { setLinkKind(e.target.value as LinkKind); setLinkId(''); }}
                      className="h-9 w-full rounded-lg border border-input bg-background px-3 text-sm outline-none focus:ring-2 focus:ring-ring"
                    >
                      <option value="none">No link</option>
                      <option value="opportunity">Opportunity</option>
                      <option value="lead">Lead</option>
                      <option value="account">Account</option>
                    </select>
                    {linkKind !== 'none' && (() => {
                      const opts =
                        linkKind === 'opportunity' ? oppOptions :
                        linkKind === 'lead' ? leadOptions :
                        acctOptions;
                      if (!optionsLoaded) {
                        return <div className="h-9 flex items-center text-xs text-muted-foreground">Loading…</div>;
                      }
                      if (opts.length === 0) {
                        return <div className="h-9 flex items-center text-xs text-warning">None available</div>;
                      }
                      return (
                        <select
                          value={linkId}
                          onChange={(e) => setLinkId(e.target.value)}
                          className="h-9 w-full rounded-lg border border-input bg-background px-3 text-sm outline-none focus:ring-2 focus:ring-ring"
                        >
                          <option value="">— pick one —</option>
                          {opts.map(o => (
                            <option key={o.id} value={o.id}>{o.label}</option>
                          ))}
                        </select>
                      );
                    })()}
                  </div>
                </div>
                <div>
                  <label className="mb-1 block text-xs font-medium text-muted-foreground">Description</label>
                  <textarea name="description" rows={3} className="w-full rounded-lg border border-input bg-background px-3 py-2 text-sm outline-none focus:ring-2 focus:ring-ring" placeholder="Add notes..." />
                </div>
                <button type="submit" className="w-full rounded-lg gradient-primary py-2.5 text-sm font-semibold text-primary-foreground">
                  Log Activity
                </button>
              </form>
        </DialogContent>
      </Dialog>

      <MeetingCaptureModal
        open={showCapture}
        onClose={() => setShowCapture(false)}
      />
    </div>
  );
};

export default Activities;
