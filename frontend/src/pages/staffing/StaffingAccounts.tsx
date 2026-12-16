/**
 * Accounts — the Staffing view of the ONE Accounts destination (V1 screens
 * 2a list · 2b detail). Accounts are the shared list of client companies —
 * not assigned to anyone; leads are created from here.
 *
 * Reads/writes go through the SAME /accounts API as Services (the division
 * partition keeps the books apart); the Staffing columns come from
 * GET /staffing/stats/accounts for the rows on the page, so the list stays
 * server-paginated.
 */
import { useCallback, useMemo, useState, type ReactNode } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import {
  Briefcase, Building, CalendarCheck, CalendarClock, CheckCircle2, FolderKanban, Handshake, Hourglass, UserCheck, ClipboardList, FileSignature, Phone, Plus, Download, Upload, UserPlus, Users, X, Zap, Pencil,
} from 'lucide-react';
import { EntityGrid, MetricCard, type Column, type FacetConfig } from '@/components/enterprise';
import { ImportDataModal } from '@/components/shared/ImportDataModal';
import { LogActivityModal } from '@/components/LogActivityModal';
import { RemoteBoundary } from '@/lib/api/RemoteBoundary';
import { useRemoteData } from '@/lib/api/useRemoteData';
import {
  Accounts as AccountsApi, Contacts as ContactsApi, Staffing, StaffingScreens, type StaffingAccountStats,
  type StaffingAccountPlacements,
} from '@/lib/api/endpoints';
import { cn } from '@/lib/utils';
import { StaffingAccountDialog, StaffingContactDialog, StaffingLeadDialog, AGREEMENT_OPTIONS } from '@/components/staffing/StaffingForms';
import {
  ActivityFeed, AgreementPill, Avatar, Crumbs, LeadPill, MetaItem, Panel, Pill, ReqPill, agoLong, agoShort, daysAgo, shortDate,
} from '@/components/staffing/StaffingUI';
import { MoneyCards, billLabel, fmtMoney, profitLabel } from '@/components/staffing/staffingMoney';
import { AccountBriefSnippet } from '@/components/research/AccountBriefSnippet';
import { BriefButton } from '@/components/research/BriefButton';
import { NewsCard } from '@/components/research/NewsCard';
import { useResearchEnabled } from '@/lib/useOrgSettings';
import { FollowPill, fetchFollowStatus } from '@/components/research/FollowPill';
import type { AccountResearchStatus } from '@/lib/api/endpoints';

type AccountRow = Record<string, unknown> & {
  id: string;
  name: string;
  industry?: string | null;
  address_city?: string | null;
  address_state?: string | null;
  website?: string | null;
  agreement_status?: string | null;
  agreement_end_date?: string | null;
  stats?: StaffingAccountStats;
  /** Followed / watched by company research; absent when neither, or when research is off. */
  research?: AccountResearchStatus | null;
};

const place = (a: { address_city?: string | null; address_state?: string | null }) =>
  [a.address_city, a.address_state].filter(Boolean).join(', ');

const StaffingAccounts = () => {
  const [params, setParams] = useSearchParams();
  const accountId = params.get('account_id');
  const open = useCallback((id: string | null) => {
    setParams((prev) => {
      const p = new URLSearchParams(prev);
      if (id) p.set('account_id', id); else p.delete('account_id');
      return p;
    });
  }, [setParams]);
  return accountId ? <AccountDetail id={accountId} onBack={() => open(null)} /> : <AccountList onOpen={open} />;
};

// ─── List (2a) ───────────────────────────────────────────────────────────────

const LastActivity = ({ s }: { s?: StaffingAccountStats }) => {
  if (!s) return <span className="text-muted-foreground">…</span>;
  if (!s.last_activity_at) return <span className="text-muted-foreground">Never contacted</span>;
  const d = daysAgo(s.last_activity_at) ?? 0;
  if (s.status === 'dormant') return <span className="text-muted-foreground">No contact in {d} days</span>;
  return <span className="truncate">{s.last_activity_subject} · {agoShort(s.last_activity_at)}</span>;
};

type AccountDrill = '' | 'agreement' | 'dormant' | 'open_leads' | 'open_reqs' | 'leads';

