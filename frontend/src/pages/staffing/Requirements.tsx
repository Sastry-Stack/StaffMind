/**
 * Requirements — Staffing's confirmed needs (V1 screens 5a list · 5b detail).
 *
 * A requirement is the ENGAGEMENT ("Mainframe modernization"); the things
 * being filled are its ROLES (0104) — "QA Engineer", "Program Manager",
 * "Mainframe Developer" — and each role carries its OWN stage, type, rates
 * and seats, because a program manager neither costs nor moves like a QA.
 * Srikanth, 2026-11-30: "roles are below requirements… each one may deal with
 * a different level of stages."
 *
 * So the detail page is role-centric: the engagement header says WHO this is
 * for (account, hiring manager, lead, owner) and every number that can differ
 * per role — stage, rates, profit, seats — is rendered inside that role's own
 * block and nowhere else. The requirement's own `stage` is a SUMMARY (the
 * least advanced role still being worked) and is read-only here; moving work
 * along goes through `Staffing.setRoleStage`, never `setStage`, which the
 * server now refuses for anything but a single-role requirement.
 *
 * Each position is still closed Won or Lost on its own because other vendors
 * compete — a win through `DecideSeatDialog` with its placement dates, a loss
 * with a countable reason (0113). Candidates stay in the recruiting system;
 * a role logs only submittal and interview COUNTS (`RoleEventDialog`).
 */
import { Fragment, useCallback, useEffect, useId, useState, type ReactNode } from 'react';
import { staffingCanAccess } from '@/lib/division';
import {
  AlertFocusContext, FOCUS_RING, endsInLabel, noSubmittalsLabel, readAlertFocus, useAlertFocus, waitingLabel,
} from '@/components/staffing/alertFocus';
import { Link, useSearchParams } from 'react-router-dom';
import {
  CalendarDays, Check, CheckCircle2, ChevronDown, DoorOpen, FileText, Lock, Search, ChevronRight, ClipboardEdit, ClipboardList, DollarSign, GitBranch, Hourglass, Layers,
  LayoutGrid, List, ListChecks,
  ExternalLink, Loader2, Pencil, Percent, Phone, Plus, RotateCcw, Send, Trash2, TrendingUp, Users, X, XCircle,
} from 'lucide-react';
import { toast } from 'sonner';
import { EntityGrid, MetricCard, type Column } from '@/components/enterprise';
import { ConfirmActionDialog } from '@/components/shared/ConfirmActionDialog';
import { FieldError } from '@/components/shared/FieldError';
import { LogActivityModal } from '@/components/LogActivityModal';
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from '@/components/ui/dialog';
import { RemoteBoundary } from '@/lib/api/RemoteBoundary';
import { useRemoteData } from '@/lib/api/useRemoteData';
import { formatApiError } from '@/lib/api/formatError';
import { formatDateShort, formatTime } from '@/lib/format';
import { useFieldGuard } from '@/lib/forms/useFieldGuard';
import {
  Accounts as AccountsApi, Contacts as ContactsApi, Staffing, StaffingScreens, type StaffingMoneyWorking,
  type StaffingPosition, type StaffingRequirement, type StaffingRole, type StaffingRoleEvent, type StaffingStage,
} from '@/lib/api/endpoints';
import { useAuth } from '@/contexts/AuthContext';
import { RowActionsMenu, type RowAction } from '@/components/shared/RowActionsMenu';
import { isStaffingManager } from '@/lib/roles';
import { cn } from '@/lib/utils';
import { ReopenRequirementDialog, RequirementDialog } from '@/components/staffing/StaffingForms';
import { RoleTeamDialog } from '@/components/staffing/RoleTeamDialog';
import { RoleEventDialog, type RoleEventMode } from '@/components/staffing/RoleEventDialog';
import { positionName, positionNo, positionSpread, positionStage, spreadLabel } from '@/components/staffing/positionStages';
import { DecideSeatDialog } from '@/components/staffing/DecideSeatDialog';
import { INPUT_CLS, LABEL_CLS, STAFFING_TYPES, STAFFING_TYPE_LABEL, WORK_MODES } from '@/components/staffing/staffingShared';
import {
  ActivityFeed, Avatar, ChipBar, Crumbs, DrillChip, MetaItem, Panel, Pill, ReqPill, STAGE_LABEL, StagePill, shortDate,
} from '@/components/staffing/StaffingUI';
import {
  MoneyWorking, RateFields, billLabel, firstInvalid, firstMissing, fmtMoney, fmtPct, fmtRate, moneyPayload,
  moneyValuesFrom, profitLabel, useMoneyPreview, type MoneyKey, type MoneyValues,
  MONEY_LABELS,
} from '@/components/staffing/staffingMoney';

const Requirements = () => {
  const [params, setParams] = useSearchParams();
  const reqId = params.get('requirement_id');
  const open = useCallback((id: string | null) => {
    setParams((prev) => {
      const p = new URLSearchParams(prev);
      if (id) p.set('requirement_id', id); else p.delete('requirement_id');
      return p;
    });
  }, [setParams]);
  return reqId ? <RequirementDetail id={reqId} onBack={() => open(null)} /> : <RequirementList onOpen={open} />;
};

const firstName = (n?: string | null) => (n ? n.split(' ')[0] : '—');

/**
 * How many roles a LIST row holds, when it is worth saying.
 *
 * The server sends `roles_total` on every list row for exactly this (one
 * grouped query for the page — see staffing_service._list, "the list is the
 * place an N+1 costs most"), so nothing here fetches a row's detail to count
 * its roles. One role is the old single-role shape and the ordinary case, so
 * it is left unsaid; two or more changes what the row MEANS and is printed.
 *
 */
const roleCount = (r: StaffingRequirement): number | null =>
  typeof r.roles_total === 'number' && r.roles_total > 1 ? r.roles_total : null;

// ─── List (5a) ───────────────────────────────────────────────────────────────

