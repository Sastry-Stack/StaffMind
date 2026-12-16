/**
 * Leads — the Staffing view of the ONE Leads destination (V1 screens 4a list ·
 * 4b detail · 4c convert). A lead is a staffing need spotted at an account,
 * owned by a salesperson or recruiter (or "Not assigned" until someone takes
 * it). New → First meeting / Discovery → Closed Won, or Closed Lost; a meeting
 * moves a New lead to Discovery, and closing WON is the convert
 * action, because the win IS the requirements it creates.
 */
import { useCallback, useEffect, useState, type ReactNode } from 'react';
import { Link, useNavigate, useSearchParams } from 'react-router-dom';
import {
  Building, CalendarDays, Check, ClipboardList, DollarSign, GitBranch, Pencil, Phone, Plus, RotateCcw, TrendingUp, UserCog, UserX, Users,
  XCircle, Zap,
} from 'lucide-react';
import { toast } from 'sonner';
import { EntityGrid, MetricCard, type Column } from '@/components/enterprise';
import { Dialog, DialogContent, DialogHeader, DialogTitle } from '@/components/ui/dialog';
import { ConfirmActionDialog } from '@/components/shared/ConfirmActionDialog';
import { FieldError } from '@/components/shared/FieldError';
import { useFieldGuard } from '@/lib/forms/useFieldGuard';
import { LogActivityModal } from '@/components/LogActivityModal';
import { RemoteBoundary } from '@/lib/api/RemoteBoundary';
import { useRemoteData } from '@/lib/api/useRemoteData';
import { formatApiError } from '@/lib/api/formatError';
import {
  Accounts as AccountsApi, Contacts as ContactsApi, Staffing, StaffingScreens, type StaffingLead,
  type StaffingLeadMarket,
} from '@/lib/api/endpoints';
import { fmtMoney, fmtPct, fmtRate, leadWorthLabel } from '@/components/staffing/staffingMoney';
import { BriefButton } from '@/components/research/BriefButton';
import { NewsCard } from '@/components/research/NewsCard';
import { cn } from '@/lib/utils';
import { ConvertLeadDialog, RequirementDialog, StaffingLeadDialog } from '@/components/staffing/StaffingForms';
import { LEAD_STATUSES, STAFFING_TYPES, StaffingOwnerPicker } from '@/components/staffing/staffingShared';
import { LeadStageChart } from '@/components/staffing/LeadStageChart';
import {
  ActivityFeed, ChipBar, Crumbs, DrillChip, LeadPill, MetaItem, OwnerCell, Panel, Pill, ReqPill, shortDate,
} from '@/components/staffing/StaffingUI';

const StaffingLeads = () => {
  const [params, setParams] = useSearchParams();
  const leadId = params.get('lead_id');
  const open = useCallback((id: string | null) => {
    setParams((prev) => {
      const p = new URLSearchParams(prev);
      if (id) p.set('lead_id', id); else p.delete('lead_id');
      return p;
    });
  }, [setParams]);
  return leadId ? <LeadDetail id={leadId} onBack={() => open(null)} /> : <LeadList onOpen={open} />;
};

// ─── List (4a) ───────────────────────────────────────────────────────────────

type LeadCard = '' | 'open' | 'unassigned' | 'won' | 'est' | 'profit';

/** The two outcomes a lead ends on — neither is live work. */
const CLOSED_STATUSES = new Set(['closed_won', 'closed_lost']);

// A filter URL bookmarked before the rename (or the one the Today
// leaderboard used to emit) still says `status=converted`. The server accepts
// the old word as an alias, so the LIST would be right while the card above
// it sat dark and the chip bar showed nothing selected — the page would
// disagree with itself. Normalise on the way in instead.
const STATUS_ALIASES: Record<string, string> = {
  converted: 'closed_won',
  disqualified: 'closed_lost',
};
const canonicalStatus = (v: string | null) => (v ? STATUS_ALIASES[v] ?? v : '');

/** Net-new vs an existing customer (0113). The SERVER derives it from the
 *  account each time and filters on it (`market=`); the labels here only name
 *  the chips. Not the same thing as Source, which is how the lead came in. */
const MARKETS: { key: StaffingLeadMarket; label: string }[] = [
  { key: 'net_new', label: 'Net-new' },
  { key: 'existing_msa', label: 'Existing MSA' },
  { key: 'existing_no_msa', label: 'Existing, no MSA' },
];
const MARKET_TONE: Record<StaffingLeadMarket, 'blue' | 'green' | 'neutral'> = {
  net_new: 'blue', existing_msa: 'green', existing_no_msa: 'neutral',
};
const canonicalMarket = (v: string | null): StaffingLeadMarket | '' =>
  MARKETS.some((m) => m.key === v) ? (v as StaffingLeadMarket) : '';

/** A lead's rough rate, in the unit its type uses (printing only). */
const estBill = (l: StaffingLead) =>
  l.staffing_type === 'full_time' ? (l.est_salary != null ? `${fmtMoney(l.est_salary)} salary` : '—')
    : l.staffing_type === 'sow_package' ? (l.est_project_value != null ? `${fmtMoney(l.est_project_value)} value` : '—')
      : l.est_bill_rate != null ? fmtMoney(l.est_bill_rate) : '—';