const DRILL_EMPTY: Record<Exclude<AccountDrill, ''>, { title: string; message: string }> = {
  agreement: { title: 'No accounts with an agreement', message: 'No account has an active MSA right now.' },
  dormant: { title: 'No dormant accounts', message: 'Every account has been contacted recently.' },
  open_leads: { title: 'No accounts with open leads', message: 'No account has a lead being worked right now.' },
  open_reqs: { title: 'No accounts with open opportunities', message: 'No account has an open opportunity right now.' },
  // From the Leads page's "Accounts with leads" card (no card of its own here).
  leads: { title: 'No accounts with leads', message: 'No account has a lead yet.' },
};

const DRILLS: readonly AccountDrill[] = ['agreement', 'dormant', 'open_leads', 'open_reqs', 'leads'];

const AccountList = ({ onOpen }: { onOpen: (id: string) => void }) => {
  // The Followed / Watched pill rides along with each page of rows.
  const researchOn = useResearchEnabled();
  const [params] = useSearchParams();
  const [showCreate, setShowCreate] = useState(false);
  const [showImport, setShowImport] = useState(false);
  // Which summary card is drilling the list ('' = none). Each card lists
  // exactly the accounts it counts; clicking the active card clears it.
  const [drill, setDrill] = useState<AccountDrill>(() => {
    if (params.get('dormant') === '1') return 'dormant';
    const d = (params.get('drill') ?? '') as AccountDrill;
    return DRILLS.includes(d) ? d : '';
  });
  const dormant = drill === 'dormant';
  const pick = (d: AccountDrill) => setDrill((cur) => (cur === d ? '' : d));
  const [gridKey, setGridKey] = useState(0);
  const agreementDrill = params.get('agreement') ?? '';
  const sum = useRemoteData(['staffing', 'sum-accounts', gridKey], () => StaffingScreens.accountsSummary(), { isEmpty: () => false });
  const s = sum.status === 'ok' ? sum.data : null;

  const facets: FacetConfig[] = useMemo(() => [
    { key: 'agreement_status', label: 'Agreement', options: AGREEMENT_OPTIONS.map((o) => ({ value: o.value, label: o.label })) },
  ], []);

  const columns: Column<AccountRow>[] = [
    {
      key: 'name', header: 'Account', sortKey: 'name', exportField: 'name', maxWidthPx: 230,
      cell: (r) => (
        <div className="min-w-0">
          <div className="flex min-w-0 items-center gap-1.5">
            <span className="truncate font-medium text-foreground">{r.name}</span>
            <FollowPill status={r.research} />
          </div>
          <div className="truncate text-xs text-muted-foreground">{place(r) || '—'}</div>
        </div>
      ),
    },
    { key: 'agreement', header: 'Agreement', exportField: 'agreement_status',
      cell: (r) => <AgreementPill status={r.agreement_status} state={r.stats?.agreement_state} endDate={r.agreement_end_date} /> },
    { key: 'industry', header: 'Industry', exportField: 'industry', cell: (r) => r.industry ?? '—' },
    { key: 'hm', header: 'Hiring mgrs', align: 'right', cell: (r) => <span className="tabular-nums">{r.stats?.hiring_managers ?? '…'}</span> },
    { key: 'open_leads', header: 'Open leads', align: 'right', cell: (r) => <span className="tabular-nums">{r.stats?.open_leads ?? '…'}</span> },
    { key: 'open_reqs', header: 'Open opps', align: 'right', exportField: 'open_requirements', cell: (r) => <span className="tabular-nums">{r.stats?.open_requirements ?? '…'}</span> },
    { key: 'won', header: 'Won', align: 'right', exportField: 'positions_won', cell: (r) => <span className="tabular-nums">{r.stats?.won ?? '…'}</span> },
    { key: 'last', header: 'Last activity', exportField: 'last_activity_at', maxWidthPx: 240, cell: (r) => <LastActivity s={r.stats} /> },
    { key: 'status', header: 'Status',
      cell: (r) => r.stats ? <Pill tone={r.stats.status === 'dormant' ? 'amber' : 'green'}>{r.stats.status === 'dormant' ? 'Dormant' : 'Active'}</Pill> : null },
  ];

  const mapParams = (f: { q: string; sort: string; order: string; facets: Record<string, string> }) => ({
    q: f.q || undefined, sort: f.sort, order: f.order,
    agreement_status: f.facets.agreement_status || agreementDrill || undefined,
    dormant_days: dormant ? (s?.dormant_after_days ?? 30) : undefined,
    has_agreement: drill === 'agreement' || undefined,
    has_open_leads: drill === 'open_leads' || undefined,
    has_leads: drill === 'leads' || undefined,
    has_open_requirements: drill === 'open_reqs' || undefined,
  });

  const card = (d: AccountDrill, label: string, node: ReactNode) => (
    <button type="button" onClick={() => pick(d)} aria-pressed={drill === d} title={`Show ${label}`}
      className={cn('rounded-lg text-left outline-none focus-visible:ring-2 focus-visible:ring-primary',
        drill === d && 'ring-2 ring-primary')}>
      {node}
    </button>
  );

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center gap-3">
        <span className="flex h-9 w-9 items-center justify-center rounded-lg bg-primary/10 text-primary"><Building className="h-5 w-5" /></span>
        <div>
          <h1 className="text-lg font-semibold">Accounts</h1>
          <p className="text-sm text-muted-foreground">The list of companies — leads are created from here</p>
        </div>
        <div className="ml-auto flex gap-2">
          <button onClick={() => setShowImport(true)} className="inline-flex items-center gap-1.5 rounded-lg border border-border bg-card px-3 py-1.5 text-sm font-medium hover:bg-accent"><Download className="h-4 w-4" /> Import</button>
          <button onClick={() => setShowCreate(true)} className="inline-flex items-center gap-1.5 rounded-lg gradient-primary px-3.5 py-1.5 text-sm font-medium text-primary-foreground shadow-glow"><Plus className="h-4 w-4" /> New Account</button>
        </div>
      </div>
      <div className="grid grid-cols-2 gap-3 lg:grid-cols-5">
        <button type="button" onClick={() => setDrill('')} title="Show all accounts"
          className="rounded-lg text-left outline-none focus-visible:ring-2 focus-visible:ring-primary">
          <MetricCard icon={Building} tone="primary" label="Total accounts" value={s?.total ?? '…'} sublabel="all staffing companies" />
        </button>
        {card('agreement', 'accounts with an agreement',
          <MetricCard icon={FileSignature} tone="success" label="With agreement" value={s?.with_agreement ?? '…'} sublabel="MSA in place" />)}
        {card('dormant', 'dormant accounts',
          <MetricCard icon={CalendarClock} tone="warning" label={`Not reached out ${s?.dormant_after_days ?? 30}d`} value={s?.dormant ?? '…'} sublabel="dormant accounts" />)}
        {card('open_leads', 'accounts with open leads',
          <MetricCard icon={Zap} tone="info" label="With open leads" value={s?.with_open_leads ?? '…'} sublabel="being worked now" />)}
        {card('open_reqs', 'accounts with open opportunities',
          <MetricCard icon={ClipboardList} tone="primary" label="With open opportunities" value={s?.with_open_requirements ?? '…'} sublabel={`${s?.open_positions ?? 0} open positions`} />)}
      </div>
      {drill === 'leads' && (
        <div className="flex items-center gap-2 text-sm" data-testid="leads-drill">
          <span className="inline-flex items-center gap-1.5 rounded-full border border-primary bg-primary/10 px-2.5 py-1 text-xs font-medium text-primary">
            With leads
            <button type="button" onClick={() => setDrill('')} aria-label="Clear the accounts-with-leads filter"
              className="rounded-full hover:opacity-70"><X className="h-3.5 w-3.5" /></button>
          </span>
          <span className="text-xs text-muted-foreground">Accounts with at least one lead, any status</span>
        </div>
      )}

      <EntityGrid<AccountRow>
        key={`${gridKey}-${drill}`}
        queryKey={['staffing-accounts', 'grid', drill, agreementDrill, researchOn]}
        countLabel="accounts"
        savedViewsEntity="staffing_accounts"
        savedViewsNoun="accounts"
        fetchPage={async (f) => {
          const r = await AccountsApi.list({ page: f.page, page_size: f.pageSize, ...mapParams(f) });
          const rows = (r.items ?? []) as AccountRow[];
          const ids = rows.map((x) => x.id);
          const [stats, research] = await Promise.all([
            StaffingScreens.accountStats(ids), fetchFollowStatus(ids, researchOn),
          ]);
          return { rows: rows.map((x) => ({ ...x, stats: stats[x.id], research: research[x.id] })), total: r.total ?? 0 };
        }}
        exportDataset="accounts"
        exportIcon={Upload}
        exportParams={(f) => mapParams(f)}
        facets={facets}
        toolbarActions={
          <button onClick={() => pick('dormant')} aria-pressed={dormant}
            className={cn('inline-flex items-center gap-1.5 rounded-full border px-2.5 py-1 text-xs font-medium',
              dormant ? 'border-amber-500 bg-amber-500/10 text-amber-700 dark:text-amber-300' : 'border-border bg-background hover:bg-accent')}>
            Dormant <span className="tabular-nums">{s?.dormant ?? ''}</span>
          </button>
        }
        columns={columns}
        rowKey={(r) => r.id}
        onRowClick={(r) => onOpen(r.id)}
        defaultSort={{ key: 'name', order: 'asc' }}
        searchPlaceholder="Filter accounts…"
        emptyTitle={drill ? DRILL_EMPTY[drill].title : 'No accounts yet'}
        emptyMessage={drill ? DRILL_EMPTY[drill].message : 'Add the client companies Staffing works with.'}
      />

      <StaffingAccountDialog open={showCreate} onClose={() => setShowCreate(false)}
        onSaved={(id) => { setGridKey((k) => k + 1); sum.retry(); if (id) onOpen(id); }} />
      <ImportDataModal open={showImport} onClose={() => setShowImport(false)} entityType="account" entityLabel="accounts"
        onImported={() => { setGridKey((k) => k + 1); sum.retry(); }} />
    </div>
  );
};