const RequirementList = ({ onOpen }: { onOpen: (id: string) => void }) => {
  const { user } = useAuth();
  const canDelete = isStaffingManager(user?.role);
  // Rule 13's record actions, which the Staffing grids never had: a user
  // could create a requirement and never retire one. Delete is manager+
  // (STAFFING_MANAGER_ROLES) and SOFT — recoverable from Settings → Deleted
  // records, which a Staffing Head can now reach.
  //
  // There is deliberately no Deactivate/Reactivate pair. A requirement is
  // ended by CLOSING it (deciding its open seats), which is a real business
  // act with its own endpoint and its own reason; a second "inactive" flag
  // beside `status` would be two answers to "is this live".
  const rowActions = (
    r: StaffingRequirement,
    ctx: { refetch: () => void },
  ): RowAction[] => {
    const actions: RowAction[] = [
      { key: 'open', label: 'Open opportunity', icon: ExternalLink, run: () => onOpen(r.id) },
    ];
    if (!canDelete) return actions;
    actions.push({
      key: 'delete', label: 'Delete', icon: Trash2, tone: 'danger', dividerBefore: true,
      confirm: {
        title: 'Delete opportunity?',
        message: `"${r.title}" and its requirements will be removed from lists. `
          + 'Soft-delete — recoverable from Settings → Deleted records, and it '
          + 'never touches the won positions already on the leaderboard.',
        confirmLabel: 'Delete', tone: 'danger',
      },
      run: async () => {
        try {
          await Staffing.deleteRequirement(r.id);
          toast.success('Opportunity deleted (recoverable)');
          ctx.refetch();
        } catch (err) {
          toast.error(formatApiError(err, 'Delete failed'));
        }
      },
    });
    return actions;
  };

  const [params] = useSearchParams();
  const [showCreate, setShowCreate] = useState(false);
  const [board, setBoard] = useState(false);
  const [type, setType] = useState(params.get('type') ?? '');
  const [status, setStatus] = useState(params.get('status') ?? '');
  // Drill from Today's "Pipeline by stage": requirements with an OPEN role at
  // these stages (comma list, e.g. "open,sourcing") — the roles the row counts.
  const [stage, setStage] = useState(params.get('stage') ?? '');
  // Drill from Today's "Top by positions won": one person's requirements.
  const [owner, setOwner] = useState(params.get('owner') ?? '');
  const team = useRemoteData(['staffing', 'team', owner], () => Staffing.team(), {
    isEmpty: () => false, enabled: !!owner,
  });
  const ownerName = owner && team.status === 'ok'
    ? team.data.find((u) => u.id === owner)?.name ?? 'this person'
    : '';
  // Drills from an Account or Contact page's money cards.
  const [account, setAccount] = useState(params.get('account') ?? '');
  const [hm, setHm] = useState(params.get('hm') ?? '');
  const acctRec = useRemoteData(['staffing', 'drill-account', account], () => AccountsApi.get(account), {
    isEmpty: () => false, enabled: !!account,
  });
  const hmRec = useRemoteData(['staffing', 'drill-hm', hm], () => ContactsApi.get(hm), {
    isEmpty: () => false, enabled: !!hm,
  });
  const accountName = acctRec.status === 'ok' ? String(acctRec.data.name ?? '') : '…';
  const hmName = hmRec.status === 'ok'
    ? `${hmRec.data.first_name ?? ''} ${hmRec.data.last_name ?? ''}`.trim() : '…';
  // Drill from Today's positions donut or a summary card here: requirements
  // holding at least one won / lost / open seat.
  const [outcome, setOutcome] = useState<'' | 'won' | 'lost' | 'open'>(() => {
    const o = params.get('outcome') ?? '';
    return o === 'won' || o === 'lost' || o === 'open' ? o : '';
  });
  // The summary cards count EVERY requirement (no type / status / owner), so
  // a card replaces those filters — otherwise the list and the card disagree.
  // "Requirements" and "Positions" both list them all; the seat cards list
  // the requirements holding a seat of that outcome.
  // "Monthly profit" lists the same requirements as "Won" (the ones whose
  // placed seats earn it), but stays its own card so its ring is its own.
  const [allCard, setAllCard] = useState<'' | 'total' | 'positions' | 'profit'>('');
  type CardKey = 'total' | 'positions' | 'open' | 'won' | 'lost' | 'profit';
  const cardActive = (c: string) =>
    c === 'won' ? outcome === 'won' && allCard !== 'profit'
      : c === 'profit' ? allCard === 'profit'
        : allCard === c || outcome === c;
  const pick = (c: CardKey) => {
    const active = cardActive(c);
    setType(''); setStatus(''); setOwner(''); setAccount(''); setHm(''); setStage('');
    if (c === 'total' || c === 'positions') {
      setOutcome('');
      setAllCard(active ? '' : c);
    } else if (c === 'profit') {
      setAllCard(active ? '' : 'profit');
      setOutcome(active ? '' : 'won');
    } else {
      setAllCard('');
      setOutcome(active ? '' : c);
    }
  };
  const cardBtn = (c: CardKey, label: string, node: ReactNode) => (
    <button type="button" onClick={() => pick(c)} aria-pressed={cardActive(c)} title={`Show ${label}`}
      className={cn('rounded-lg text-left outline-none focus-visible:ring-2 focus-visible:ring-primary',
        cardActive(c) && 'ring-2 ring-primary')}>
      {node}
    </button>
  );
  const [gridKey, setGridKey] = useState(0);
  const sum = useRemoteData(['staffing', 'sum-reqs', gridKey], () => StaffingScreens.requirementsSummary(), { isEmpty: () => false });
  const s = sum.status === 'ok' ? sum.data : null;
  const filters = {
    staffing_type: type || undefined, status: status || undefined, owner_user_id: owner || undefined,
    position_outcome: outcome || undefined,
    account_id: account || undefined, hiring_manager_contact_id: hm || undefined,
    stage: stage || undefined,
  };
  const stageLabel = stage.split(',').filter(Boolean)
    .map((s) => s.charAt(0).toUpperCase() + s.slice(1)).join(' / ');

  const columns: Column<StaffingRequirement>[] = [
    { key: 'title', header: 'Opportunity', sortKey: 'title', maxWidthPx: 220,
      cell: (r) => (
        <div>
          <div className="font-medium text-foreground">{r.title}</div>
          <div className="text-xs text-muted-foreground">
            {r.short_id}
            {roleCount(r) !== null && (
              <span title="This engagement holds several requirements, each with its own stage and rates — open it to see them">
                {' · '}{roleCount(r)} requirements
              </span>
            )}
          </div>
        </div>
      ) },
    { key: 'account', header: 'Account · Hiring manager',
      cell: (r) => <div><div>{r.account_name}</div><div className="text-xs text-muted-foreground">{r.hiring_manager_name ?? '—'}</div></div> },
    // Owner sits up front so it is on screen without scrolling sideways —
    // the leaderboard drills here by owner.
    { key: 'owner', header: 'Owner',
      cell: (r) => <span className="inline-flex items-center gap-1.5 whitespace-nowrap"><Avatar name={r.owner_name} />{r.owner_name ?? '—'}</span> },
    { key: 'type', header: 'Type', cell: (r) => r.staffing_type_short ?? '—' },
    { key: 'stage', header: 'Stage', cell: (r) => <StagePill stage={r.stage} label={r.stage_label} /> },
    { key: 'lead', header: 'From lead', cell: (r) => r.lead_subject ?? '—' },
    { key: 'positions', header: 'Positions', align: 'right', cell: (r) => <span className="tabular-nums">{r.positions_total}</span> },
    { key: 'won', header: 'Won', align: 'right', cell: (r) => <span className="tabular-nums text-emerald-700 dark:text-emerald-400">{r.positions_won}</span> },
    { key: 'lost', header: 'Lost', align: 'right', cell: (r) => <span className="tabular-nums text-red-700 dark:text-red-400">{r.positions_lost}</span> },
    { key: 'open', header: 'Open', align: 'right', cell: (r) => <span className={cn('tabular-nums', r.positions_open > 0 && 'font-semibold')}>{r.positions_open}</span> },
    { key: 'bill', header: 'Bill rate', align: 'right', cell: (r) => <span className="whitespace-nowrap tabular-nums">{billLabel(r)}</span> },
    { key: 'profit', header: 'Profit', align: 'right', cell: (r) => <span className="whitespace-nowrap tabular-nums">{profitLabel(r)}</span> },
    { key: 'monthly', header: 'Profit run rate / mo', align: 'right',
      cell: (r) => r.staffing_type === 'full_time'
        ? <span className="whitespace-nowrap text-xs text-muted-foreground" title="Full-Time earns a one-time fee, not monthly profit">
            {r.hiring_fees_won ? `${fmtMoney(r.hiring_fees_won)} fee` : '—'}</span>
        : <span className="whitespace-nowrap tabular-nums" title="What the placed positions earn per month">{fmtMoney(r.monthly_profit_won)}</span> },
    { key: 'status', header: 'Status', sortKey: 'status', cell: (r) => <ReqPill status={r.status} /> },
  ];

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center gap-3">
        <span className="flex h-9 w-9 items-center justify-center rounded-lg bg-primary/10 text-primary"><ClipboardList className="h-5 w-5" /></span>
        <div>
          <h1 className="text-lg font-semibold">Opportunities</h1>
          <p className="text-sm text-muted-foreground">Confirmed needs from leads closed won</p>
        </div>
        <div className="ml-auto flex gap-2">
          <button onClick={() => setBoard((b) => !b)} aria-pressed={board}
            className="inline-flex items-center gap-1.5 rounded-lg border border-border bg-card px-3 py-1.5 text-sm font-medium hover:bg-accent">
            {board ? <><List className="h-4 w-4" /> List</> : <><LayoutGrid className="h-4 w-4" /> Board</>}
          </button>
          <button onClick={() => setShowCreate(true)} className="inline-flex items-center gap-1.5 rounded-lg gradient-primary px-3.5 py-1.5 text-sm font-medium text-primary-foreground shadow-glow"><Plus className="h-4 w-4" /> New Opportunity</button>
        </div>
      </div>
      <div className="grid grid-cols-2 gap-3 lg:grid-cols-6">
        {cardBtn('total', 'all opportunities',
          <MetricCard icon={ClipboardList} tone="primary" label="Opportunities" value={s?.total ?? '…'} sublabel={`${s?.open ?? 0} open · ${s?.closed ?? 0} closed`} />)}
        {cardBtn('positions', 'every opportunity and its positions',
          <MetricCard icon={Users} tone="info" label="Positions" value={s?.positions ?? '…'} sublabel="people asked for" />)}
        {cardBtn('open', 'opportunities with open positions',
          <MetricCard icon={Hourglass} tone="warning" label="Open positions" value={s?.open_positions ?? '…'} sublabel="still to fill" />)}
        {cardBtn('won', 'opportunities with won positions',
          <MetricCard icon={CheckCircle2} tone="success" label="Won" value={s?.won ?? '…'} sublabel="positions we filled" />)}
        {cardBtn('lost', 'opportunities with lost positions',
          <MetricCard icon={XCircle} tone="destructive" label="Lost" value={s?.lost ?? '…'} sublabel="filled by others or cancelled" />)}
        {cardBtn('profit', 'the opportunities whose placed positions earn this',
          <MetricCard icon={TrendingUp} tone="success" label={MONEY_LABELS.profitRunRate} value={s ? fmtMoney(s.money.monthly_profit) : '…'}
            sublabel={s ? `${fmtPct(s.money.margin)} margin · ${fmtMoney(s.money.hiring_fees)} hiring fees` : ''} />)}
      </div>
      <ChipBar groups={[
        { label: 'Type', value: type, onChange: setType, allLabel: 'All', allCount: s?.total,
          chips: STAFFING_TYPES.map((t) => ({ key: t.value, label: t.label, count: s?.by_type[t.value] ?? 0 })) },
        { label: 'Status', value: status, onChange: setStatus,
          chips: [{ key: 'open', label: 'Open', count: s?.by_status.open ?? 0 }, { key: 'closed', label: 'Closed', count: s?.by_status.closed ?? 0 }] },
      ]} />
      {owner && (
        <div className="flex items-center gap-2 text-sm" data-testid="owner-drill">
          <span className="inline-flex items-center gap-1.5 rounded-full border border-primary bg-primary/10 px-2.5 py-1 text-xs font-medium text-primary">
            Owner: {ownerName || '…'}
            <button type="button" onClick={() => setOwner('')} aria-label="Clear the owner filter"
              className="rounded-full hover:opacity-70"><X className="h-3.5 w-3.5" /></button>
          </span>
          <span className="text-xs text-muted-foreground">Opportunities owned by {ownerName || '…'}</span>
        </div>
      )}
      {stage && (
        <DrillChip testid="stage-drill" label={<>Stage: {stageLabel}</>}
          hint={`Opportunities with an open requirement at ${stageLabel}`} onClear={() => setStage('')} />
      )}
      {account && (
        <DrillChip testid="account-drill" label={<>Account: {accountName}</>} hint={`Opportunities at ${accountName}`}
          onClear={() => setAccount('')} />
      )}
      {hm && (
        <DrillChip testid="hm-drill" label={<>Hiring manager: {hmName}</>} hint={`Opportunities from ${hmName}`}
          onClear={() => setHm('')} />
      )}
      {outcome && (
        <div className="flex items-center gap-2 text-sm" data-testid="outcome-drill">
          <span className={cn('inline-flex items-center gap-1.5 rounded-full border px-2.5 py-1 text-xs font-medium',
            outcome === 'won'
              ? 'border-emerald-500 bg-emerald-500/10 text-emerald-700 dark:text-emerald-300'
              : outcome === 'lost'
                ? 'border-red-500 bg-red-500/10 text-red-700 dark:text-red-300'
                : 'border-amber-500 bg-amber-500/10 text-amber-700 dark:text-amber-300')}>
            With {outcome} positions
            <button type="button" onClick={() => setOutcome('')} aria-label={`Clear the ${outcome} positions filter`}
              className="rounded-full hover:opacity-70"><X className="h-3.5 w-3.5" /></button>
          </span>
          <span className="text-xs text-muted-foreground">
            Opportunities with at least one {outcome} position · {outcome === 'won' ? s?.won : outcome === 'lost' ? s?.lost : s?.open_positions} {outcome} in total
          </span>
        </div>
      )}
      {board ? (
        <Board filters={filters} onOpen={onOpen} refreshKey={gridKey} />
      ) : (
        <EntityGrid<StaffingRequirement>
          key={`${gridKey}-${type}-${status}-${owner}-${outcome}-${account}-${hm}-${stage}`}
          queryKey={['staffing-requirements', 'grid', type, status, owner, outcome, account, hm, stage]}
          countLabel="opportunities"
          savedViewsEntity="staffing_requirements"
          savedViewsNoun="opportunities"
          fetchPage={(f) => Staffing.requirements({
            page: f.page, page_size: f.pageSize, q: f.q || undefined, sort: f.sort, order: f.order, ...filters,
          }).then((r) => ({ rows: r.items, total: r.total }))}
          columns={columns}
          rowKey={(r) => r.id}
          onRowClick={(r) => onOpen(r.id)}
          exportDataset="requirements"
          // The SAME mapping fetchPage uses, so the file holds the rows on
          // screen (FILTERED EXPORT law) — it used to drop every page filter.
          exportParams={(f) => ({ q: f.q || undefined, sort: f.sort, order: f.order, ...filters })}
          rowActions={(r, ctx) => <RowActionsMenu actions={rowActions(r, ctx)} />}
          defaultSort={{ key: 'created', order: 'asc' }}
          searchPlaceholder="Filter opportunities…"
          emptyTitle="No opportunities match"
          emptyMessage="Opportunities are created when a lead is closed won, or with New Opportunity."
        />
      )}
      <RequirementDialog open={showCreate} onClose={() => setShowCreate(false)}
        onSaved={(r) => { setGridKey((k) => k + 1); sum.retry(); onOpen(r.id); }} />
    </div>
  );
};