const estPay = (l: StaffingLead) =>
  l.staffing_type === 'full_time' ? (l.est_fee_pct != null ? `${l.est_fee_pct}% fee` : '—')
    : l.staffing_type === 'sow_package' ? (l.est_project_cost != null ? `${fmtMoney(l.est_project_cost)} cost` : '—')
      : l.est_pay_rate != null ? fmtMoney(l.est_pay_rate) : '—';

const LeadList = ({ onOpen }: { onOpen: (id: string) => void }) => {
  const [params] = useSearchParams();
  const [showCreate, setShowCreate] = useState(false);
  const nav = useNavigate();
  const [type, setType] = useState(params.get('type') ?? '');
  const [status, setStatus] = useState(canonicalStatus(params.get('status')));
  const [unassigned, setUnassigned] = useState(params.get('unassigned') === '1');
  const [owner, setOwner] = useState(params.get('owner') ?? '');
  const [market, setMarket] = useState<StaffingLeadMarket | ''>(canonicalMarket(params.get('market')));
  // Drills from an Account or Contact page's "possible profit" card.
  const [account, setAccount] = useState(params.get('account') ?? '');
  const [hm, setHm] = useState(params.get('hm') ?? '');
  const acctRec = useRemoteData(['staffing', 'drill-account', account], () => AccountsApi.get(account), {
    isEmpty: () => false, enabled: !!account,
  });
  const hmRec = useRemoteData(['staffing', 'drill-hm', hm], () => ContactsApi.get(hm), {
    isEmpty: () => false, enabled: !!hm,
  });
  const accountName = acctRec.status === 'ok' ? String(acctRec.data.name ?? '') : '…';
  const hmName = hmRec.status === 'ok' ? `${hmRec.data.first_name ?? ''} ${hmRec.data.last_name ?? ''}`.trim() : '…';
  // Which summary card is drilling the list ('' = none). Each card lists
  // exactly the leads it counts (StaffingService.leads_summary), so picking
  // one REPLACES every other filter — a leftover chip would make the list
  // disagree with the number on the card.
  // Open leads WITH an estimate (what "Est. monthly profit" adds up) or
  // WITHOUT one (the leads that still need rates) — never both mixed.
  const [estimate, setEstimate] = useState<'' | 'yes' | 'no'>(() =>
    params.get('estimate') === '1' ? 'yes' : params.get('estimate') === '0' ? 'no' : '');
  const [card, setCard] = useState<LeadCard>(() =>
    params.get('unassigned') === '1' ? 'unassigned'
      : params.get('estimate') === '1' ? 'profit'
      : params.get('status') === 'open' ? 'open'
      : canonicalStatus(params.get('status')) === 'closed_won' ? 'won' : '');
  const pick = (c: Exclude<LeadCard, ''>) => {
    const off = card === c;
    setCard(off ? '' : c);
    setType('');
    setOwner('');
    setMarket('');
    setAccount('');
    setHm('');
    setEstimate('');
    setStatus(off ? '' : c === 'won' ? 'closed_won' : 'open');
    // "Not assigned" counts OPEN leads with no owner — the same rule here.
    setUnassigned(!off && c === 'unassigned');
  };
  const pickEstimate = (v: 'yes' | 'no') => {
    const off = estimate === v;
    setEstimate(off ? '' : v);
    setCard(!off && v === 'yes' ? 'profit' : '');
    setType(''); setOwner(''); setMarket(''); setAccount(''); setHm(''); setUnassigned(false);
    setStatus(off ? '' : 'open');
  };
  const pickStatus = (v: string) => { setStatus(v); setCard(''); setUnassigned(false); setEstimate(''); };
  const [gridKey, setGridKey] = useState(0);
  const sum = useRemoteData(['staffing', 'sum-leads', gridKey], () => StaffingScreens.leadsSummary(), { isEmpty: () => false });
  const s = sum.status === 'ok' ? sum.data : null;

  const cardBtn = (c: Exclude<LeadCard, ''>, label: string, node: ReactNode) => (
    <button type="button" onClick={() => pick(c)} aria-pressed={card === c} title={`Show ${label}`}
      className={cn('rounded-lg text-left outline-none focus-visible:ring-2 focus-visible:ring-primary',
        card === c && 'ring-2 ring-primary')}>
      {node}
    </button>
  );

  const statusParam = status === 'open' ? 'new,working' : status || undefined;
  const columns: Column<StaffingLead>[] = [
    // A closed lead carries its outcome NEXT TO ITS NAME, not only in the
    // Status column. Srikanth, 2026-11-30, reading this list: "the first one
    // is converted — it doesn't show it is converted anywhere." He was right:
    // Status is the eleventh of twelve columns, it scrolls off a normal
    // screen, and the user can hide it — the anchor column is the one column
    // the grid never lets go. Closed leads STAY in the list (a filter that
    // removes them hides the outcome instead of showing it), so the chip is
    // what keeps a finished pursuit from reading as live work. Only the
    // closed ones are marked: chipping every row would restate the Status
    // column twelve times over and make the exception invisible again.
    { key: 'subject', header: 'Lead', sortKey: 'subject', maxWidthPx: 300,
      cell: (r) => (
        <span className="flex min-w-0 items-center gap-1.5">
          <span className="truncate font-medium text-foreground" title={r.subject}>{r.subject}</span>
          {CLOSED_STATUSES.has(r.status) && (
            <span className="shrink-0"><LeadPill status={r.status} label={r.status_label} /></span>
          )}
        </span>
      ) },
    { key: 'account', header: 'Account', cell: (r) => r.account_name ?? '—' },
    { key: 'type', header: 'Type', cell: (r) => r.staffing_type_short ?? '—' },
    { key: 'hm', header: 'Hiring manager',
      cell: (r) => r.hiring_manager_name ?? <span className="text-muted-foreground">Not known yet</span> },
    { key: 'market', header: 'Net-new / MSA',
      cell: (r) => r.market && r.market_label
        ? <Pill tone={MARKET_TONE[r.market]} className="whitespace-nowrap">{r.market_label}</Pill>
        : '—' },
    { key: 'source', header: 'Source', cell: (r) => r.lead_origin_label ?? '—' },
    { key: 'start', header: 'Started from', cell: (r) => r.lead_start_label ?? '—' },
    { key: 'est', header: 'Est. pos.', align: 'right', sortKey: 'positions', cell: (r) => <span className="tabular-nums">{r.estimated_positions ?? '—'}</span> },
    // Hidden unless picked from Columns (2026-12-11, Srikanth: "let's not have
    // the bill rate pay rate in leads"). Est. profit stays: it is what the
    // "Est. monthly profit" card's drill adds up.
    { key: 'est_bill', header: 'Est. bill', align: 'right', defaultHidden: true, cell: (r) => <span className="whitespace-nowrap tabular-nums">{estBill(r)}</span> },
    { key: 'est_pay', header: 'Est. pay', align: 'right', defaultHidden: true, cell: (r) => <span className="whitespace-nowrap tabular-nums">{estPay(r)}</span> },
    { key: 'est_profit', header: 'Est. profit', align: 'right',
      cell: (r) => <span className="whitespace-nowrap tabular-nums text-emerald-700 dark:text-emerald-400">{leadWorthLabel(r)}</span> },
    { key: 'owner', header: 'Assigned to', cell: (r) => <OwnerCell name={r.owner_name} /> },
    { key: 'status', header: 'Status', sortKey: 'status', cell: (r) => <LeadPill status={r.status} label={r.status_label} /> },
    { key: 'created', header: 'Created', sortKey: 'created', cell: (r) => shortDate(r.created_at) },
  ];

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center gap-3">
        <span className="flex h-9 w-9 items-center justify-center rounded-lg bg-primary/10 text-primary"><Zap className="h-5 w-5" /></span>
        <div>
          <h1 className="text-lg font-semibold">Leads</h1>
          <p className="text-sm text-muted-foreground">Staffing needs spotted at an account — assigned to a salesperson or recruiter</p>
        </div>
        <div className="ml-auto flex gap-2">
          <button onClick={() => setShowCreate(true)} className="inline-flex items-center gap-1.5 rounded-lg gradient-primary px-3.5 py-1.5 text-sm font-medium text-primary-foreground shadow-glow"><Plus className="h-4 w-4" /> New Lead</button>
        </div>
      </div>
      <div className="grid grid-cols-2 gap-3 lg:grid-cols-6">
        {cardBtn('open', 'open leads',
          <MetricCard icon={Zap} tone="info" label="Open leads" value={s?.open ?? '…'} sublabel={`${s?.new ?? 0} new · ${s?.working ?? 0} in discovery`} />)}
        {cardBtn('unassigned', 'open leads with no owner',
          <MetricCard icon={UserX} tone="warning" label="Not assigned" value={s?.unassigned ?? '…'} sublabel="needs an owner" />)}
        {cardBtn('won', 'leads closed won',
          <MetricCard icon={GitBranch} tone="success" label="Closed Won" value={s?.closed_won ?? '…'} sublabel={`into ${s?.converted_into_requirements ?? 0} ${s?.converted_into_requirements === 1 ? 'opportunity' : 'opportunities'}`} />)}
        {cardBtn('est', 'the open leads behind these positions',
          <MetricCard icon={Users} tone="primary" label="Est. positions (open)" value={s?.estimated_positions_open ?? '…'} sublabel={`on the ${s?.open ?? 0} open leads`} />)}
        {/* Two links, not one card-button: the leads this adds up, and the
            leads that still need rates (they add nothing to the number). */}
        <div className={cn('rounded-lg', card === 'profit' && 'ring-2 ring-primary', estimate === 'no' && 'ring-2 ring-amber-500')}
          data-testid="est-profit-card">
          <MetricCard icon={TrendingUp} tone="success" label="Est. monthly profit (open)" value={s ? fmtMoney(s.est_monthly_profit) : '…'}
            sublabel={s ? (
              <span className="flex flex-col gap-0.5">
                {/* One-time money can't join the monthly figure, so each
                    type gets its own line: the totals over all open leads. */}
                {s.est_hiring_fees ? <span>+ {fmtMoney(s.est_hiring_fees)} est. hiring fees</span> : null}
                {s.est_project_profit ? <span>+ {fmtMoney(s.est_project_profit)} est. SOW profit (total)</span> : null}
                <span className="flex flex-wrap gap-x-3">
                  <button type="button" onClick={() => pickEstimate('yes')} aria-pressed={estimate === 'yes'}
                    title="Show the open leads this adds up" className="text-primary hover:underline">
                    {s.open_leads - s.leads_without_estimate} with an estimate
                  </button>
                  {s.leads_without_estimate > 0 && (
                    <button type="button" onClick={() => pickEstimate('no')} aria-pressed={estimate === 'no'}
                      title="Show the open leads that still need rates" className="text-amber-700 hover:underline dark:text-amber-400">
                      {s.leads_without_estimate} without an estimate
                    </button>
                  )}
                </span>
              </span>
            ) : ''} />
        </div>
        {/* Counts ACCOUNTS, not leads — so it opens the Accounts list. */}
        <button type="button" onClick={() => nav('/accounts?drill=leads')} title="Show the accounts that have leads"
          className="rounded-lg text-left outline-none focus-visible:ring-2 focus-visible:ring-primary">
          <MetricCard icon={Building} tone="primary" label="Accounts with leads" value={s?.accounts_with_leads ?? '…'} sublabel={`of ${s?.total_accounts ?? 0} accounts`} />
        </button>
      </div>
      {s?.by_stage_market && (
        <LeadStageChart grid={s.by_stage_market} stageLabels={s.status_labels ?? {}} marketLabels={s.market_labels ?? {}}
          selected={status && market ? { stage: status, market } : null}
          onPick={(st, m) => {
            const off = status === st && market === m;
            setCard(''); setUnassigned(false); setEstimate(''); setType(''); setOwner(''); setAccount(''); setHm('');
            setStatus(off ? '' : st); setMarket(off ? '' : m);
          }} />
      )}
      <ChipBar groups={[
        {
          label: 'Type', value: type, onChange: setType, allLabel: 'All', allCount: s?.total,
          chips: STAFFING_TYPES.map((t) => ({ key: t.value, label: t.label, count: s?.by_type[t.value] ?? 0 })),
        },
        {
          label: 'Status', value: status === 'open' ? '' : status, onChange: pickStatus,
          chips: LEAD_STATUSES.map((t) => ({ key: t.value, label: t.label, count: s?.by_status[t.value] ?? 0 })),
        },
        {
          // Counts from the server's stage x market grid (2026-12-10).
          label: 'Net-new / MSA', value: market, onChange: (v) => setMarket(canonicalMarket(v)),
          chips: MARKETS.map((m) => ({
            key: m.key, label: m.label,
            count: s?.by_stage_market
              ? Object.values(s.by_stage_market).reduce((a, row) => a + (row[m.key] ?? 0), 0)
              : undefined,
          })),
        },
      ]} />
      {account && <DrillChip testid="account-drill" label={<>Account: {accountName}</>} hint={`Leads at ${accountName}`} onClear={() => setAccount('')} />}
      {hm && <DrillChip testid="hm-drill" label={<>Hiring manager: {hmName}</>} hint={`Leads from ${hmName}`} onClear={() => setHm('')} />}
      {estimate && (
        <DrillChip testid="estimate-drill"
          label={estimate === 'yes' ? 'Open leads with an estimate' : 'Open leads without an estimate'}
          hint={estimate === 'yes'
            ? 'The leads behind Est. monthly profit — their Est. profit column adds up to it'
            : 'These add nothing to Est. monthly profit until their rates are entered (Edit the lead)'}
          onClear={() => { setEstimate(''); if (card === 'profit') setCard(''); }} />
      )}
      <EntityGrid<StaffingLead>
        key={`${gridKey}-${type}-${status}-${unassigned}-${owner}-${card}-${account}-${hm}-${estimate}-${market}`}
        queryKey={['staffing-leads', 'grid', type, status, unassigned, owner, account, hm, estimate, market]}
        countLabel="leads"
        savedViewsEntity="staffing_leads"
        savedViewsNoun="leads"
        fetchPage={(f) => Staffing.leads({
          page: f.page, page_size: f.pageSize, q: f.q || undefined, sort: f.sort, order: f.order,
          staffing_type: type || undefined, status: statusParam, unassigned: unassigned || undefined,
          owner_user_id: owner || undefined, account_id: account || undefined,
          hiring_manager_contact_id: hm || undefined, market: market || undefined,
          has_estimate: estimate === 'yes' ? true : estimate === 'no' ? false : undefined,
        }).then((r) => ({ rows: r.items, total: r.total }))}
        columns={columns}
        rowKey={(r) => r.id}
        onRowClick={(r) => onOpen(r.id)}
        defaultSort={{ key: 'created', order: 'desc' }}
        searchPlaceholder="Filter leads…"
        emptyTitle="No leads match"
        emptyMessage="Create a lead when a hiring manager mentions a possible need."
      />
      <StaffingLeadDialog open={showCreate} onClose={() => setShowCreate(false)}
        onSaved={(l) => { setGridKey((k) => k + 1); sum.retry(); onOpen(l.id); }} />
    </div>
  );
};