// ─── Detail (2b) ─────────────────────────────────────────────────────────────

const AccountDetail = ({ id, onBack }: { id: string; onBack: () => void }) => {
  const [k, setK] = useState(0);
  const researchOn = useResearchEnabled();
  const state = useRemoteData(['staffing', 'account', id, k, researchOn], async () => {
    const [a, stats, research] = await Promise.all([
      AccountsApi.get(id), StaffingScreens.accountStats([id]), fetchFollowStatus([id], researchOn),
    ]);
    return { ...(a as AccountRow), stats: stats[id], research: research[id] } as AccountRow;
  }, { isEmpty: () => false });
  return (
    <div className="space-y-4">
      <Crumbs section="Accounts" current={state.status === 'ok' ? state.data.name : '…'} onBack={onBack} />
      <RemoteBoundary state={state}>
        {(a) => <AccountBody account={a} refreshKey={k} reload={() => setK((x) => x + 1)} />}
      </RemoteBoundary>
    </div>
  );
};

const AccountBody = ({ account, refreshKey, reload }: { account: AccountRow; refreshKey: number; reload: () => void }) => {
  const [edit, setEdit] = useState(false);
  const [newContact, setNewContact] = useState(false);
  const [newLead, setNewLead] = useState(false);
  const [logOpen, setLogOpen] = useState(false);
  const st = account.stats;
  const contacts = useRemoteData(['staffing', 'acct-contacts', account.id, refreshKey],
    () => ContactsApi.list({ account_id: account.id, page_size: 100, sort: 'name', order: 'asc' }), { isEmpty: () => false });
  const leads = useRemoteData(['staffing', 'acct-leads', account.id, refreshKey],
    () => Staffing.leads({ account_id: account.id, page_size: 50 }), { isEmpty: () => false });
  const reqs = useRemoteData(['staffing', 'acct-reqs', account.id, refreshKey],
    () => Staffing.requirements({ account_id: account.id, page_size: 50, sort: 'created', order: 'asc' }), { isEmpty: () => false });
  const contactRows = contacts.status === 'ok' ? ((contacts.data.items ?? []) as Record<string, unknown>[]) : [];
  const sorted = [...contactRows].sort((a, b) => Number(Boolean(b.is_hiring_manager)) - Number(Boolean(a.is_hiring_manager)));
  const leadRows = leads.status === 'ok' ? leads.data.items : [];
  const reqRows = reqs.status === 'ok' ? reqs.data.items : [];
  const btn = 'inline-flex items-center gap-1.5 rounded-lg border border-border bg-card px-3 py-1.5 text-sm hover:bg-accent';
  const researchOn = useResearchEnabled();

  return (
    <>
      <div className="flex flex-wrap items-start gap-4 rounded-xl border border-border bg-card p-4">
        <span className="flex h-10 w-10 shrink-0 items-center justify-center rounded-lg gradient-primary text-base font-bold text-primary-foreground">
          {account.name.slice(0, 1).toUpperCase()}
        </span>
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-2">
            <h1 className="text-lg font-semibold">{account.name}</h1>
            <FollowPill status={account.research} />
          </div>
          <div className="mt-0.5 flex flex-wrap gap-x-3 gap-y-1">
            <MetaItem label="Industry">{account.industry ?? '—'}</MetaItem>
            <MetaItem label="HQ">{place(account) || '—'}</MetaItem>
            <MetaItem label="Website">{account.website ?? '—'}</MetaItem>
          </div>
          <div className="mt-2 flex flex-wrap gap-1.5">
            <AgreementPill status={account.agreement_status} state={st?.agreement_state} endDate={account.agreement_end_date} long />
            {st && <Pill tone={st.status === 'dormant' ? 'amber' : 'green'}>{st.status === 'dormant' ? 'Dormant' : 'Active'}</Pill>}
          </div>
        </div>
        <div className="flex flex-wrap gap-2">
          <BriefButton kind="accounts" id={account.id} className={btn} />
          <button onClick={() => setEdit(true)} className={btn}><Pencil className="h-3.5 w-3.5" /> Edit</button>
          <button onClick={() => setLogOpen(true)} className={btn}><Phone className="h-3.5 w-3.5" /> Log activity</button>
          <button onClick={() => setNewContact(true)} className={btn}><UserPlus className="h-3.5 w-3.5" /> Add contact</button>
          <button onClick={() => setNewLead(true)} className="inline-flex items-center gap-1.5 rounded-lg gradient-primary px-3 py-1.5 text-sm font-medium text-primary-foreground shadow-glow"><Zap className="h-3.5 w-3.5" /> New lead</button>
        </div>
      </div>

      <div className="grid grid-cols-2 gap-3 lg:grid-cols-5">
        <MetricCard icon={Users} tone="primary" label="Hiring managers" value={st?.hiring_managers ?? 0} />
        <MetricCard icon={Zap} tone="info" label="Leads" value={st?.leads_total ?? 0}
          sublabel={`${st?.open_leads ?? 0} open, ${st?.converted_leads ?? 0} closed won`} />
        <MetricCard icon={ClipboardList} tone="primary" label="Opportunities" value={st?.requirements ?? 0} sublabel={`${st?.positions ?? 0} positions`} />
        <MetricCard icon={CheckCircle2} tone="success" label="Won · lost" value={`${st?.won ?? 0} · ${st?.lost ?? 0}`} />
        <MetricCard icon={CalendarClock} tone="warning" label="Last contact" value={agoLong(st?.last_activity_at)} />
      </div>
      <PlacementFigures accountId={account.id} refreshKey={refreshKey} />
      <MoneyCards money={st?.money} scope={`account=${account.id}`} />
      {/* Company research: what the company does, its figures and its news.
          Renders nothing while research is off for this division. */}
      {researchOn && (
        <div className="grid gap-3 lg:grid-cols-2">
          <AccountBriefSnippet accountId={account.id} />
          <NewsCard compact kind="accounts" recordId={account.id} />
        </div>
      )}

      <div className="grid gap-3 lg:grid-cols-3">
        <Panel title="Leads from this account" icon={Zap}
          action={<button onClick={() => setNewLead(true)} className="rounded-md border border-border px-2 py-0.5 text-xs font-semibold hover:bg-accent">+ New lead</button>}>
          {leads.status === 'loading' ? <p className="py-2 text-sm text-muted-foreground">Loading…</p> : leadRows.length === 0 ? <p className="py-2 text-sm text-muted-foreground">No leads yet.</p> : (
            <ul className="divide-y divide-border/60">
              {leadRows.map((l) => (
                <li key={l.id} className="flex items-center gap-2 py-2">
                  <div className="min-w-0 flex-1">
                    <Link to={`/leads?lead_id=${l.id}`} className="font-medium text-foreground hover:text-primary hover:underline">{l.subject}</Link>
                    <div className="truncate text-xs text-muted-foreground">
                      {[l.staffing_type_short ?? l.staffing_type_label, l.hiring_manager_name ?? 'hiring manager not known', l.owner_name ?? 'Not assigned'].join(' · ')}
                    </div>
                  </div>
                  <LeadPill status={l.status} label={l.status_label} />
                </li>
              ))}
            </ul>
          )}
          <h3 className="mt-4 mb-1 inline-flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wide text-muted-foreground"><ClipboardList className="h-3.5 w-3.5" /> Opportunities</h3>
          {reqs.status === 'loading' ? <p className="py-2 text-sm text-muted-foreground">Loading…</p> : reqRows.length === 0 ? <p className="py-2 text-sm text-muted-foreground">No opportunities yet.</p> : (
            <ul className="divide-y divide-border/60">
              {reqRows.map((r) => (
                <li key={r.id} className="flex items-center gap-2 py-2">
                  <div className="min-w-0 flex-1">
                    <Link to={`/requirements?requirement_id=${r.id}`} className="font-medium text-foreground hover:text-primary hover:underline">{r.title} ×{r.positions_total}</Link>
                    <div className="text-xs text-muted-foreground">{r.staffing_type_short ?? r.staffing_type_label} · won {r.positions_won}, lost {r.positions_lost}</div>
                  </div>
                  <span className="whitespace-nowrap text-right text-xs tabular-nums" title="Bill rate · profit">
                    <span className="block text-foreground">{billLabel(r)}</span>
                    <span className="block text-emerald-700 dark:text-emerald-400">{profitLabel(r)}</span>
                  </span>
                  <ReqPill status={r.status} />
                </li>
              ))}
            </ul>
          )}
        </Panel>
        <Panel title="Contacts & hiring managers" icon={Users}>
          {contacts.status === 'loading' ? <p className="py-2 text-sm text-muted-foreground">Loading…</p> : sorted.length === 0 ? <p className="py-2 text-sm text-muted-foreground">No contacts yet — add the hiring managers first.</p> : (
            <ul className="divide-y divide-border/60">
              {sorted.map((c) => {
                const name = `${c.first_name ?? ''} ${c.last_name ?? ''}`.trim();
                return (
                  <li key={String(c.id)} className="flex items-center gap-3 py-2">
                    <Avatar name={name} size="md" />
                    <div className="min-w-0">
                      <div className="flex flex-wrap items-center gap-1.5">
                        <Link to={`/contacts?contact_id=${c.id}`} className="font-medium hover:text-primary hover:underline">{name}</Link>
                        {c.is_hiring_manager ? <Pill tone="violet">Hiring manager</Pill> : c.contact_department ? <Pill>{String(c.contact_department)}</Pill> : null}
                      </div>
                      <div className="truncate text-xs text-muted-foreground">{String(c.title ?? '—')}</div>
                    </div>
                  </li>
                );
              })}
            </ul>
          )}
        </Panel>
        <Panel title="Activity">
          <ActivityFeed kind="account" id={account.id} refreshKey={refreshKey} />
        </Panel>
      </div>

      <StaffingAccountDialog open={edit} onClose={() => setEdit(false)} account={account} onSaved={reload} />
      <StaffingContactDialog open={newContact} onClose={() => setNewContact(false)} defaultAccountId={account.id} onSaved={reload} />
      <StaffingLeadDialog open={newLead} onClose={() => setNewLead(false)} defaultAccountId={account.id} onSaved={reload} />
      <LogActivityModal open={logOpen} onClose={() => setLogOpen(false)} accountId={account.id} anchorLabel={account.name} onLogged={reload} />
    </>
  );
};

