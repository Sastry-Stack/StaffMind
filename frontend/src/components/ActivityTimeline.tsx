/**
 * ActivityTimeline — reusable in-context activity history.
 *
 * Slice C of the Sales redesign. Lives on the Lead side panel today
 * (`leadId`); the Opportunity DealDetail page will mount the same
 * component with `opportunityId` in Slice F-ish. Calls the existing
 * /api/v1/activities endpoint filtered by the anchor entity, renders
 * a compact chronological list, and re-fetches when the caller bumps
 * `refreshKey` (e.g. after a Log Activity submit).
 *
 * Why a separate fetch (not piggy-backing on the parent's lead-list
 * fetch): the lead-list response is intentionally lean — activities
 * are a heavier child collection and should only load when the user
 * actually opens the side panel.
 */
import { useEffect, useState } from 'react';
import { motion, AnimatePresence } from 'framer-motion';
import {
  Phone, Mail, Users, MessageSquare, CheckSquare,
  Sparkles, Inbox, Loader2, AlertCircle, User as UserIcon,
} from 'lucide-react';
import { Activities as ActivitiesApi } from '@/lib/api/endpoints';
import { formatApiError } from '@/lib/api/formatError';
import { formatDate, formatDateTimeWithZone, utcLabel } from '@/lib/format';

type ActivityRow = {
  id: string;
  activity_type: 'call' | 'email' | 'meeting' | 'note' | 'task' | string;
  occurred_at: string;
  subject: string | null;
  body: string | null;
  extracted_by_agent: boolean;
  // WHO performed it (migration 0062 added the columns; nothing recorded an
  // author before that). Null for every earlier row — rendered as an absence,
  // never as a guessed name.
  owner_name?: string | null;
  owner_role?: string | null;
};

type RemoteState =
  | { kind: 'loading' }
  | { kind: 'error'; message: string }
  | { kind: 'ready'; rows: ActivityRow[] };

const ICONS: Record<string, typeof Phone> = {
  call: Phone,
  email: Mail,
  meeting: Users,
  note: MessageSquare,
  task: CheckSquare,
};

const COLOR: Record<string, string> = {
  call: 'bg-info/10 text-info',
  email: 'bg-warning/10 text-warning',
  meeting: 'bg-primary/10 text-primary',
  note: 'bg-muted text-muted-foreground',
  task: 'bg-success/10 text-success',
};

const formatRelative = (iso: string): string => {
  const ms = Date.parse(iso);
  if (!Number.isFinite(ms)) return iso;
  const diff = Date.now() - ms;
  const mins = Math.floor(diff / 60_000);
  if (mins < 1) return 'just now';
  if (mins < 60) return `${mins}m ago`;
  const hours = Math.floor(mins / 60);
  if (hours < 24) return `${hours}h ago`;
  const days = Math.floor(hours / 24);
  if (days < 30) return `${days}d ago`;
  // Anything older than 30 days falls back to the canonical absolute date
  // format used across the rest of the app — "March 5, 2026".
  return formatDate(iso);
};

