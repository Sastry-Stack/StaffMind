/**
 * Needs your attention — consultants about to end, reqs aging with no
 * submittal, and interviews waiting on feedback: OPPORTUNITIES only. "AE gone
 * quiet" left on 2026-12-14 (Manny & Srikanth: this box is about
 * opportunities; an AE's activity is the AE ramp & recency scorecard's).
 *
 * Each item is raised by a DETERMINISTIC RULE against limits your org set
 * (Settings → Staffing benchmarks); the next step is fixed text from the
 * server, never generated. Money at stake is the server's figure in the unit
 * it named — this file only prints it.
 *
 * Srikanth & Narahari, 2026-12-08: a long list is the view for the person
 * doing the work; whoever owns the team needs a SNAPSHOT first — where the
 * team is struggling and who is falling behind — and clicks into the detail.
 * So the block is shaped by who is looking (the server's `can_see_team`):
 *   - Head of Operations: four count tiles + "who needs a hand" (alerts per
 *     person, stacked by kind). Everyone / My team narrows it to the people who
 *     report to them. Clicking a tile or a person opens the list, filtered.
 *   - Account Executive: their own items only, as a list — their priorities.
 * Nothing is computed here beyond counting the server's items.
 */
import { useMemo, useState } from 'react';
import { AlertTriangle, X } from 'lucide-react';
import { Link } from 'react-router-dom';
import { EvidencePill } from '@/components/enterprise';
import { useRemoteData } from '@/lib/api/useRemoteData';
import { Staffing, type StaffingAttentionItem } from '@/lib/api/endpoints';
import { Panel } from '@/components/staffing/StaffingUI';
import { cn } from '@/lib/utils';
import { NotLoaded, Segmented, stakeLabel } from './rampShared';
import { alertHref } from '@/components/staffing/alertFocus';

const TITLE = 'Needs your attention';

type Kind = StaffingAttentionItem['kind'];

/** Fixed colour per alert kind (identity, never rank). Colour is never alone:
 *  every swatch sits beside its label and its count.
 *
 *  2026-12-14 (Manny's review): the industry's words - "Upcoming ends" (was
 *  Roll-off), "Req aging" (was Role aging; "req" = requisition, in the ALERTS
 *  only - the rest of the app still says role until that naming is decided),
 *  "Interview feedback" (was Feedback stall). Upcoming ends is FIRST and RED
 *  ("we're going to lose billing") - the status palette's critical red; it was
 *  green, which read as good news. Red cannot sit beside orange (they fail the
 *  normal-vision separation check), so blue comes between them. Order +
 *  colours pass the palette validator in light and dark. */
export const KINDS: { kind: Kind; label: string; hint: string; swatch: string }[] = [
  { kind: 'rolloff', label: 'Upcoming ends', hint: 'Consultants ending within 30 days - billing at risk',
    swatch: 'bg-[#d03b3b] dark:bg-[#d03b3b]' },
  { kind: 'role_aging', label: 'Req aging', hint: 'Open reqs with no submittals',
    swatch: 'bg-[#2a78d6] dark:bg-[#3987e5]' },
  { kind: 'feedback_stall', label: 'Interview feedback', hint: 'Interviewed, no client decision',
    swatch: 'bg-[#eb6834] dark:bg-[#d95926]' },
];
const kindLabel = (k: Kind) => KINDS.find((x) => x.kind === k)?.label ?? k;
const kindSwatch = (k: Kind) => KINDS.find((x) => x.kind === k)?.swatch ?? 'bg-muted-foreground';

const TEAMS = [
  { value: 'all', label: 'Everyone' },
  { value: 'mine', label: 'My team' },
];

const NOBODY = '__none__';
const ownerKey = (i: StaffingAttentionItem) => i.owner_user_id ?? NOBODY;

const what = (i: StaffingAttentionItem) =>
  [i.account_name, i.role_title, i.staffing_type_short, i.detail].filter(Boolean).join(' · ');

/** Alerts per person, each split by kind — the chart's rows, most first. */
export const byPerson = (items: StaffingAttentionItem[]) => {
  const rows = new Map<string, { key: string; name: string; total: number; counts: Partial<Record<Kind, number>> }>();
  for (const i of items) {
    const key = ownerKey(i);
    const row = rows.get(key) ?? { key, name: i.owner_name ?? 'Not assigned', total: 0, counts: {} };
    row.total += 1;
    row.counts[i.kind] = (row.counts[i.kind] ?? 0) + 1;
    rows.set(key, row);
  }
  return [...rows.values()].sort((a, b) => b.total - a.total || a.name.localeCompare(b.name));
};