/** Board view: one column per status, each a server page of its own. */
const Board = ({ filters, onOpen, refreshKey }: {
  filters: Record<string, string | undefined>; onOpen: (id: string) => void; refreshKey: number;
}) => {
  const cols = (filters.status ? [filters.status] : ['open', 'closed']) as ('open' | 'closed')[];
  return (
    <div className={cn('grid gap-3', cols.length > 1 && 'lg:grid-cols-2')}>
      {cols.map((st) => <BoardColumn key={st} status={st} filters={filters} onOpen={onOpen} refreshKey={refreshKey} />)}
    </div>
  );
};

const BoardColumn = ({ status, filters, onOpen, refreshKey }: {
  status: 'open' | 'closed'; filters: Record<string, string | undefined>; onOpen: (id: string) => void; refreshKey: number;
}) => {
  const st = useRemoteData(['staffing', 'board', status, JSON.stringify(filters), refreshKey],
    () => Staffing.requirements({ ...filters, status, page_size: 50, sort: 'created', order: 'asc' }), { isEmpty: () => false });
  const items = st.status === 'ok' ? st.data.items : [];
  const total = st.status === 'ok' ? st.data.total : 0;
  return (
    <div className="rounded-xl border border-border bg-muted/30 p-3">
      <div className="mb-2 flex items-center gap-2 text-sm font-semibold"><ReqPill status={status} /><span className="text-muted-foreground">{total}</span></div>
      <div className="space-y-2">
        {items.map((r) => (
          <button key={r.id} onClick={() => onOpen(r.id)} className="block w-full rounded-lg border border-border bg-card p-3 text-left hover:border-primary/40">
            <div className="flex items-center gap-2"><span className="font-medium">{r.title}</span><span className="ml-auto text-xs text-muted-foreground">{r.short_id}</span></div>
            <div className="text-xs text-muted-foreground">
              {r.account_name} · {r.staffing_type_short}
              {roleCount(r) !== null && ` · ${roleCount(r)} requirements`}
            </div>
            <div className="mt-1.5 flex items-center gap-3 text-xs tabular-nums">
              <span>{r.positions_total} positions</span>
              <span className="text-emerald-700 dark:text-emerald-400">{r.positions_won} won</span>
              <span className="text-red-700 dark:text-red-400">{r.positions_lost} lost</span>
              <span className="font-semibold">{r.positions_open} open</span>
              <span className="ml-auto inline-flex items-center gap-1"><Avatar name={r.owner_name} />{firstName(r.owner_name)}</span>
            </div>
          </button>
        ))}
        {total > items.length && <p className="text-center text-xs text-muted-foreground">Showing {items.length} of {total} — use the list to see the rest.</p>}
        {!items.length && st.status === 'ok' && <p className="py-4 text-center text-sm text-muted-foreground">None.</p>}
      </div>
    </div>
  );
};

// ─── Stage and rates (V2) ────────────────────────────────────────────────────

/** A role's stages. Each step shows an ICON that names it, never a step
 *  number: on a role tracker "4" read as "4 positions interviewing", and the
 *  only numbers there are the position counts under the steps. */
const STAGE_STEPS: { key: StaffingStage; label: string; icon: typeof Check }[] = (
  [['open', DoorOpen], ['sourcing', Search], ['submitted', Send], ['interviewing', Users], ['offer', FileText], ['closed', Lock]] as const
).map(([key, icon]) => ({ key, label: STAGE_LABEL[key], icon }));

/**
 * Everything a money card needs, named structurally rather than tied to one
 * shape: rates live on the ROLE now (0104), and the requirement row still
 * carries its own legacy copy, so both satisfy this.
 */
type PricedRow = Pick<StaffingRole,
  'staffing_type' | 'bill_rate' | 'pay_rate' | 'vms_fee_pct' | 'salary' | 'fee_pct' | 'project_value'
  | 'project_cost' | 'has_rates' | 'profit_per_hour' | 'margin' | 'monthly_profit_won' | 'monthly_profit_open'
  | 'hiring_fee' | 'hiring_fees_won' | 'hiring_fees_open' | 'project_profit' | 'profit_per_week'>;

/** Full-Time and SOW carry three money cards; the hourly types (T&M,
 *  Enterprise) a fourth — GP per week per seat (0113). */
const hasWeeklyCard = (staffingType: string) => staffingType !== 'full_time' && staffingType !== 'sow_package';

const RATE_FIELDS = ['bill_rate', 'pay_rate', 'vms_fee_pct', 'salary', 'fee_pct', 'project_value', 'project_cost'] as const;

/**
 * Is this role priced EXACTLY as its requirement is?
 *
 * Only then may the requirement's server-computed `money_working` be shown as
 * the working behind the role's card. The two carry separate copies of the
 * same rates — the create form seeds both, but editing the requirement writes
 * only its own — so they can drift, and a popup that explains one set of
 * numbers under a card showing another is worse than no popup at all
 * (`MoneyWorking` exists precisely so the two can never disagree).
 *
 * Comparison, not arithmetic: nothing here computes money.
 */
const pricedAlike = (role: StaffingRole, req: StaffingRequirement): boolean =>
  role.staffing_type === req.staffing_type
  && role.duration_months === req.duration_months
  && RATE_FIELDS.every((f) => role[f] === req[f]);

/** The money cards of one role — which ones depend on its type.
 *
 *  Every figure printed here was computed by the server (the Formula Library);
 *  this picks cards and formats, and does no arithmetic. */
const RateCards = ({ row, working }: { row: PricedRow; working?: StaffingMoneyWorking | null }) => {
  // The (i) on the profit / hiring-fee card: click for the working behind the
  // number (server text). No working ⇒ nothing to explain ⇒ no icon.
  const workingInfo = working
    ? { info: <MoneyWorking working={working} />, infoTrigger: 'click' as const }
    : {};
  if (row.staffing_type === 'full_time') {
    return (
      <>
        <MetricCard icon={DollarSign} tone="primary" label="Salary" value={fmtMoney(row.salary)} sublabel="per year" />
        <MetricCard icon={Percent} tone="info" label="Fee %" value={row.fee_pct != null ? `${row.fee_pct}%` : '—'} />
        <MetricCard icon={TrendingUp} tone="success" label="Hiring fee" value={fmtMoney(row.hiring_fee)} {...workingInfo}
          sublabel={`one-time · ${fmtMoney(row.hiring_fees_won)} earned · ${fmtMoney(row.hiring_fees_open)} open`} />
      </>
    );
  }
  if (row.staffing_type === 'sow_package') {
    return (
      <>
        <MetricCard icon={DollarSign} tone="primary" label="Project value" value={fmtMoney(row.project_value)} sublabel="fixed price" />
        <MetricCard icon={DollarSign} tone="warning" label="Estimated cost" value={fmtMoney(row.project_cost)} />
        <MetricCard icon={TrendingUp} tone="success" label="Profit" {...workingInfo}
          value={<>{fmtMoney(row.project_profit)} <span className="text-sm font-normal text-muted-foreground">· {fmtPct(row.margin)}</span></>}
          sublabel={row.monthly_profit_won != null
            ? `${fmtMoney(row.monthly_profit_won)} / mo won · ${fmtMoney(row.monthly_profit_open)} / mo open`
            : 'set a duration to see it per month'} />
      </>
    );
  }
  return (
    <>
      <MetricCard icon={DollarSign} tone="primary" label="Bill rate" value={fmtRate(row.bill_rate)}
        sublabel={row.staffing_type === 'enterprise_account' && row.vms_fee_pct != null ? `${row.vms_fee_pct}% VMS fee` : 'what the client pays'} />
      <MetricCard icon={DollarSign} tone="warning" label="Pay rate" value={fmtRate(row.pay_rate)} sublabel="what the consultant gets" />
      <MetricCard icon={TrendingUp} tone="success" label="Profit" {...workingInfo}
        value={<>{fmtRate(row.profit_per_hour)} <span className="text-sm font-normal text-muted-foreground">· {fmtPct(row.margin)}</span></>}
        sublabel={row.has_rates ? `${fmtMoney(row.monthly_profit_won)} / mo won · ${fmtMoney(row.monthly_profit_open)} / mo open` : undefined} />
      {/* GP per week for ONE seat (0113) — the server's figure. Full-Time
          earns a one-time fee and an SOW a project profit, so neither has a
          weekly card (they return above). */}
      <MetricCard icon={TrendingUp} tone="success" label="Est. GP / week (per seat)"
        value={row.profit_per_week != null ? fmtMoney(row.profit_per_week) : '—'}
        sublabel={row.profit_per_week != null ? 'gross profit for one placed seat' : 'no rates yet'} />
    </>
  );
};

/**
 * Where ONE role is. The owner moves it; Closed follows that role's seats.
 *
 * The stage belongs to the role (0104), so this calls `setRoleStage` and names
 * the role in its toast — on a four-role engagement "Stage: Interviewing" on
 * its own would not say which of the four moved.
 */