// ─── Detail (4b) ─────────────────────────────────────────────────────────────

// Closed Lost is not a step on this line — it is where a lead leaves it.
const FLOW = ['new', 'working', 'closed_won'] as const;
const plural = (n: number, word: string) => `${n} ${word}${n === 1 ? '' : 's'}`;

const LeadDetail = ({ id, onBack }: { id: string; onBack: () => void }) => {
  const [k, setK] = useState(0);
  const state = useRemoteData(['staffing', 'lead', id, k], () => Staffing.getLead(id), { isEmpty: () => false });
  return (
    <div className="space-y-4">
      <Crumbs section="Leads" current={state.status === 'ok' ? state.data.subject : '…'} onBack={onBack} />
      <RemoteBoundary state={state}>
        {(lead) => <LeadBody lead={lead} refreshKey={k} reload={() => setK((x) => x + 1)} />}
      </RemoteBoundary>
    </div>
  );
};

/** The lead's estimate (V2) — the cards depend on its type; every figure is
 *  the server's. Labelled "Est." because nothing is agreed until conversion. */
const LeadEstimateCards = ({ lead }: { lead: StaffingLead }) => {
  const t = lead.staffing_type;
  // 2026-12-11 (Srikanth): most leads carry no estimate - rates are rarely
  // known at the lead stage - so a lead WITHOUT one shows nothing here: no
  // boxes and no "No estimate yet" prompt. The fields stay on the form.
  const none = null;
  let cards: ReactNode;
  if (t === 'full_time') {
    cards = lead.est_salary == null && lead.est_fee_pct == null ? none : (
      <>
        <MetricCard icon={DollarSign} tone="primary" label="Est. salary" value={fmtMoney(lead.est_salary)} />
        <MetricCard icon={DollarSign} tone="info" label="Est. fee %" value={lead.est_fee_pct != null ? `${lead.est_fee_pct}%` : '—'} />
        <MetricCard icon={TrendingUp} tone="success" label="Est. hiring fee" value={fmtMoney(lead.est_hiring_fee)} sublabel="one-time, per hire" />
        <MetricCard icon={TrendingUp} tone="success" label="Est. hiring fees" value={fmtMoney(lead.est_hiring_fees)}
          sublabel={lead.estimated_positions ? `${lead.estimated_positions} positions` : 'set est. positions'} />
      </>
    );
  } else if (t === 'sow_package') {
    cards = lead.est_project_value == null && lead.est_project_cost == null ? none : (
      <>
        <MetricCard icon={DollarSign} tone="primary" label="Est. project value" value={fmtMoney(lead.est_project_value)} />
        <MetricCard icon={DollarSign} tone="warning" label="Est. cost" value={fmtMoney(lead.est_project_cost)} />
        <MetricCard icon={TrendingUp} tone="success" label="Est. profit"
          value={<>{fmtMoney(lead.est_project_profit)} <span className="text-sm font-normal text-muted-foreground">· {fmtPct(lead.est_margin)}</span></>}
          sublabel="for the whole project" />
      </>
    );
  } else {
    cards = lead.est_bill_rate == null && lead.est_pay_rate == null ? none : (
      <>
        <MetricCard icon={DollarSign} tone="primary" label="Est. bill rate" value={fmtRate(lead.est_bill_rate)} />
        <MetricCard icon={DollarSign} tone="warning" label="Est. pay rate" value={fmtRate(lead.est_pay_rate)} />
        <MetricCard icon={TrendingUp} tone="success" label="Est. profit"
          value={<>{fmtRate(lead.est_profit_per_hour)} <span className="text-sm font-normal text-muted-foreground">· {fmtPct(lead.est_margin)}</span></>} />
        <MetricCard icon={TrendingUp} tone="success" label="Est. monthly profit" value={fmtMoney(lead.est_monthly_profit)}
          sublabel={lead.estimated_positions ? `${lead.estimated_positions} positions × 160 h` : 'set est. positions'} />
      </>
    );
  }
  if (cards === null) return null;
  return <div className="grid grid-cols-2 gap-3 lg:grid-cols-4" data-testid="lead-estimate">{cards}</div>;
};