const AttentionTable = ({ items }: { items: StaffingAttentionItem[] }) => (
  <div className="overflow-x-auto" data-testid="ramp-attention">
    <table className="w-full text-sm">
      <thead>
        <tr className="text-left text-xs uppercase text-muted-foreground">
          <th className="py-1.5 pr-2 font-medium">Alert</th>
          <th className="py-1.5 pr-2 font-medium">What</th>
          <th className="py-1.5 pr-2 font-medium">Owner · cohort</th>
          <th className="py-1.5 pr-2 text-right font-medium">Days</th>
          <th className="py-1.5 pr-2 text-right font-medium">Money at stake</th>
          <th className="py-1.5 font-medium">Suggested next step</th>
        </tr>
      </thead>
      <tbody>
        {items.map((i, n) => (
          <tr key={`${i.kind}-${i.role_id ?? i.requirement_id ?? i.owner_user_id ?? n}`}
            className="border-t border-border/60 align-top" data-testid={`attention-${i.kind}`}>
            <td className="py-2 pr-2">
              {/* The kind's own colour - the same dot as its tile, legend and
                  bar, so a row reads as the alert it is (2026-12-14). The
                  label stays in text ink; the dot carries the identity. */}
              <span className="inline-flex items-center gap-1.5 whitespace-nowrap rounded-full border border-border px-2 py-0.5 text-xs font-medium"
                data-testid={`attention-kind-${i.kind}`}>
                <span className={cn('h-2 w-2 shrink-0 rounded-full', kindSwatch(i.kind))} aria-hidden />
                {i.label}
              </span>
            </td>
            <td className="py-2 pr-2 text-foreground">
              {/* 2026-12-11: every alert opens the exact item and outlines it
                  (alertFocus) - the role and positions on the opportunity, or
                  the person's row in the AE scorecard. */}
              {alertHref(i) ? (
                <Link to={alertHref(i)!}
                  title={`Open ${i.requirement_short_id ?? 'the opportunity'} at this ${i.kind === 'role_aging' ? 'requirement' : 'position'}`}
                  className="text-primary hover:underline" data-testid="attention-link">
                  {what(i) || i.requirement_short_id || 'Open'}
                </Link>
              ) : (what(i) || '—')}
              {i.requirement_short_id && <span className="block text-xs text-muted-foreground">{i.requirement_short_id}</span>}
            </td>
            <td className="py-2 pr-2 text-muted-foreground">
              {i.owner_name ?? 'Not assigned'}
              {i.owner_cohort ? <span className="text-xs"> · {i.owner_cohort}</span> : null}
            </td>
            <td className="py-2 pr-2 text-right tabular-nums">{i.days ?? '—'}</td>
            <td className="py-2 pr-2 text-right tabular-nums" data-testid="attention-stake">{stakeLabel(i.money)}</td>
            <td className="py-2 text-muted-foreground">{i.step}</td>
          </tr>
        ))}
      </tbody>
    </table>
  </div>
);

/** The manager's snapshot: four count tiles, then alerts per person. */
const Snapshot = ({ items, kind, owner, onKind, onOwner }: {
  items: StaffingAttentionItem[];
  kind: Kind | null; owner: string | null;
  onKind: (k: Kind | null) => void; onOwner: (o: string | null) => void;
}) => {
  const people = useMemo(() => byPerson(items), [items]);
  const most = Math.max(1, ...people.map((p) => p.total));
  return (
    <div className="space-y-4" data-testid="attention-snapshot">
      <div className="grid grid-cols-1 gap-2 sm:grid-cols-3">
        {KINDS.map((k) => {
          const mine = items.filter((i) => i.kind === k.kind);
          const who = new Set(mine.map(ownerKey)).size;
          const on = kind === k.kind;
          return (
            <button key={k.kind} type="button" onClick={() => onKind(on ? null : k.kind)} aria-pressed={on}
              title={`${k.hint} — click to see them`} data-testid={`attention-tile-${k.kind}`}
              className={cn('rounded-xl border p-3 text-left transition-colors hover:bg-accent',
                on ? 'border-primary ring-2 ring-primary/20' : 'border-border')}>
              <span className="flex items-center gap-2 text-xs font-medium text-muted-foreground">
                <span className={cn('h-2.5 w-2.5 rounded-sm', k.swatch)} aria-hidden />
                {k.label}
              </span>
              <span className="mt-1 block text-2xl font-semibold tabular-nums text-foreground">{mine.length}</span>
              <span className="block text-xs text-muted-foreground">
                {mine.length ? `${who} ${who === 1 ? 'person' : 'people'} · ${k.hint.toLowerCase()}` : k.hint}
              </span>
            </button>
          );
        })}
      </div>

      <div>
        <h4 className="mb-2 text-xs font-semibold uppercase tracking-wide text-muted-foreground">Needs attention</h4>
        {/* The legend: identity is never colour alone. */}
        <ul className="mb-2 flex flex-wrap gap-x-4 gap-y-1 text-xs text-muted-foreground" aria-label="Alert kinds">
          {KINDS.map((k) => (
            <li key={k.kind} className="inline-flex items-center gap-1.5">
              <span className={cn('h-2.5 w-2.5 rounded-sm', k.swatch)} aria-hidden />{k.label}
            </li>
          ))}
        </ul>
        <ul className="space-y-1" data-testid="attention-people">
          {people.map((p) => {
            const on = owner === p.key;
            const parts = KINDS.filter((k) => p.counts[k.kind]).map((k) => `${k.label} ${p.counts[k.kind]}`);
            return (
              <li key={p.key}>
                <button type="button" onClick={() => onOwner(on ? null : p.key)} aria-pressed={on}
                  title={`${p.name}: ${parts.join(', ')} — click to see them`} data-testid={`attention-person-${p.key}`}
                  className={cn('grid w-full grid-cols-[minmax(7rem,11rem)_1fr_2.5rem] items-center gap-3 rounded-lg px-2 py-1.5 text-left text-sm hover:bg-accent',
                    on && 'bg-primary/10')}>
                  <span className="truncate text-foreground">{p.name}</span>
                  <span className="flex h-3.5 gap-0.5" style={{ width: `${(p.total / most) * 100}%` }}
                    role="img" aria-label={`${p.name}: ${parts.join(', ')}`}>
                    {KINDS.filter((k) => p.counts[k.kind]).map((k, n, arr) => (
                      <span key={k.kind} className={cn('h-full', k.swatch,
                        n === arr.length - 1 && 'rounded-r', n === 0 && 'rounded-l')}
                        style={{ flexGrow: p.counts[k.kind] }} />
                    ))}
                  </span>
                  <span className="text-right font-semibold tabular-nums text-foreground">{p.total}</span>
                </button>
              </li>
            );
          })}
        </ul>
      </div>
    </div>
  );
};