const RoleStage = ({ role, seats = [] }: {
  requirementId?: string; role: StaffingRole; seats?: StaffingPosition[]; canAct?: boolean; onChanged?: () => void;
}) => {
  // 2026-12-10: the tracker is READ-ONLY. A role's stage follows its
  // positions (each moved with Update status: Sourcing / Submitted /
  // Interview / Offer), forward only, on the server - there is no "Move to"
  // button and no clickable step, so the role can never claim a stage none
  // of its positions has reached.
  const cur = STAGE_STEPS.findIndex((s) => s.key === role.stage);
  // Where the OPEN positions are (positionStages.ts). The role's stage turns
  // amber when they are not all there: some at another stage, or behind it.
  const spread = positionSpread(seats);
  const behind = seats.filter((p) => p.outcome === 'open'
    && STAGE_STEPS.findIndex((s) => s.key === positionStage(p)) < cur).length;
  const uneven = spread.open > 0 && role.stage !== 'closed' && (spread.mixed || behind > 0);
  // The furthest-BEHIND open position: every stage from it up to the role's
  // stage is one that not every position has got beyond.
  const openIdx = seats.filter((p) => p.outcome === 'open')
    .map((p) => STAGE_STEPS.findIndex((s) => s.key === positionStage(p)));
  const behindIdx = openIdx.length ? Math.min(...openIdx) : cur;
  return (
    <div data-testid={`role-stage-${role.seq}`}>
      <ol className="flex items-start">
        {STAGE_STEPS.map((s, i) => {
          const done = i < cur; const here = i === cur;
          // 2026-12-10: a passed stage gets the blue tick only when EVERY open
          // position has moved beyond it. A stage some position is still on -
          // or has not reached yet - is amber: "Sourcing ✓" read as finished
          // while 9 of 10 positions were sourcing, and "Interviewing ✓" while
          // one position was still at Submitted and had never interviewed.
          const amber = uneven && i >= behindIdx && i <= cur;
          return (
            // Each step sizes to its content and the connecting line takes the
            // rest of the row (a full-width button left the line no room, so
            // it never showed).
            <li key={s.key} className="flex flex-1 items-start last:flex-none">
              <div aria-current={here ? 'step' : undefined}
                title={s.key === 'closed'
                  ? 'Closes by itself when every position on this requirement is Won or Lost'
                  : `${s.label} - moves as positions are updated`}
                className="flex shrink-0 flex-col items-center gap-1 text-xs">
                <span className={cn('flex h-7 w-7 items-center justify-center rounded-full border-2 text-xs font-semibold',
                  done && !amber && 'border-primary bg-primary text-primary-foreground',
                  here && !uneven && 'border-primary bg-primary text-primary-foreground ring-4 ring-primary/20',
                  amber && 'border-amber-500 bg-amber-500 text-white',
                  here && uneven && 'ring-4 ring-amber-500/25',
                  !done && !here && !amber && 'border-border bg-card text-muted-foreground')}
                  data-testid={here ? `role-stage-current-${role.seq}` : `role-stage-step-${role.seq}-${s.key}`}
                  data-uneven={amber ? 'true' : undefined} data-done={done && !amber ? 'true' : undefined} aria-hidden>
                  {done && !amber ? <Check className="h-3.5 w-3.5" strokeWidth={3} /> : <s.icon className="h-3.5 w-3.5" />}
                </span>
                <span className={cn(here ? 'font-semibold text-foreground' : amber ? 'font-medium text-amber-800 dark:text-amber-300' : 'text-muted-foreground')}>{s.label}</span>
                {/* How many open positions are at this stage right now. */}
                {spread.open > 0 && (s.key === 'sourcing' || s.key === 'submitted' || s.key === 'interviewing' || s.key === 'offer')
                  && spread.counts[s.key] > 0 && (
                  <span className={cn('rounded-full px-1.5 text-xs tabular-nums',
                    uneven ? 'bg-amber-500/15 text-amber-800 dark:text-amber-300' : 'bg-muted text-muted-foreground')}
                    data-testid={`role-stage-count-${role.seq}-${s.key}`}>
                    {spread.counts[s.key]} {spread.counts[s.key] === 1 ? 'position' : 'positions'}
                  </span>
                )}
              </div>
              {i < STAGE_STEPS.length - 1 && <span className={cn('mx-1 mt-3.5 h-0.5 min-w-4 flex-1', i < cur ? 'bg-primary' : 'bg-border')} />}
            </li>
          );
        })}
      </ol>
      {uneven && (
        <p className="mt-2 rounded-lg border border-amber-500/40 bg-amber-500/10 px-3 py-1.5 text-xs text-amber-800 dark:text-amber-300"
          data-testid={`role-stage-uneven-${role.seq}`}>
          Not every open position is at {STAGE_STEPS[cur]?.label ?? 'this stage'} yet: {spreadLabel(spread)}.
        </p>
      )}
      <p className="mt-3 text-xs text-muted-foreground">
        {role.stage === 'closed'
          ? 'Every position on this requirement is decided, so the requirement is closed.'
          : 'The stage moves as positions are updated (Update status on each position). Closed happens by itself when every position is Won or Lost.'}
      </p>
    </div>
  );
};

/** One role's seats — each won or lost on its own, because vendors compete. */
/** A won seat's placement dates (0113). Full-Time is permanent: start only. */
const placementDates = (p: StaffingPosition, permanent: boolean): string => {
  if (p.outcome !== 'won' || !p.start_date) return '—';
  if (permanent) return `Starts ${shortDate(p.start_date)} · permanent`;
  return p.end_date ? `${shortDate(p.start_date)} → ${shortDate(p.end_date)}` : `${shortDate(p.start_date)} → no end date`;
};

/** One position's history, oldest first: every submittal and interview step
 *  logged on it, then the decision (won with its start, or lost with its
 *  reason). Built from what the requirement read already carries. */
const seatHistory = (p: StaffingPosition, events: StaffingRoleEvent[]) => {
  const steps = events
    .filter((e) => e.position_id === p.id)
    .slice()
    .reverse()
    .map((e) => ({
      key: e.id, on: e.occurred_on,
      what: e.progress_label ?? e.kind_label,
      // Only a submittal carries a head count; an interview step is the seat itself.
      detail: [e.kind === 'submittal' ? `${e.candidates} candidate${e.candidates === 1 ? '' : 's'}` : null, e.note]
        .filter(Boolean).join(' · '),
      by: e.logged_by_name,
      // 2026-12-10: WHEN it was entered, to the minute - `on` is the day
      // the step happened (a scheduled interview's day may be ahead).
      at: e.created_at as string | null,
    }));
  if (p.outcome !== 'open' && p.decided_at) {
    steps.push({
      key: 'decision', on: p.decided_at,
      what: p.outcome === 'won' ? 'Won' : 'Lost',
      detail: p.outcome === 'won'
        ? (p.start_date ? `starts ${shortDate(p.start_date)}` : '')
        : [p.loss_reason_label, p.outcome_reason].filter(Boolean).join(' — '),
      by: p.decided_by_name,
      at: p.decided_at,
    });
  }
  return steps;
};

const SeatTable = ({ seats, permanent = false, canAct, manager, busyId, onWon, onLost, onReopen, testid,
  events = [], canLog = false, onUpdate }: {
  seats: StaffingPosition[];
  /** This role's submittal/interview log (0114) — each position's history. */
  events?: StaffingRoleEvent[];
  /** May update a position's interview status (owner, manager, or a recruiter on the role). */
  canLog?: boolean;
  onUpdate?: (p: StaffingPosition) => void;
  /** The role is Full-Time — a placement has a start and no end. */
  permanent?: boolean;
  canAct: boolean;
  manager: boolean;
  busyId: string | null;
  onWon: (p: StaffingPosition) => void;
  onLost: (p: StaffingPosition) => void;
  onReopen: (p: StaffingPosition) => void;
  /** One board per role now, so the handle has to name which one. */
  testid: string;
}) => {
  const [openSeat, setOpenSeat] = useState<string | null>(null);
  // A roll-off or feedback-stall alert outlines the positions it names.
  const focus = useAlertFocus();
  const seatFocus = focus && (focus.kind === 'rolloff' || focus.kind === 'feedback_stall') ? focus : null;
  return (
  <table className="w-full text-sm" data-testid={testid}>
    <thead><tr className="text-left text-xs uppercase text-muted-foreground">
      <th className="w-6 py-1.5" aria-label="History" />
      <th className="w-8 py-1.5 font-medium">#</th>
      <th className="py-1.5 font-medium">Interview status</th>
      <th className="py-1.5 font-medium">Closed on</th><th className="py-1.5 font-medium">Start → end</th>
      <th className="py-1.5 font-medium">Note</th>
      <th className="py-1.5 font-medium">Outcome</th><th className="w-16" />
    </tr></thead>
    <tbody>
      {seats.map((p) => {
        const expanded = openSeat === p.id;
        const history = expanded ? seatHistory(p, events) : [];
        const alerted = !!seatFocus && seatFocus.positionIds.has(p.id);
        return (
        <Fragment key={p.id}>
        <tr className={cn('border-t border-border/60', alerted && FOCUS_RING)} data-testid={`position-row-${p.seq}`}
          data-alert-focus={alerted ? 'true' : undefined}>
          <td className="py-2">
            <button type="button" onClick={() => setOpenSeat(expanded ? null : p.id)} aria-expanded={expanded}
              aria-label={`${expanded ? 'Hide' : 'Show'} the history of position ${positionNo(p)}`}
              title="Everything that happened on this position" data-testid={`position-history-toggle-${p.seq}`}
              className="text-muted-foreground hover:text-foreground">
              {expanded ? <ChevronDown className="h-4 w-4" /> : <ChevronRight className="h-4 w-4" />}
            </button>
          </td>
          <td className="py-2">{positionNo(p)}</td>
          <td className="py-2" data-testid={`position-status-${p.seq}`}>
            {/* A decided seat names its result beside the last step, so a won
                seat never reads "Not started". */}
            {(() => {
              const decided = p.outcome === 'won' || p.outcome === 'lost';
              const result = decided && (
                <span className={p.outcome === 'won'
                  ? 'font-medium text-emerald-700 dark:text-emerald-300'
                  : 'font-medium text-red-700 dark:text-red-300'}>
                  {' - '}{p.outcome === 'won' ? 'Won' : 'Lost'}
                </span>
              );
              const stall = alerted && seatFocus.kind === 'feedback_stall' && (
                <span className="mt-1 block" data-testid={`position-alert-chip-${p.seq}`}>
                  <Pill tone="red">{waitingLabel(seatFocus.days)}</Pill>
                </span>
              );
              if (p.progress) {
                return (
                  <span>
                    <span className="font-medium text-foreground">{p.progress.label}</span>{result}
                    <span className="block text-xs text-muted-foreground">{shortDate(p.progress.occurred_on)}</span>
                    {stall}
                  </span>
                );
              }
              if (stall) {
                return <span><span className="text-muted-foreground">Not started</span>{stall}</span>;
              }
              return decided
                ? <span><span className="text-muted-foreground">No interview steps logged</span>{result}</span>
                : <span className="text-muted-foreground">Not started</span>;
            })()}
          </td>
          <td className="py-2">{p.decided_at ? shortDate(p.decided_at) : '—'}</td>
          <td className="whitespace-nowrap py-2" data-testid={`position-dates-${p.seq}`}>
            {placementDates(p, permanent)}
            {alerted && seatFocus.kind === 'rolloff' && p.end_date && (
              <span className="ml-2" data-testid={`position-alert-chip-${p.seq}`}>
                <Pill tone="amber">{endsInLabel(p.end_date)}</Pill>
              </span>
            )}
          </td>
          <td className="py-2 text-muted-foreground" data-testid={`position-note-${p.seq}`}>
            {p.outcome === 'open' ? 'Still open' : (
              <>
                {/* A lost seat leads with its countable reason (0113), then
                    the note; then WHO marked it — from the position's
                    decided_by, never typed text. */}
                {p.outcome === 'lost' && p.loss_reason_label ? (
                  <>
                    <span className="font-medium text-foreground">{p.loss_reason_label}</span>
                    {p.outcome_reason && <> — {p.outcome_reason}</>}
                  </>
                ) : (p.outcome_reason ?? (p.outcome === 'won' ? 'Won' : 'Lost'))}
                {p.decided_by_name && (
                  <span className="block text-xs">by <span className="text-foreground">{p.decided_by_name}</span></span>
                )}
              </>
            )}
          </td>
          <td className="py-2">
            {p.outcome === 'won' && <Pill tone="green">Won</Pill>}
            {p.outcome === 'lost' && <Pill tone="red">Lost</Pill>}
            {p.outcome === 'open' && (canAct ? (
              <span className="inline-flex items-center gap-1.5">
                {/* Update status sits beside Won / Lost, larger (2026-12-10). */}
                {canLog && onUpdate && (
                  <button onClick={() => onUpdate(p)} title="Update status"
                    aria-label={`Update the status of position ${positionNo(p)}`}
                    data-testid={`position-update-${p.seq}`}
                    className="mr-1 inline-flex h-8 w-8 items-center justify-center rounded-md border border-border text-primary hover:bg-primary/10">
                    <ClipboardEdit className="h-5 w-5" />
                  </button>
                )}
                <button disabled={busyId === p.id} onClick={() => onWon(p)}
                  className="rounded-md border border-emerald-500/40 bg-emerald-500/10 px-2 py-0.5 text-xs font-medium text-emerald-700 hover:bg-emerald-500/20 disabled:opacity-50 dark:text-emerald-300">Won</button>
                <button disabled={busyId === p.id} onClick={() => onLost(p)}
                  className="rounded-md border border-red-500/40 bg-red-500/10 px-2 py-0.5 text-xs font-medium text-red-700 hover:bg-red-500/20 disabled:opacity-50 dark:text-red-300">Lost</button>
              </span>
            ) : (
              <span className="inline-flex items-center gap-1.5">
                {canLog && onUpdate && (
                  <button onClick={() => onUpdate(p)} title="Update status"
                    aria-label={`Update the status of position ${positionNo(p)}`}
                    data-testid={`position-update-${p.seq}`}
                    className="mr-1 inline-flex h-8 w-8 items-center justify-center rounded-md border border-border text-primary hover:bg-primary/10">
                    <ClipboardEdit className="h-5 w-5" />
                  </button>
                )}
                <Pill tone="blue">Open</Pill>
              </span>
            ))}
          </td>
          <td className="py-2 text-right">
            <span className="inline-flex items-center gap-2">
              {p.outcome !== 'open' && (p.outcome === 'won' ? manager : canAct) && (
                <button onClick={() => onReopen(p)} title="Reopen this position" aria-label={`Reopen position ${positionNo(p)}`}
                  className="text-muted-foreground hover:text-foreground"><RotateCcw className="h-3.5 w-3.5" /></button>
              )}
            </span>
          </td>
        </tr>
        {expanded && (
          <tr className="bg-muted/30" data-testid={`position-history-${p.seq}`}>
            <td />
            <td colSpan={7} className="px-2 py-2">
              {history.length === 0 ? (
                <p className="text-xs text-muted-foreground">Nothing has happened on this position yet.</p>
              ) : (
                <ol className="space-y-1.5 border-l border-border pl-3">
                  {history.map((h) => (
                    <li key={h.key} className="text-sm">
                      <span className="tabular-nums text-muted-foreground">{shortDate(h.on)}</span>
                      {' · '}<span className="font-medium text-foreground">{h.what}</span>
                      {h.detail && <span className="text-muted-foreground"> · {h.detail}</span>}
                      {h.by && <span className="text-xs text-muted-foreground"> · by {h.by}</span>}
                      {h.at && <span className="text-xs text-muted-foreground" data-testid="position-history-at"> · logged {formatDateShort(h.at)}, {formatTime(h.at)}</span>}
                    </li>
                  ))}
                </ol>
              )}
            </td>
          </tr>
        )}
        </Fragment>
        );
      })}
      {!seats.length && (
        <tr><td colSpan={8} className="py-3 text-sm text-muted-foreground">
          No positions on this requirement — add seats with Reopen.
        </td></tr>
      )}
    </tbody>
  </table>
  );
};