const LeadBody = ({ lead, refreshKey, reload }: { lead: StaffingLead; refreshKey: number; reload: () => void }) => {
  const [edit, setEdit] = useState(false);
  const [convert, setConvert] = useState(false);
  const [addReq, setAddReq] = useState(false);
  const [logOpen, setLogOpen] = useState(false);
  const [logType, setLogType] = useState<'meeting' | undefined>(undefined);
  const [confirm, setConfirm] = useState<null | 'close_lost' | 'reopen'>(null);
  const [reassign, setReassign] = useState(false);
  const won = lead.status === 'closed_won';
  const lost = lead.status === 'closed_lost';
  const closed = won || lost;
  const reqs = lead.requirements ?? [];
  const stepIndex = lost ? -1 : FLOW.indexOf(lead.status as (typeof FLOW)[number]);
  const btn = 'inline-flex items-center gap-1.5 rounded-lg border border-border bg-card px-3 py-1.5 text-sm hover:bg-accent';
  const primary = 'inline-flex items-center gap-1.5 rounded-lg gradient-primary px-3 py-1.5 text-sm font-medium text-primary-foreground shadow-glow';

  const setStatus = async (status: string, reason?: string) => {
    try {
      await Staffing.setLeadStatus(lead.id, status, reason);
      toast.success(status === 'closed_lost' ? 'Lead closed lost' : 'Lead reopened');
      reload();
    } catch (err) {
      toast.error(formatApiError(err, 'Could not change the lead status'));
      throw err;
    }
  };

  return (
    <>
      <div className="flex flex-wrap items-start gap-4 rounded-xl border border-border bg-card p-4">
        <span className="flex h-10 w-10 shrink-0 items-center justify-center rounded-lg gradient-primary text-base font-bold text-primary-foreground">
          {lead.subject.slice(0, 1).toUpperCase()}
        </span>
        <div className="min-w-0 flex-1">
          <h1 className="text-lg font-semibold">{lead.subject}</h1>
          <div className="mt-0.5 flex flex-wrap gap-x-3 gap-y-1">
            <MetaItem label="Account">
              {lead.account_id ? <Link to={`/accounts?account_id=${lead.account_id}`} className="text-primary hover:underline">{lead.account_name}</Link> : '—'}
            </MetaItem>
            <MetaItem label="Hiring manager">
              {lead.hiring_manager_contact_id
                ? <Link to={`/contacts?contact_id=${lead.hiring_manager_contact_id}`} className="text-primary hover:underline">{lead.hiring_manager_name}</Link>
                : 'Not known yet'}
            </MetaItem>
            <MetaItem label="Assigned to">{lead.owner_name ?? 'Not assigned'}</MetaItem>
            <MetaItem label="Created">{shortDate(lead.created_at)}</MetaItem>
          </div>
          <div className="mt-2 flex flex-wrap gap-1.5">
            <LeadPill status={lead.status} label={lead.status_label} />
            {lead.staffing_type_label && <Pill>{lead.staffing_type_label}</Pill>}
            {lead.lead_origin_label && <Pill>Source: {lead.lead_origin_label.toLowerCase()}</Pill>}
            {lead.lead_start_label && (
              <Pill>Started from: {lead.lead_start_label.toLowerCase()}{lead.start_contact_name ? ` (${lead.start_contact_name})` : ''}</Pill>
            )}
            {lead.estimated_positions ? <Pill>Est. {lead.estimated_positions} positions</Pill> : null}
          </div>
        </div>
        <div className="flex flex-wrap gap-2">
          <BriefButton kind="leads" id={lead.id} className={btn} />
          {!lost && <button onClick={() => setEdit(true)} className={btn}><Pencil className="h-3.5 w-3.5" /> Edit</button>}
          {(won || !lead.owner_user_id) && (
            <button onClick={() => setReassign(true)} className={btn}><UserCog className="h-3.5 w-3.5" /> {lead.owner_user_id ? 'Reassign' : 'Assign'}</button>
          )}
          <button onClick={() => { setLogType(undefined); setLogOpen(true); }} className={btn}><Phone className="h-3.5 w-3.5" /> Log activity</button>
          {!closed && <button onClick={() => setConfirm('close_lost')} className={btn}><XCircle className="h-3.5 w-3.5" /> Close Lost</button>}
          {lost && <button onClick={() => setConfirm('reopen')} className={btn}><RotateCcw className="h-3.5 w-3.5" /> Reopen</button>}
          {/* Closing WON is this dialog, not a status change: the win IS the
              requirements it creates, so the button names the outcome and the
              dialog does the work. */}
          {!closed && <button onClick={() => setConvert(true)} className={primary}><GitBranch className="h-3.5 w-3.5" /> Close Won</button>}
          {won && <button onClick={() => setAddReq(true)} className={primary}><Plus className="h-3.5 w-3.5" /> Add opportunity</button>}
        </div>
      </div>

      <LeadEstimateCards lead={lead} />

      <DiscoveryPanel lead={lead} refreshKey={refreshKey}
        onLog={!closed ? () => { setLogType('meeting'); setLogOpen(true); } : undefined} />

      <div className="grid gap-3 lg:grid-cols-[1.25fr_1fr]">
        <Panel title="Lead flow"
          action={won && lead.converted_at
            ? <span className="text-xs font-semibold uppercase text-emerald-600">Closed Won {shortDate(lead.converted_at)}</span>
            : lost ? <span className="text-xs font-semibold uppercase text-red-600">Closed Lost</span> : undefined}>
          <ol className="mt-2 flex items-start">
            {FLOW.map((s, i) => {
              const done = stepIndex > i || (stepIndex === i && s === 'closed_won');
              const current = stepIndex === i && s !== 'closed_won';
              return (
                <li key={s} className="flex flex-1 items-start last:flex-none">
                  <div className="flex flex-col items-center gap-1">
                    <span className={cn('flex h-7 w-7 items-center justify-center rounded-full text-xs font-semibold',
                      done ? 'bg-primary text-primary-foreground' : current ? 'border-2 border-primary text-primary' : 'border border-border text-muted-foreground')}>
                      {done ? <Check className="h-3.5 w-3.5" /> : i + 1}
                    </span>
                    <span className={cn('max-w-[7.5rem] text-center text-xs leading-tight', done || current ? 'font-medium text-foreground' : 'text-muted-foreground')}>
                      {LEAD_STATUSES.find((x) => x.value === s)?.label}
                    </span>
                  </div>
                  {i < FLOW.length - 1 && <span className={cn('mt-3.5 h-0.5 flex-1', stepIndex > i ? 'bg-primary' : 'bg-border')} />}
                </li>
              );
            })}
          </ol>
          <p className="mt-3 text-xs text-muted-foreground">
            {lost
              ? <>Reason: <span className="text-foreground">{lead.close_reason ?? '—'}</span></>
              : <>A lead can also end as <b>Closed Lost</b> (no real need, or lost before it was confirmed).</>}
          </p>
        </Panel>
        <Panel title="What we know">
          <p className="whitespace-pre-wrap text-sm leading-relaxed">
            {lead.description || <span className="text-muted-foreground">Nothing written yet — use Edit to add the need, requirements and start date.</span>}
          </p>
        </Panel>
      </div>

      {/* minmax(0, …): a column never grows to fit its content. Without it one
          long activity line stretched "Who did what" past the screen and
          squeezed this card until its count wrapped word by word. */}
      <div className="grid gap-3 lg:grid-cols-[minmax(0,1.25fr)_minmax(0,1fr)]">
        <Panel title="Opportunities created from this lead" icon={ClipboardList}
          action={<span className="whitespace-nowrap text-xs text-muted-foreground">{reqs.length} {reqs.length === 1 ? 'opportunity' : 'opportunities'} · {plural(reqs.reduce((a, r) => a + r.positions_total, 0), 'position')}</span>}>
          {reqs.length === 0 ? (
            <p className="py-2 text-sm text-muted-foreground">None yet — use Close Won once the hiring manager confirms the need; that is what creates them.</p>
          ) : (
            <table className="w-full text-sm">
              <thead><tr className="text-left text-xs uppercase text-muted-foreground">
                <th className="py-1.5 font-medium">Opportunity</th><th className="py-1.5 font-medium">Type</th>
                <th className="py-1.5 text-right font-medium">Positions</th><th className="py-1.5 text-right font-medium">Won</th>
                <th className="py-1.5 text-right font-medium">Lost</th><th className="py-1.5 pl-3 font-medium">Status</th>
              </tr></thead>
              <tbody>
                {reqs.map((r) => (
                  <tr key={r.id} className="border-t border-border/60">
                    <td className="py-2"><Link to={`/requirements?requirement_id=${r.id}`} className="font-medium hover:text-primary hover:underline">{r.title}</Link><div className="text-xs text-muted-foreground">{r.short_id}</div></td>
                    <td className="py-2">{r.staffing_type_short}</td>
                    <td className="py-2 text-right tabular-nums">{r.positions_total}</td>
                    <td className="py-2 text-right tabular-nums text-emerald-700 dark:text-emerald-400">{r.positions_won}</td>
                    <td className="py-2 text-right tabular-nums text-red-700 dark:text-red-400">{r.positions_lost}</td>
                    <td className="py-2 pl-3"><ReqPill status={r.status} /></td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </Panel>
        <Panel title="Who did what">
          <ActivityFeed kind="lead" id={lead.id} refreshKey={refreshKey} fullNames />
        </Panel>
      </div>
      {/* News on the lead's company; renders only while research is on. */}
      <NewsCard compact kind="leads" recordId={lead.id} />

      <StaffingLeadDialog open={edit} onClose={() => setEdit(false)} lead={lead} onSaved={reload} />
      <ConvertLeadDialog open={convert} onClose={() => setConvert(false)} lead={lead} onConverted={reload} />
      <RequirementDialog open={addReq} onClose={() => setAddReq(false)} leadId={lead.id} onSaved={reload} />
      <LogActivityModal open={logOpen} onClose={() => setLogOpen(false)} leadId={lead.id}
        accountId={lead.account_id ?? undefined} contactId={lead.hiring_manager_contact_id ?? undefined}
        anchorLabel={lead.subject} onLogged={reload} initialType={logType} />
      <ReassignDialog open={reassign} onClose={() => setReassign(false)} currentOwnerId={lead.owner_user_id ?? ''}
        onSave={async (ownerId) => { await Staffing.reassignLead(lead.id, ownerId); toast.success('Lead assigned'); reload(); }} />
      <ConfirmActionDialog open={confirm === 'close_lost'} onClose={() => setConfirm(null)} title="Close this lead as lost?"
        message="No real need, or lost before it was confirmed. You can reopen it later." confirmLabel="Close Lost" tone="danger"
        reason={{ label: 'Why was it lost?', placeholder: 'e.g. Budget frozen until Q3' }}
        onConfirm={(reason) => setStatus('closed_lost', reason)} />
      <ConfirmActionDialog open={confirm === 'reopen'} onClose={() => setConfirm(null)} title="Reopen this lead?"
        message="It goes back to First meeting / Discovery." confirmLabel="Reopen"
        reason={{ label: 'Why is it being reopened?', placeholder: 'e.g. Budget approved' }}
        onConfirm={(reason) => setStatus('working', reason)} />
    </>
  );
};

/**
 * Discovery, ON the lead (2026-12-10): every meeting logged on it - who held
 * it, with whom, where it came from, and what was learned. A read of the
 * meetings that exist (`GET /staffing/leads/{id}/discovery`); nothing new is
 * stored. "Log discovery meeting" opens Log activity already set to a meeting.
 */
export const DiscoveryPanel = ({ lead, refreshKey, onLog }: {
  lead: StaffingLead; refreshKey: number; onLog?: () => void;
}) => {
  const st = useRemoteData(['staffing', 'lead-discovery', lead.id, refreshKey], () => Staffing.leadDiscovery(lead.id), {
    isEmpty: () => false,
  });
  const items = st.status === 'ok' ? st.data.items : [];
  return (
    <Panel title="Discovery" icon={CalendarDays}
      action={onLog ? (
        <button type="button" onClick={onLog} data-testid="log-discovery-meeting"
          className="inline-flex items-center gap-1 text-xs font-medium text-primary hover:underline">
          <Plus className="h-3.5 w-3.5" /> Log discovery meeting
        </button>
      ) : undefined}>
      <div data-testid="lead-discovery">
        {st.status === 'loading' && <p className="py-2 text-sm text-muted-foreground">Loading…</p>}
        {st.status !== 'loading' && st.status !== 'ok' && (
          <p className="py-2 text-sm text-muted-foreground">Discovery could not be loaded.</p>
        )}
        {st.status === 'ok' && items.length === 0 && (
          <p className="py-2 text-sm text-muted-foreground">
            {lead.status === 'new'
              ? 'No meeting yet. The first meeting moves this lead to First meeting / Discovery.'
              : 'No meeting logged on this lead.'}
          </p>
        )}
        <ul className="divide-y divide-border/60">
          {items.map((m) => (
            <li key={m.id} className="py-2.5" data-testid={`discovery-${m.id}`}>
              <div className="text-sm font-medium text-foreground">
                {shortDate(m.occurred_at)} · {m.subject || 'Meeting'}{m.contact_name ? ` with ${m.contact_name}` : ''}
              </div>
              <div className="text-xs text-muted-foreground">
                {[m.held_by ? `Held by ${m.held_by}` : null, m.meeting_source_label, m.is_future ? 'scheduled' : null]
                  .filter(Boolean).join(' · ')}
              </div>
              {(m.pain_points || m.upcoming_projects || m.notes) && (
                <dl className="mt-1.5 grid gap-1 text-sm sm:grid-cols-[9rem_minmax(0,1fr)]">
                  {m.pain_points && (<><dt className="text-muted-foreground">Pain points</dt><dd>{m.pain_points}</dd></>)}
                  {m.upcoming_projects && (<><dt className="text-muted-foreground">Upcoming projects</dt><dd>{m.upcoming_projects}</dd></>)}
                  {m.notes && (<><dt className="text-muted-foreground">Notes</dt><dd className="whitespace-pre-wrap">{m.notes}</dd></>)}
                </dl>
              )}
            </li>
          ))}
        </ul>
      </div>
    </Panel>
  );
};

/** Hand a Staffing lead or requirement to a colleague. */
export const ReassignDialog = ({
  open, onClose, currentOwnerId, onSave,
}: {
  open: boolean;
  onClose: () => void;
  currentOwnerId: string;
  onSave: (ownerId: string) => Promise<void>;
}) => {
  const [ownerId, setOwnerId] = useState(currentOwnerId);
  const [busy, setBusy] = useState(false);
  const guard = useFieldGuard<'owner'>();
  // Reset on every open. This dialog is mounted while closed, so without it a
  // reopen after an assign still shows the previous owner (and a stale
  // refusal highlight) — every sibling dialog in StaffingForms resets the
  // same way.
  useEffect(() => {
    if (open) { setOwnerId(currentOwnerId); guard.clear(); }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, currentOwnerId]);
  return (
    <Dialog open={open} onOpenChange={(o) => { if (!o && !busy) onClose(); }}>
      <DialogContent className="max-w-md">
        <DialogHeader><DialogTitle>{currentOwnerId ? 'Reassign' : 'Assign'}</DialogTitle></DialogHeader>
        <label htmlFor="reassign-owner" className="mb-1 block text-xs font-medium text-muted-foreground">Assign to</label>
        <div {...guard.markGroup('owner')} id="reassign-owner">
          <StaffingOwnerPicker value={ownerId} onChange={(id) => setOwnerId(id)} />
        </div>
        <FieldError guard={guard} field="owner" />
        <div className="mt-6 flex justify-end gap-3">
          <button onClick={onClose} disabled={busy} className="rounded-lg border border-border px-4 py-2 text-sm hover:bg-accent">Cancel</button>
          <button disabled={busy}
            onClick={async () => {
              // rule 12: ONE refusal mechanism. A bare toast says WHAT is
              // wrong and never WHERE — on a dialog with one field that is
              // survivable, but it is the habit that produces it on a form
              // with six.
              if (!ownerId) { guard.block('owner', 'Pick a person.'); return; }
              setBusy(true);
              try { await onSave(ownerId); onClose(); } catch (err) { toast.error(formatApiError(err, 'Could not reassign')); } finally { setBusy(false); }
            }}
            className="rounded-lg gradient-primary px-4 py-2 text-sm font-medium text-primary-foreground shadow-glow disabled:opacity-50">
            Save
          </button>
        </div>
      </DialogContent>
    </Dialog>
  );
};

export default StaffingLeads;