export const RampAttentionBlock = () => {
  const [team, setTeam] = useState<'all' | 'mine'>('all');
  const [kind, setKind] = useState<Kind | null>(null);
  const [owner, setOwner] = useState<string | null>(null);
  const [showAll, setShowAll] = useState(false);
  const state = useRemoteData(['staffing', 'ramp', 'attention', team], () => Staffing.rampAttention(team),
    { keepPrevious: true });
  const pill = <EvidencePill source="heuristic" label="rule" />;
  const canSeeTeam = state.status === 'ok' || state.status === 'partial' ? Boolean(state.data.can_see_team) : false;
  const action = (
    <div className="flex flex-wrap items-center justify-end gap-2">
      {canSeeTeam && (
        <Segmented label="Team" testid="attention-team" options={TEAMS} value={team}
          onChange={(v) => { setTeam(v as 'all' | 'mine'); setOwner(null); }} />
      )}
      {pill}
    </div>
  );

  const notLoaded = NotLoaded({ state, title: TITLE, action });
  if (notLoaded) return notLoaded;
  // `empty` = an answered request with no items (the hook reads `items: []`).
  if (state.status !== 'ok' && state.status !== 'partial') {
    return (
      <Panel title={TITLE} icon={AlertTriangle} action={action}>
        <p className="py-2 text-sm text-muted-foreground" data-testid="attention-empty">Nothing needs your attention.</p>
      </Panel>
    );
  }

  const items = state.data.items;
  // An Account Executive's own priorities: the list, nothing else.
  if (!state.data.can_see_team) {
    return (
      <Panel title={TITLE} icon={AlertTriangle} action={pill}>
        <AttentionTable items={items} />
      </Panel>
    );
  }

  const filtered = items.filter((i) => (!kind || i.kind === kind) && (!owner || ownerKey(i) === owner));
  const ownerName = owner ? (items.find((i) => ownerKey(i) === owner)?.owner_name ?? 'Not assigned') : null;
  const open = showAll || kind !== null || owner !== null;
  return (
    <Panel title={TITLE} icon={AlertTriangle} action={action}>
      {items.length === 0 ? (
        <p className="py-2 text-sm text-muted-foreground" data-testid="attention-empty">
          {team === 'mine' ? 'Nothing needs your attention on your team.' : 'Nothing needs your attention.'}
        </p>
      ) : (
        <>
          <Snapshot items={items} kind={kind} owner={owner} onKind={setKind} onOwner={setOwner} />
          <div className="mt-4 border-t border-border/60 pt-3">
            {open ? (
              <>
                <div className="mb-2 flex flex-wrap items-center gap-2 text-sm">
                  <span className="text-muted-foreground" data-testid="attention-showing">
                    Showing {filtered.length} of {items.length}
                    {kind ? ` · ${kindLabel(kind)}` : ''}{ownerName ? ` · ${ownerName}` : ''}
                  </span>
                  <button type="button" onClick={() => { setKind(null); setOwner(null); setShowAll(false); }}
                    className="inline-flex items-center gap-1 rounded-full border border-border px-2 py-0.5 text-xs hover:bg-accent"
                    data-testid="attention-hide">
                    <X className="h-3 w-3" /> Hide the list
                  </button>
                </div>
                <AttentionTable items={filtered} />
              </>
            ) : (
              <button type="button" onClick={() => setShowAll(true)} data-testid="attention-show-all"
                className="text-sm font-medium text-primary hover:underline">
                Show all {items.length} alerts
              </button>
            )}
          </div>
        </>
      )}
    </Panel>
  );
};

export default RampAttentionBlock;