/** What a role IS: its stage and type, its seat counts, dates and place, its
 *  skills, and who is working it — the header of the role's own card. */
const RoleDetails = ({ role, canAct }: { role: StaffingRole; canAct: boolean }) => {
  const skills = (role.skills ?? '').split(',').map((x) => x.trim()).filter(Boolean);
  const team = role.assignees ?? [];
  return (
    <>
      <div className="mt-1 flex flex-wrap items-center gap-1.5">
        <StagePill stage={role.stage} label={STAGE_STEPS.find((s) => s.key === role.stage)?.label ?? role.stage} />
        <Pill>{STAFFING_TYPE_LABEL[role.staffing_type] ?? role.staffing_type}</Pill>
        <span className="text-xs tabular-nums text-muted-foreground">
          <span className="font-semibold text-emerald-700 dark:text-emerald-400">{role.positions.won} won</span>
          {' · '}<span className="font-semibold text-red-700 dark:text-red-400">{role.positions.lost} lost</span>
          {' · '}<span className={cn(role.positions.open > 0 && 'font-semibold text-foreground')}>{role.positions.open} open</span>
        </span>
      </div>
      <div className="mt-1 flex flex-wrap gap-x-3 gap-y-1 text-xs text-muted-foreground">
        <span>
          {role.start_date ? shortDate(role.start_date) : 'No start date'}
          {role.duration_months ? ` · ${role.duration_months} mo` : ''}
        </span>
        {role.work_mode && <span>{WORK_MODES.find((w) => w.value === role.work_mode)?.label ?? role.work_mode}</span>}
        {role.location && <span>{role.location}</span>}
      </div>
      {skills.length > 0 && (
        <div className="mt-1.5 flex flex-wrap gap-1.5">{skills.map((sk) => <Pill key={sk}>{sk}</Pill>)}</div>
      )}
      {/* Who is working this ROLE (0105) — several people is the normal
          case, not an error. Nobody assigned is a real state (every role
          starts there) and says so rather than rendering an empty row. */}
      <div className="mt-1.5 flex flex-wrap items-center gap-1.5" data-testid={`role-team-${role.seq}`}>
        <span className="text-xs text-muted-foreground">Working this requirement:</span>
        {team.length === 0 ? (
          <span className="text-xs text-muted-foreground">
            nobody yet{canAct ? ' — use Team to put recruiters on it' : ''}
          </span>
        ) : (
          team.map((a) => (
            <Pill key={a.user_id}>{a.name ?? 'Unknown user'}</Pill>
          ))
        )}
        {/* The day the first recruiter was put on the role (0113) — the
            handoff from sales to recruiting. */}
        <span className="text-xs text-muted-foreground" data-testid={`role-handoff-${role.seq}`}>
          · {role.handoff_on ? `Handed to recruiting ${shortDate(role.handoff_on)}` : 'Not handed to recruiting yet'}
        </span>
      </div>
    </>
  );
};

/** Edit role · Team · Delete role — the role's own actions, wherever its details are shown. */
const RoleActions = ({ role, onlyRole, onEdit, onTeam, onRemove }: {
  role: StaffingRole; onlyRole: boolean; onEdit: () => void; onTeam: () => void; onRemove?: () => void;
}) => {
  const team = role.assignees ?? [];
  const decided = role.positions.won > 0 || role.positions.lost > 0;
  // Why a role may not be deleted, in the SERVER's own words, so the screen
  // and the refusal it would get cannot say different things.
  const blockedWhy = decided
    ? 'Positions on this requirement are already won or lost. Close the requirement instead — deleting it would erase placements that count on the leaderboard.'
    : onlyRole
      ? 'An opportunity needs at least one requirement. Delete the opportunity itself if the whole engagement is gone.'
      : null;
  const chip = 'inline-flex items-center gap-1.5 rounded-lg border border-border bg-card px-2.5 py-1 text-xs hover:bg-accent disabled:cursor-not-allowed disabled:opacity-50';
  return (
    <>
      <button type="button" onClick={onEdit} className={chip} title={`Edit ${role.title} — its type, rates, dates and skills`}>
        <Pencil className="h-3.5 w-3.5" /> Edit requirement
      </button>
      {/* Never disabled: a role with nobody on it is exactly the role that
          needs this button. */}
      <button type="button" onClick={onTeam} className={chip} title={`Set who is working ${role.title}`}>
        <Users className="h-3.5 w-3.5" /> Team{team.length > 0 ? ` (${team.length})` : ''}
      </button>
      {onRemove && (
        // The title sits on a WRAPPER as well: a disabled button takes no
        // pointer events in several browsers, so its reason would be unreadable.
        <span title={blockedWhy ?? `Delete ${role.title}`}>
          <button type="button" onClick={onRemove} disabled={!!blockedWhy}
            title={blockedWhy ?? `Delete ${role.title}`} className={chip}>
            <Trash2 className="h-3.5 w-3.5" /> Delete requirement
          </button>
        </span>
      )}
    </>
  );
};

/**
 * ONE role of the engagement: what it is, where it is, what it earns, and the
 * seats it is made of. This is the unit of work — everything inside it is the
 * role's own, never the requirement's. Every role gets its own card, a
 * requirement's only role included.
 */