// ─── Placement & recency figures (0113) ──────────────────────────────────────

/** "N days ago" from the SERVER's day count — never re-derived here. */
const daysLabel = (d: number | null) =>
  d === null ? '' : d === 0 ? 'today' : d === 1 ? '1 day ago' : `${d} days ago`;

/** A weekly gross-profit line; an unknown figure says so rather than "$0". */
const perWeek = (n: number | null) => (n === null ? 'GP not known (no rates)' : `${fmtMoney(n)} / week GP`);

/**
 * The account's working book, as the server counts it
 * (`GET /staffing/accounts/{id}/placements`): when it last interviewed and
 * started someone, who is working there now and what rolls off soon. Every
 * figure and money amount comes from the server; this only lays it out.
 * Re-reads with the page (`refreshKey`) — Log activity bumps it.
 */
export const PlacementFigures = ({ accountId, refreshKey }: { accountId: string; refreshKey: number }) => {
  const state = useRemoteData(['staffing', 'acct-placements', accountId, refreshKey],
    () => Staffing.accountPlacements(accountId), { isEmpty: () => false });
  if (state.status === 'loading') {
    return <p className="text-sm text-muted-foreground" data-testid="placements-loading">Loading placement figures…</p>;
  }
  if (state.status !== 'ok' && state.status !== 'partial') {
    // A failed read says so: zeros here would read as "nobody working", which
    // is a claim, not an absence.
    return (
      <div role="alert" className="flex flex-wrap items-center gap-2 rounded-xl border border-border bg-card px-4 py-3 text-sm text-muted-foreground">
        Couldn't load this account's placement figures.
        <button type="button" onClick={() => { void state.retry(); }} className="text-primary hover:underline">Try again</button>
      </div>
    );
  }
  const p: StaffingAccountPlacements = state.data;
  const sowSub = [
    p.sow_profit_running === null ? 'profit not known' : `${fmtMoney(p.sow_profit_running)} profit`,
    p.sow_last_end ? `ends ${shortDate(p.sow_last_end)}` : null,
  ].filter(Boolean).join(' · ');
  return (
    <div className="grid grid-cols-2 gap-3 lg:grid-cols-6" data-testid="placement-figures">
      <MetricCard icon={CalendarCheck} tone="info" label="Last interview"
        value={p.last_interview_on ? shortDate(p.last_interview_on) : 'None yet'}
        sublabel={daysLabel(p.days_since_interview)} />
      <MetricCard icon={Handshake} tone="success" label="Last deal (start)"
        value={p.last_deal_on ? shortDate(p.last_deal_on) : 'None yet'}
        sublabel={daysLabel(p.days_since_deal)} />
      <MetricCard icon={UserCheck} tone="primary" label="Consultants working (T&M + Ent.)"
        value={p.consultants_working} sublabel={perWeek(p.weekly_gp)} />
      <MetricCard icon={Hourglass} tone={p.rolloffs > 0 ? 'warning' : 'neutral'}
        label={`Roll-offs ≤ ${p.rolloff_window_days} days`}
        value={<span className={cn(p.rolloffs > 0 && 'text-amber-700 dark:text-amber-400')}>{p.rolloffs}</span>}
        sublabel={p.rolloffs > 0 ? (
          <span className="flex flex-col gap-0.5">
            {p.rolloff_first_end && <span>end {shortDate(p.rolloff_first_end)}</span>}
            <span>{p.rolloff_weekly_gp === null ? 'GP at stake not known' : `${fmtMoney(p.rolloff_weekly_gp)} / week at stake`}</span>
          </span>
        ) : 'none ending soon'} />
      <MetricCard icon={Briefcase} tone="success" label="Full-Time placements (QTD)"
        value={p.fulltime_placements_qtd}
        sublabel={p.fulltime_fees_qtd === null ? 'fees not known' : `${fmtMoney(p.fulltime_fees_qtd)} hiring fees`} />
      <MetricCard icon={FolderKanban} tone="primary" label="SOW projects running"
        value={p.sow_running} sublabel={p.sow_running > 0 ? sowSub : 'none running'} />
    </div>
  );
};

export default StaffingAccounts;