export const ActivityTimeline = ({
  leadId,
  opportunityId,
  accountId,
  contactId,
  refreshKey,
  maxRows = 25,
  showHeader = true,
  fill = false,
}: {
  leadId?: string;
  opportunityId?: string;
  accountId?: string;
  contactId?: string;
  refreshKey?: number | string;
  maxRows?: number;
  /** False when a host card already renders the heading (RecordHistoryCard),
   *  so the label is not printed twice. */
  showHeader?: boolean;
  /** Stretch to the container instead of the fixed 280px cap — used where a
   *  card must height-match a sibling (the Lead's Documents pairing). */
  fill?: boolean;
}) => {
  const [state, setState] = useState<RemoteState>({ kind: 'loading' });
  // The server's full count for this anchor, so a capped list can SAY it is
  // capped. Previously the component asked for 25, printed "25 entries" and
  // gave no hint a 26th existed — a silent cap, and glaring once it sits in the
  // same card as a Changes list that states its total.
  const [total, setTotal] = useState<number | null>(null);

  useEffect(() => {
    if (!leadId && !opportunityId && !accountId && !contactId) {
      setState({ kind: 'ready', rows: [] });
      return;
    }
    let cancelled = false;
    setState({ kind: 'loading' });
    const params: Record<string, unknown> = { page_size: maxRows };
    if (leadId) params.lead_id = leadId;
    if (opportunityId) params.opportunity_id = opportunityId;
    if (accountId) params.account_id = accountId;
    if (contactId) params.contact_id = contactId;
    ActivitiesApi.list(params)
      .then((resp) => {
        if (cancelled) return;
        const items = ((resp as { items?: ActivityRow[] })?.items ?? []) as ActivityRow[];
        const reported = (resp as { total?: number })?.total;
        setTotal(typeof reported === 'number' ? reported : null);
        // Newest first — backend doesn't guarantee order across the union of
        // anchors, so we sort client-side.
        const sorted = [...items].sort(
          (a, b) => Date.parse(b.occurred_at) - Date.parse(a.occurred_at),
        );
        setState({ kind: 'ready', rows: sorted });
      })
      .catch((err) => {
        if (cancelled) return;
        setState({ kind: 'error', message: formatApiError(err, 'Failed to load activities') });
      });
    return () => { cancelled = true; };
  }, [leadId, opportunityId, accountId, contactId, refreshKey, maxRows]);

  const shown = state.kind === 'ready' ? state.rows.length : 0;
  const capped = total !== null && total > shown;

  return (
    <div className={fill ? 'flex h-full min-h-0 flex-col' : undefined}>
      {showHeader && (
        <div className="flex items-center justify-between mb-2">
          <p className="text-xs font-medium text-muted-foreground">ACTIVITY TIMELINE</p>
          {state.kind === 'ready' && shown > 0 && (
            <span className="text-xs text-muted-foreground">
              {/* Never just "25 entries" when there are more — say which 25. */}
              {capped
                ? `Showing the ${shown} most recent of ${total}`
                : `${shown} entr${shown === 1 ? 'y' : 'ies'}`}
            </span>
          )}
        </div>
      )}
      {state.kind === 'loading' && (
        <div className="flex items-center gap-2 rounded-lg border border-dashed border-border bg-card/50 px-3 py-4 text-xs text-muted-foreground">
          <Loader2 className="h-3 w-3 animate-spin" /> Loading activity history…
        </div>
      )}
      {state.kind === 'error' && (
        <div className="flex items-center gap-2 rounded-lg border border-destructive/30 bg-destructive/5 px-3 py-2 text-xs text-destructive">
          <AlertCircle className="h-3 w-3" /> {state.message}
        </div>
      )}
      {state.kind === 'ready' && state.rows.length === 0 && (
        <div className="flex items-center gap-2 rounded-lg border border-dashed border-border bg-card/50 px-3 py-4 text-xs text-muted-foreground">
          <Inbox className="h-3.5 w-3.5" />
          No activities yet — click <span className="font-medium">Log Activity</span> above to record the first one.
        </div>
      )}
      {state.kind === 'ready' && state.rows.length > 0 && (
        <div className={fill
          ? 'flex-1 min-h-0 space-y-2 overflow-y-auto pr-1'
          : 'space-y-2 max-h-[280px] overflow-y-auto pr-1'}>
          <AnimatePresence initial={false}>
            {state.rows.map((row) => {
              const Icon = ICONS[row.activity_type] ?? MessageSquare;
              const colorCls = COLOR[row.activity_type] ?? COLOR.note;
              return (
                <motion.div
                  key={row.id}
                  initial={{ opacity: 0, y: 4 }}
                  animate={{ opacity: 1, y: 0 }}
                  exit={{ opacity: 0 }}
                  className="rounded-lg border border-border bg-card/50 p-2.5"
                >
                  <div className="flex items-start gap-2">
                    <div className={`flex h-7 w-7 shrink-0 items-center justify-center rounded-full ${colorCls}`}>
                      <Icon className="h-3.5 w-3.5" />
                    </div>
                    <div className="min-w-0 flex-1">
                      <div className="flex items-center justify-between gap-2">
                        <p className="truncate text-xs font-semibold">
                          {row.subject ?? `(${row.activity_type})`}
                        </p>
                        <span
                          className="shrink-0 cursor-default text-xs text-muted-foreground"
                          title={`${formatDateTimeWithZone(row.occurred_at)} · ${utcLabel(row.occurred_at)}`}
                        >
                          {formatRelative(row.occurred_at)}
                        </span>
                      </div>
                      {row.body && (
                        <p className="mt-1 line-clamp-2 text-xs text-muted-foreground">
                          {row.body}
                        </p>
                      )}
                      <div className="mt-1 flex flex-wrap items-center gap-1.5 text-xs text-muted-foreground">
                        <span className="capitalize">{row.activity_type}</span>
                        {/* An agent-extracted row is named for the agent, not for
                            whichever system actor happened to run it — putting a
                            person's name on a machine action is the "no fake AI"
                            line in CLAUDE.md rule 3. Every other row names the
                            human who recorded it.

                            `owner_role` is returned by the API but not shown: the
                            frontend has no shared user-role label (LoginModal and
                            Settings each keep their own list) and a third inline
                            map here is the duplication rule 12 forbids.

                            Rows with no recorded actor say so plainly rather than
                            omitting the field, because "we don't know who" and
                            "nobody" read very differently on an audit surface. */}
                        {row.extracted_by_agent ? (
                          <>
                            <span>·</span>
                            <span className="inline-flex items-center gap-0.5 text-primary">
                              <Sparkles className="h-2.5 w-2.5" /> agent-extracted
                            </span>
                          </>
                        ) : (
                          <>
                            <span>·</span>
                            {row.owner_name ? (
                              <span
                                className="inline-flex items-center gap-1 text-foreground"
                                title={`Recorded by ${row.owner_name}`}
                              >
                                <UserIcon className="h-2.5 w-2.5" />
                                {row.owner_name}
                              </span>
                            ) : (
                              <span
                                className="italic"
                                title="This activity predates author tracking, so the person who recorded it is not on the row. The audit log may still hold it."
                              >
                                author not recorded
                              </span>
                            )}
                          </>
                        )}
                      </div>
                    </div>
                  </div>
                </motion.div>
              );
            })}
          </AnimatePresence>
        </div>
      )}
    </div>
  );
};