const RolePanel = ({
  requirementId, role, seats, events, canAct, canLog, manager, busyId, onlyRole, working, onWon, onLost, onReopen, onEdit, onRemove,
  onTeam, onChanged, onUpdatePosition,
}: {
  requirementId: string;
  role: StaffingRole;
  seats: StaffingPosition[];
  /** This role's submittals and interviews, newest first (0113). */
  events: StaffingRoleEvent[];
  canAct: boolean;
  /** May log submittals/interviews here — the requirement's owner, a
   *  staffing manager, or a recruiter assigned to THIS role (mirrors the
   *  server's check). */
  canLog: boolean;
  manager: boolean;
  busyId: string | null;
  /** The engagement's single role — it may not be deleted (the server refuses
   *  the last one), and it alone can share the requirement's own figures. */
  onlyRole: boolean;
  /** The working behind the profit card, when the caller has established it
   *  describes THIS role (see `pricedAlike`); null drops the (i). */
  working?: StaffingMoneyWorking | null;
  onWon: (p: StaffingPosition) => void;
  onLost: (p: StaffingPosition) => void;
  onReopen: (p: StaffingPosition) => void;
  onEdit: () => void;
  onRemove: () => void;
  onTeam: () => void;
  onChanged: () => void;
  /** Update one position's interview status (0114). */
  onUpdatePosition: (p: StaffingPosition) => void;
}) => {
  // A role-aging alert outlines the whole role (alertFocus).
  const focus = useAlertFocus();
  const aging = focus?.kind === 'role_aging' && focus.roleId === role.id;
  return (
    <section className={cn('rounded-xl border border-border bg-card p-4', aging && FOCUS_RING)}
      data-testid={`role-${role.seq}`} data-alert-focus={aging ? 'true' : undefined}>
      <div className="flex flex-wrap items-start gap-3">
        <span className="flex h-7 w-7 shrink-0 items-center justify-center rounded-lg bg-primary/10 text-xs font-bold text-primary">
          {role.seq}
        </span>
        <div className="min-w-0 flex-1">
          <h3 className="text-sm font-semibold text-foreground">
            {role.title} — {role.positions.total} position{role.positions.total === 1 ? '' : 's'}
            {aging && (
              <span className="ml-2 align-middle" data-testid={`role-alert-chip-${role.seq}`}>
                <Pill tone="amber">{noSubmittalsLabel(focus.days)}</Pill>
              </span>
            )}
          </h3>
          <RoleDetails role={role} canAct={canAct} />
        </div>
        {canAct && (
          <div className="flex flex-wrap gap-2">
            <RoleActions role={role} onlyRole={onlyRole} onEdit={onEdit} onTeam={onTeam} onRemove={onRemove} />
          </div>
        )}
      </div>

      <div className={cn('mt-3 grid grid-cols-2 gap-3', hasWeeklyCard(role.staffing_type) ? 'lg:grid-cols-4' : 'lg:grid-cols-3')}
        data-testid={`role-cards-${role.seq}`}>
        <RateCards row={role} working={working} />
      </div>
      {!role.has_rates && (
        <p className="mt-3 rounded-lg border border-amber-500/40 bg-amber-500/10 px-3 py-2 text-sm text-amber-800 dark:text-amber-300"
          data-testid={`role-no-rates-${role.seq}`}>
          No rates on this requirement yet — {canAct ? 'use Edit requirement to add them' : 'the owner can add them'}, so its profit is
          counted nowhere: not on Today, not on the account, not on the hiring manager.
        </p>
      )}

      <div className="mt-3 border-t border-border/60 pt-3">
        <RoleStage requirementId={requirementId} role={role} seats={seats} canAct={canAct} onChanged={onChanged} />
      </div>

      <div className="mt-3 border-t border-border/60 pt-3">
        <h4 className="mb-1 inline-flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wide text-muted-foreground">
          <ListChecks className="h-3.5 w-3.5" /> Positions
        </h4>
        <SeatTable seats={seats} permanent={role.staffing_type === 'full_time'} canAct={canAct} manager={manager} busyId={busyId}
          onWon={onWon} onLost={onLost} onReopen={onReopen} testid={`positions-board-${role.seq}`}
          events={events} canLog={canLog} onUpdate={onUpdatePosition} />
      </div>
    </section>
  );
};

/**
 * Add a role to an engagement, or edit one.
 *
 * One dialog for both, because they collect the same thing (rule 12) — the
 * only difference is that seats are fixed after creation: the API refuses a
 * position count on an edit, so a role that needs another seat gets it through
 * Reopen, where won and lost seats are never rewritten.
 *
 * The rate boxes are the shared `RateFields` driven by the selected type, so
 * this form cannot drift from the requirement and lead forms about which rates
 * a type uses — and no figure here is computed in the browser: the live profit
 * comes from the server's preview endpoint.
 *
 * It belongs beside the other Staffing dialogs in StaffingForms.tsx; it is
 * here only because that file was being edited elsewhere when this landed.
 */
const RoleDialog = ({ open, onClose, requirementId, role, onSaved }: {
  open: boolean; onClose: () => void; requirementId: string; role?: StaffingRole | null; onSaved: () => void;
}) => {
  const editing = !!role;
  const uid = useId();
  const fid = (name: string) => `role-${uid.replace(/[^\w-]/g, '')}-${name}`;
  const [title, setTitle] = useState('');
  const [stype, setStype] = useState('');
  const [positions, setPositions] = useState('1');
  const [start, setStart] = useState('');
  const [months, setMonths] = useState('');
  const [mode, setMode] = useState('');
  const [location, setLocation] = useState('');
  const [skills, setSkills] = useState('');
  const [desc, setDesc] = useState('');
  const [money, setMoney] = useState<MoneyValues>({});
  const [busy, setBusy] = useState(false);
  const guard = useFieldGuard<'title' | 'type' | 'positions' | 'months' | MoneyKey>();
  const preview = useMoneyPreview(
    [{ staffing_type: stype, positions: Number(positions) || 1, duration_months: Number(months) || null, ...moneyPayload(stype, money) }],
    open && !!stype,
  );

  useEffect(() => {
    if (!open) return;
    setTitle(role?.title ?? '');
    setStype(role?.staffing_type ?? '');
    setPositions(role ? String(role.positions.total) : '1');
    setStart(role?.start_date ?? '');
    setMonths(role?.duration_months ? String(role.duration_months) : '');
    setMode(role?.work_mode ?? '');
    setLocation(role?.location ?? '');
    setSkills(role?.skills ?? '');
    setDesc(role?.description ?? '');
    setMoney(moneyValuesFrom(role));
    guard.clear();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, role]);

  const submit = async () => {
    if (!title.trim()) return guard.block('title', 'Name the requirement — "QA Engineer", not "Requirement 2".');
    if (!stype) return guard.block('type', 'Pick the type — it decides which rates this requirement is priced on.');
    const n = Number(positions);
    if (!editing && (!Number.isInteger(n) || n < 1 || n > 100)) {
      return guard.block('positions', 'Positions must be a whole number between 1 and 100.');
    }
    const m = months.trim() ? Number(months) : null;
    if (m !== null && (!Number.isInteger(m) || m < 1 || m > 120)) return guard.block('months', 'Duration must be 1–120 months.');
    const invalid = firstInvalid(stype, money);
    if (invalid) return guard.block(invalid.key, `${invalid.label} must be a number of 0 or more.`);
    const missing = firstMissing(stype, money);
    if (missing) {
      return guard.block(missing.key, `Enter the ${missing.label.replace(/ \(.*\)/, '').toLowerCase()} — it is how this requirement's profit is worked out.`);
    }
    guard.clear();
    setBusy(true);
    const body = {
      title: title.trim(), staffing_type: stype, start_date: start || null, duration_months: m,
      skills: skills.trim() || null, work_mode: mode || null, location: location.trim() || null,
      description: desc.trim() || null, ...moneyPayload(stype, money),
    };
    try {
      if (editing) await Staffing.updateRole(requirementId, role!.id, body);
      else await Staffing.addRole(requirementId, { ...body, positions: n });
      toast.success(editing ? `${title.trim()} updated` : `${title.trim()} added — ${n} position${n === 1 ? '' : 's'}`);
      onSaved();
      onClose();
    } catch (err) {
      toast.error(formatApiError(err, editing ? 'Could not save the requirement' : 'Could not add the requirement'));
    } finally { setBusy(false); }
  };

  return (
    <Dialog open={open} onOpenChange={(o) => { if (!o && !busy) onClose(); }}>
      <DialogContent className="max-h-[88vh] max-w-2xl overflow-y-auto">
        <DialogHeader>
          <DialogTitle>{editing ? `Edit ${role?.title}` : 'Add a requirement'}</DialogTitle>
          <DialogDescription>
            {editing
              ? 'A requirement carries its own stage, type and rates. Positions are added with Reopen, so won and lost ones are never rewritten.'
              : 'One engagement can need several requirements — a QA does not cost what a program manager costs, so each is typed, priced and moved on its own.'}
          </DialogDescription>
        </DialogHeader>
        <div className="space-y-3">
          <div className="grid grid-cols-6 gap-3">
            <div className="col-span-3">
              <label className={LABEL_CLS} htmlFor={fid('title')}>Requirement *</label>
              <input id={fid('title')} value={title} onChange={(e) => setTitle(e.target.value)} {...guard.mark('title')}
                placeholder="e.g. QA Engineer" className={cn(INPUT_CLS, guard.bad('title'))} />
              <FieldError guard={guard} field="title" />
            </div>
            <div className="col-span-2">
              <label className={LABEL_CLS} htmlFor={fid('type')}>Type *</label>
              <select id={fid('type')} value={stype} onChange={(e) => { setStype(e.target.value); setMoney({}); }}
                {...guard.mark('type')} className={cn(INPUT_CLS, guard.bad('type'))}>
                <option value="">Select…</option>
                {STAFFING_TYPES.map((t) => <option key={t.value} value={t.value}>{t.label}</option>)}
              </select>
              <FieldError guard={guard} field="type" />
            </div>
            <div>
              <label className={LABEL_CLS} htmlFor={fid('positions')}>Positions *</label>
              <input id={fid('positions')} type="number" min={1} max={100} value={positions} disabled={editing}
                onChange={(e) => setPositions(e.target.value)} {...guard.mark('positions')}
                className={cn(INPUT_CLS, guard.bad('positions'))} />
              <FieldError guard={guard} field="positions" />
            </div>
          </div>
          <div className="grid grid-cols-3 gap-3">
            <div>
              <label className={LABEL_CLS} htmlFor={fid('start')}>Start</label>
              <input id={fid('start')} type="date" value={start} onChange={(e) => setStart(e.target.value)} className={INPUT_CLS} />
            </div>
            <div>
              <label className={LABEL_CLS} htmlFor={fid('months')}>Duration (months)</label>
              <input id={fid('months')} type="number" min={1} max={120} value={months} onChange={(e) => setMonths(e.target.value)}
                {...guard.mark('months')} placeholder="e.g. 12" className={cn(INPUT_CLS, guard.bad('months'))} />
              <FieldError guard={guard} field="months" />
            </div>
            <div>
              <label className={LABEL_CLS} htmlFor={fid('mode')}>Work mode</label>
              <select id={fid('mode')} value={mode} onChange={(e) => setMode(e.target.value)} className={INPUT_CLS}>
                <option value="">—</option>
                {WORK_MODES.map((t) => <option key={t.value} value={t.value}>{t.label}</option>)}
              </select>
            </div>
          </div>
          <div className="grid grid-cols-2 gap-3">
            <div>
              <label className={LABEL_CLS} htmlFor={fid('location')}>Location</label>
              <input id={fid('location')} value={location} onChange={(e) => setLocation(e.target.value)}
                placeholder="e.g. Dallas, TX" className={INPUT_CLS} />
            </div>
            <div>
              <label className={LABEL_CLS} htmlFor={fid('skills')}>Skills (comma separated)</label>
              <input id={fid('skills')} value={skills} onChange={(e) => setSkills(e.target.value)}
                placeholder="e.g. Selenium, SQL" className={INPUT_CLS} />
            </div>
          </div>
          <div className="rounded-lg border border-emerald-500/40 bg-emerald-500/5 p-3" data-testid="role-rates">
            <p className="mb-2 text-xs font-semibold uppercase tracking-wide text-muted-foreground">Rates</p>
            <RateFields type={stype} values={money} onChange={(k, v) => setMoney((x) => ({ ...x, [k]: v }))}
              preview={preview?.rows[0]} fieldProps={(k) => ({ ...guard.mark(k), className: cn(INPUT_CLS, guard.bad(k)) })}
              note={stype === 'sow_package'
                ? 'An SOW is one price for the whole piece of work; set the duration to see its profit per month.'
                : preview?.rows[0]?.monthly_profit != null
                  ? `Est. monthly profit ${fmtMoney(preview.rows[0].monthly_profit)} if all ${positions || 1} position${positions === '1' ? '' : 's'} on this requirement are filled.`
                  : stype === 'full_time' ? 'The fee is earned once per hire.' : undefined} />
            {(['bill_rate', 'pay_rate', 'vms_fee_pct', 'salary', 'fee_pct', 'project_value', 'project_cost'] as MoneyKey[]).map((k) => (
              <FieldError key={k} guard={guard} field={k} />
            ))}
          </div>
          <div>
            <label className={LABEL_CLS} htmlFor={fid('desc')}>Notes</label>
            <textarea id={fid('desc')} value={desc} onChange={(e) => setDesc(e.target.value)} rows={2}
              className={`${INPUT_CLS} resize-none`} />
          </div>
        </div>
        {/* The submit never disables itself for an empty field — the click
            lands and `guard.block` answers it, naming and highlighting the
            field. `busy` is double-submit protection, nothing else. */}
        <div className="flex justify-end gap-2 pt-1">
          <button type="button" onClick={onClose} disabled={busy}
            className="rounded-lg border border-border bg-card px-3.5 py-1.5 text-sm hover:bg-accent disabled:opacity-50">
            Cancel
          </button>
          <button type="button" onClick={submit} disabled={busy}
            className="inline-flex items-center gap-1.5 rounded-lg gradient-primary px-3.5 py-1.5 text-sm font-medium text-primary-foreground disabled:opacity-50">
            {busy && <Loader2 className="h-3.5 w-3.5 animate-spin" />}{editing ? 'Save requirement' : 'Add requirement'}
          </button>
        </div>
      </DialogContent>
    </Dialog>
  );
};

// ─── Detail (5b) ─────────────────────────────────────────────────────────────

/** A record's name: a link when the viewer may open that page, plain text
 *  otherwise - a link they cannot follow lands on a refusal. */
const RecordLink = ({ to, role, children }: { to: string; role?: string | null; children: ReactNode }) =>
  staffingCanAccess(to.split('?')[0], role)
    ? <Link to={to} className="text-primary hover:underline">{children}</Link>
    : <span className="text-foreground" data-testid="record-name-plain">{children}</span>;

const RequirementDetail = ({ id, onBack }: { id: string; onBack: () => void }) => {
  const [k, setK] = useState(0);
  const state = useRemoteData(['staffing', 'requirement', id, k], () => Staffing.getRequirement(id), { isEmpty: () => false });
  return (
    <div className="space-y-4">
      <Crumbs section="Opportunities" current={state.status === 'ok' ? `${state.data.title} · ${state.data.short_id}` : '…'} onBack={onBack} />
      <RemoteBoundary state={state}>
        {(req) => <RequirementBody req={req} refreshKey={k} reload={() => setK((x) => x + 1)} />}
      </RemoteBoundary>
    </div>
  );
};

const RequirementBody = ({ req, reload, refreshKey }: { req: StaffingRequirement; reload: () => void; refreshKey: number }) => {
  const { user } = useAuth();
  const manager = isStaffingManager(user?.role);
  const canAct = manager || req.owner_user_id === user?.id;
  const [edit, setEdit] = useState(false);
  const [reopenReq, setReopenReq] = useState(false);
  const [logOpen, setLogOpen] = useState(false);
  // The seat being closed Won or Lost (0113 — both go through a dialog now:
  // a win carries its placement dates, a loss a countable reason).
  const [decide, setDecide] = useState<{ pos: StaffingPosition; outcome: 'won' | 'lost'; role: StaffingRole | null } | null>(null);
  const [undo, setUndo] = useState<StaffingPosition | null>(null);
  // Submittal / interview logging (0113): which role, which form.
  const [eventFor, setEventFor] = useState<{ role: StaffingRole; mode: RoleEventMode; position?: StaffingPosition } | null>(null);
  const busyId = decide?.pos.id ?? null;
  const roleEvents = req.role_events ?? [];
  // Who may log on a role — mirrors the server: the requirement's owner, a
  // staffing manager (both already `canAct`), or a recruiter on THAT role.
  const canLogOn = (role: StaffingRole) =>
    canAct || (!!user?.id && (role.assignees ?? []).some((a) => a.user_id === user.id));
  // `null` = closed, `{ role: null }` = adding, `{ role }` = editing that one.
  const [roleForm, setRoleForm] = useState<{ role: StaffingRole | null } | null>(null);
  const [removing, setRemoving] = useState<StaffingRole | null>(null);
  // 2026-12-11: opened from a "Needs your attention" alert - outline the
  // role / positions it is about and scroll to them. The outline stays until
  // the next click anywhere, so it is not lost while the user reads.
  const [params] = useSearchParams();
  const focus = readAlertFocus(params);
  const focusKey = params.get('focus') && `${params.get('focus')}|${params.get('role')}|${params.get('positions')}`;
  const [focusOn, setFocusOn] = useState(true);
  useEffect(() => {
    if (!focusKey) return;
    setFocusOn(true);
    const t = window.setTimeout(() => {
      document.querySelector('[data-alert-focus="true"]')?.scrollIntoView({ block: 'center', behavior: 'smooth' });
    }, 150);
    let off = 0;
    const clear = () => setFocusOn(false);
    // Armed a beat later, so the click that opened the page does not clear it.
    off = window.setTimeout(() => document.addEventListener('mousedown', clear, { once: true }), 400);
    return () => { window.clearTimeout(t); window.clearTimeout(off); document.removeEventListener('mousedown', clear); };
  }, [focusKey]);
  const activeFocus = focusOn ? focus : null;
  //: The role whose team is being set (0105). Null = closed.
  const [teamFor, setTeamFor] = useState<StaffingRole | null>(null);
  const positions = req.positions ?? [];
  const roles = req.roles ?? [];
  // A role names its seats by id (`position_ids`) within the requirement-wide
  // array, so the seats are looked up rather than re-filtered — and a seat
  // that belongs to no role still shows up below instead of disappearing.
  const seatById = new Map(positions.map((p) => [p.id, p]));
  const seatsOf = (role: StaffingRole): StaffingPosition[] =>
    role.position_ids.map((pid) => seatById.get(pid)).filter((p): p is StaffingPosition => !!p);
  const claimed = new Set(roles.flatMap((r) => r.position_ids));
  const unattached = positions.filter((p) => !claimed.has(p.id));
  // Added positions land on the LAST role (staffing_service.add_positions —
  // "once the UI can name a role this takes it explicitly"), which is a guess
  // worth saying out loud once an engagement has more than one.
  const lastRole = roles.length ? roles[roles.length - 1] : null;
  // refreshKey is in the key so every won / lost / reopen on this page re-reads
  // the lead's requirements — without it the "Lead total" kept its first copy.
  const siblings = useRemoteData(['staffing', 'siblings', req.lead_id ?? 'none', req.id, refreshKey],
    () => (req.lead_id ? Staffing.requirements({ lead_id: req.lead_id, page_size: 50, sort: 'created', order: 'asc' })
      : Promise.resolve({ items: [], total: 0, page: 1, page_size: 50 })), { isEmpty: () => false });
  const sib = siblings.status === 'ok' ? siblings.data.items : [];
  const others = sib.filter((r) => r.id !== req.id);
  const leadTotal = sib.reduce((a, r) => ({ p: a.p + r.positions_total, w: a.w + r.positions_won, l: a.l + r.positions_lost }), { p: 0, w: 0, l: 0 });
  const btn = 'inline-flex items-center gap-1.5 rounded-lg border border-border bg-card px-3 py-1.5 text-sm hover:bg-accent';

  return (
    <AlertFocusContext.Provider value={activeFocus}>
      <div className="flex flex-wrap items-start gap-4 rounded-xl border border-border bg-card p-4">
        <span className="flex h-10 w-10 shrink-0 items-center justify-center rounded-lg gradient-primary text-base font-bold text-primary-foreground">
          {req.title.slice(0, 1).toUpperCase()}
        </span>
        <div className="min-w-0 flex-1">
          <h1 className="text-lg font-semibold">
            {req.title}
            {' — '}
            {roles.length ? `${roles.length} requirement${roles.length === 1 ? '' : 's'} · ` : ''}
            {req.positions_total} position{req.positions_total === 1 ? '' : 's'}
          </h1>
          <div className="mt-0.5 flex flex-wrap gap-x-3 gap-y-1">
            {/* A name is a link only when the viewer may open that page -
                the SAME rule the menu and the route guard use
                (staffingCanAccess). A recruiter sees plain names: Accounts,
                Contacts and Leads are not part of their product (2026-12-11). */}
            <MetaItem label="Account">
              <RecordLink to={`/accounts?account_id=${req.account_id}`} role={user?.role}>{req.account_name}</RecordLink>
            </MetaItem>
            <MetaItem label="Hiring manager">
              {req.hiring_manager_contact_id ? (
                <RecordLink to={`/contacts?contact_id=${req.hiring_manager_contact_id}`} role={user?.role}>{req.hiring_manager_name}</RecordLink>
              ) : '—'}
            </MetaItem>
            {req.lead_id && (
              <MetaItem label="From lead">
                <RecordLink to={`/leads?lead_id=${req.lead_id}`} role={user?.role}>{req.lead_subject}</RecordLink>
              </MetaItem>
            )}
            <MetaItem label="Owner">{req.owner_name ?? '—'}</MetaItem>
          </div>
          <div className="mt-2 flex flex-wrap items-center gap-1.5">
            <ReqPill status={req.status} />
            {/* The requirement's stage is a SUMMARY of its roles' — the least
                advanced one still being worked — so it is shown, never set.
                Work moves on a role's own stepper below. */}
            {req.status === 'open' && (
              <span title="The least advanced requirement still being worked — move a requirement below to change it">
                <StagePill stage={req.stage} label={req.stage_label} />
              </span>
            )}
          </div>
        </div>
        <div className="flex flex-wrap gap-2">
          {/* Edit is the ENGAGEMENT's form — title, hiring manager, dates. A
              role's own type and rates are edited on the role, so the title
              says so rather than letting a rate typed here look applied. */}
          {canAct && (
            <button onClick={() => setEdit(true)} className={btn}
              title="Edit the engagement — a requirement's own type and rates are edited on that requirement">
              <Pencil className="h-3.5 w-3.5" /> Edit
            </button>
          )}
          <button onClick={() => setLogOpen(true)} className={btn}><Phone className="h-3.5 w-3.5" /> Log activity</button>
          {canAct && (
            <button onClick={() => setReopenReq(true)} className={btn}
              title={roles.length > 1 && lastRole ? `Adds positions to the last requirement — ${lastRole.title}` : undefined}>
              <RotateCcw className="h-3.5 w-3.5" /> Reopen
            </button>
          )}
          {canAct && (
            <button onClick={() => setRoleForm({ role: null })}
              className="inline-flex items-center gap-1.5 rounded-lg gradient-primary px-3 py-1.5 text-sm font-medium text-primary-foreground shadow-glow">
              <Plus className="h-3.5 w-3.5" /> Add requirement
            </button>
          )}
        </div>
      </div>

      <div className="grid grid-cols-2 gap-3 lg:grid-cols-3" data-testid="requirement-cards">
        <MetricCard icon={Users} tone="primary" label="Positions" value={req.positions_total}
          sublabel={`${req.positions_won} won · ${req.positions_lost} lost · ${req.positions_open} open`} />
        <MetricCard icon={Layers} tone="info" label="Requirements" value={roles.length || '—'}
          sublabel={roles.length ? 'each with its own stage and rates' : 'none recorded on this opportunity'} />
        <MetricCard icon={CalendarDays} tone="info" label="Start · duration"
          value={`${req.start_date ? shortDate(req.start_date) : '—'}${req.duration_months ? ` · ${req.duration_months} mo` : ''}`}
          sublabel="the engagement's own dates — a requirement may differ" />
      </div>

      {/* The roles. Money, stage and seats all live inside one of these, never
          at requirement level, because they can differ per role. */}
      <div className="space-y-3" data-testid="roles">
        {roles.map((role) => (
          <RolePanel key={role.id} requirementId={req.id} role={role} seats={seatsOf(role)}
            events={roleEvents.filter((e) => e.role_id === role.id)} canLog={canLogOn(role)}
            onUpdatePosition={(p) => setEventFor({ role, mode: 'position', position: p })}
            canAct={canAct} manager={manager} busyId={busyId} onlyRole={roles.length === 1}
            // The requirement's working describes the whole requirement: one
            // role, priced identically, is the only case where that is also
            // this role's working.
            working={roles.length === 1 && pricedAlike(role, req) ? req.money_working : null}
            onWon={(p) => setDecide({ pos: p, outcome: 'won', role })}
            onLost={(p) => setDecide({ pos: p, outcome: 'lost', role })} onReopen={setUndo}
            onEdit={() => setRoleForm({ role })} onRemove={() => setRemoving(role)}
            onTeam={() => setTeamFor(role)} onChanged={reload} />
        ))}
        {roles.length === 0 && (
          // Honest absence rather than an empty page: every requirement is
          // supposed to have at least one role (0104 backfilled them), so this
          // says what is missing instead of pretending there is no work.
          <Panel title="Requirements" icon={Layers}>
            <p className="py-2 text-sm text-muted-foreground">
              This opportunity has no requirements recorded, so there is nothing to price or move along.
              {canAct ? ' Add one to give its positions a stage and rates.' : ' Its owner can add one.'}
            </p>
          </Panel>
        )}
        {roles.length > 1 && lastRole && (
          <p className="text-xs text-muted-foreground">
            Reopen adds new positions to the last requirement — {lastRole.title}. To grow a different one, add its positions there.
          </p>
        )}
      </div>

      {unattached.length > 0 && (
        // Seats the server did not list under any role. Impossible by the data
        // model — and rendered anyway, because a position that exists but
        // shows nowhere is a seat nobody can win or lose.
        <Panel title="Positions outside a requirement" icon={ListChecks}>
          <SeatTable seats={unattached} canAct={canAct} manager={manager} busyId={busyId}
            onWon={(p) => setDecide({ pos: p, outcome: 'won', role: null })}
            onLost={(p) => setDecide({ pos: p, outcome: 'lost', role: null })}
            onReopen={setUndo} testid="positions-board-unattached" />
        </Panel>
      )}
      <p className="text-xs text-muted-foreground">
        Candidates themselves are tracked in the recruiting system — each requirement here logs only how many were submitted and interviewed, and when.
      </p>

      <div className="grid gap-3 lg:grid-cols-2">
        <Panel title="Same lead, other opportunities" icon={GitBranch}>
          {!req.lead_id ? <p className="py-2 text-sm text-muted-foreground">Created directly, not from a lead.</p> : (
            // A failed or refused fetch must not read as "there are none":
            // "this is the only requirement from that lead" is a claim, and
            // an unanswered request cannot support it.
            siblings.status === 'loading' ? <p className="py-2 text-sm text-muted-foreground">Loading…</p>
            : siblings.status === 'forbidden' ? (
              <p className="py-2 text-sm text-muted-foreground">You cannot see this lead's other opportunities.</p>
            ) : siblings.status === 'down' ? (
              <p className="py-2 text-sm text-muted-foreground">
                The lead's other opportunities could not be loaded.{' '}
                <button type="button" onClick={() => siblings.retry()} className="text-primary hover:underline">Retry</button>
              </p>
            ) : (
            <>
              {others.length === 0 ? <p className="py-2 text-sm text-muted-foreground">This is the only opportunity from that lead.</p> : (
                <ul className="divide-y divide-border/60">
                  {others.map((r) => (
                    <li key={r.id} className="flex items-center gap-2 py-2">
                      <div className="min-w-0 flex-1">
                        <Link to={`/requirements?requirement_id=${r.id}`} className="font-medium hover:text-primary hover:underline">{r.title} ×{r.positions_total}</Link>
                        <div className="text-xs text-muted-foreground">{r.staffing_type_short} · won {r.positions_won}{r.positions_lost ? `, lost ${r.positions_lost}` : ''}</div>
                      </div>
                      <ReqPill status={r.status} />
                    </li>
                  ))}
                </ul>
              )}
              <div className="mt-3 rounded-lg bg-primary/5 px-3 py-2 text-sm">
                Lead total: <b>{leadTotal.p} positions</b> · <span className="font-semibold text-emerald-700 dark:text-emerald-400">{leadTotal.w} won</span> · <span className="font-semibold text-red-700 dark:text-red-400">{leadTotal.l} lost</span>
              </div>
            </>
            )
          )}
        </Panel>
        {/* Calls, meetings and notes logged on THIS requirement, plus its own
            story — created, each seat won / lost / reopened, closed. */}
        <Panel title="Activity">
          <ActivityFeed kind="requirement" id={req.id} refreshKey={refreshKey} />
        </Panel>
      </div>

      <RequirementDialog open={edit} onClose={() => setEdit(false)} requirement={req} onSaved={reload} />
      <RoleDialog open={!!roleForm} onClose={() => setRoleForm(null)} requirementId={req.id}
        role={roleForm?.role} onSaved={reload} />
      <RoleTeamDialog open={!!teamFor} onClose={() => setTeamFor(null)} requirementId={req.id}
        role={teamFor} onSaved={reload} />
      <ConfirmActionDialog open={!!removing} onClose={() => setRemoving(null)}
        title={`Delete ${removing?.title ?? 'this requirement'}?`}
        message="The requirement goes, and its open positions go with it. A requirement anyone has already won or lost cannot be deleted — close that one instead."
        confirmLabel="Delete requirement" tone="danger"
        onConfirm={async () => {
          try {
            await Staffing.removeRole(req.id, removing!.id);
            toast.success(`${removing!.title} deleted`);
            reload();
          } catch (err) {
            // The server refuses a worked role and the last role with a
            // sentence of its own ("…already won or lost. Close the role
            // instead…"); formatApiError surfaces THAT, so the screen never
            // paraphrases the rule it just broke. Rethrown so the dialog
            // stays open with the reason on screen.
            toast.error(formatApiError(err, 'Could not delete the requirement'));
            throw err;
          }
        }} />
      <ReopenRequirementDialog open={reopenReq} onClose={() => setReopenReq(false)}
        onSave={async (n, reason) => { await Staffing.addPositions(req.id, n, reason); toast.success(`${n} position${n === 1 ? '' : 's'} reopened`); reload(); }} />
      <LogActivityModal open={logOpen} onClose={() => setLogOpen(false)} accountId={req.account_id}
        leadId={req.lead_id ?? undefined} contactId={req.hiring_manager_contact_id ?? undefined}
        requirementId={req.id} anchorLabel={`${req.title} (${req.short_id})`} onLogged={reload} />
      <DecideSeatDialog open={!!decide} outcome={decide?.outcome ?? 'won'} requirementId={req.id}
        position={decide?.pos ?? null} role={decide?.role ?? null}
        onClose={() => setDecide(null)} onSaved={reload} />
      <RoleEventDialog open={!!eventFor} mode={eventFor?.mode ?? 'submittal'} requirementId={req.id}
        role={eventFor?.role ?? null} position={eventFor?.position ?? null}
        onClose={() => setEventFor(null)} onSaved={reload} />
      <ConfirmActionDialog open={!!undo} onClose={() => setUndo(null)} title={undo ? `Reopen ${positionName(undo, req.roles?.find((r) => r.id === undo.role_id)?.title).replace(/^Position/, 'position')}?` : 'Reopen position?'}
        message={undo?.outcome === 'won'
          ? 'This position was WON. Reopening it takes one win off the leaderboard; the history keeps the change.'
          : 'The position goes back to open; the history keeps the change.'}
        confirmLabel="Reopen" reason={{ label: 'Why?', placeholder: 'e.g. Candidate left in week one' }}
        onConfirm={async (reason) => {
          try { await Staffing.reopenPosition(req.id, undo!.id, reason ?? ''); toast.success(`${positionName(undo!, req.roles?.find((r) => r.id === undo!.role_id)?.title)} reopened`); reload(); }
          catch (err) { toast.error(formatApiError(err, 'Could not reopen the position')); throw err; }
        }} />
    </AlertFocusContext.Provider>
  );
};

export default Requirements;
