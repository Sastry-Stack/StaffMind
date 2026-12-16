/**
 * Contacts — the Staffing view of the ONE Contacts destination (V1 screens
 * 3a list · 3b detail). The people we talk to; a Hiring manager flag marks
 * those who can open positions. Last contact and next follow-up keep anyone
 * from being forgotten.
 */
import { useCallback, useState } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import {
  CalendarCheck, CalendarClock, CheckCircle2, ClipboardList, GitBranch, IdCard, Mail, Pencil, Phone, Plus, Download, Upload,
  UserCheck, Users, Zap,
} from 'lucide-react';
import { EntityGrid, MetricCard, type Column } from '@/components/enterprise';
import { ImportDataModal } from '@/components/shared/ImportDataModal';
import { LogActivityModal } from '@/components/LogActivityModal';
import { RemoteBoundary } from '@/lib/api/RemoteBoundary';
import { useRemoteData } from '@/lib/api/useRemoteData';
import {
  Contacts as ContactsApi, Staffing, StaffingScreens, type StaffingContactStats,
} from '@/lib/api/endpoints';
import { cn } from '@/lib/utils';
import { StaffingContactDialog, StaffingLeadDialog } from '@/components/staffing/StaffingForms';
import {
  ActivityFeed, Avatar, Crumbs, LeadPill, MetaItem, Panel, Pill, ReqPill, agoLong, shortDate,
} from '@/components/staffing/StaffingUI';
import { MoneyCards, profitLabel } from '@/components/staffing/staffingMoney';
import { BriefButton } from '@/components/research/BriefButton';
import { NewsCard } from '@/components/research/NewsCard';
import { Field } from '@/components/staffing/staffingShared';

type ContactRow = Record<string, unknown> & {
  id: string;
  first_name?: string | null;
  last_name?: string | null;
  email?: string | null;
  phone?: string | null;
  title?: string | null;
  account_id?: string | null;
  account_name?: string | null;
  contact_department?: string | null;
  is_hiring_manager?: boolean;
  location?: string | null;
  reports_to?: string | null;
  team_size?: string | null;
  hires_for?: string | null;
  contact_source?: string | null;
  next_follow_up_on?: string | null;
  next_follow_up_note?: string | null;
  stats?: StaffingContactStats;
};

const fullName = (c: ContactRow) => `${c.first_name ?? ''} ${c.last_name ?? ''}`.trim() || c.email || 'Contact';

const StaffingContacts = () => {
  const [params, setParams] = useSearchParams();
  const contactId = params.get('contact_id');
  const open = useCallback((id: string | null) => {
    setParams((prev) => {
      const p = new URLSearchParams(prev);
      if (id) p.set('contact_id', id); else p.delete('contact_id');
      return p;
    });
  }, [setParams]);
  return contactId ? <ContactDetail id={contactId} onBack={() => open(null)} /> : <ContactList onOpen={open} />;
};

// ─── List (3a) ───────────────────────────────────────────────────────────────

const ContactList = ({ onOpen }: { onOpen: (id: string) => void }) => {
  const [showCreate, setShowCreate] = useState(false);
  const [showImport, setShowImport] = useState(false);
  // Defaults OFF. A page called "Contacts" that silently shows a subset is a
  // page disagreeing with itself: the card above read 17 while the grid said
  // 16, and nothing on screen explained the gap except a chip that looks like
  // something you turned on. The filter stays — it is useful — it just no
  // longer applies itself.
  const [hmOnly, setHmOnly] = useState(false);
  const [gridKey, setGridKey] = useState(0);
  const sum = useRemoteData(['staffing', 'sum-contacts', gridKey], () => StaffingScreens.contactsSummary(), { isEmpty: () => false });
  const s = sum.status === 'ok' ? sum.data : null;

  const columns: Column<ContactRow>[] = [
    {
      key: 'name', header: 'Contact', sortKey: 'name', exportField: 'first_name', maxWidthPx: 240,
      cell: (r) => (
        <div className="flex min-w-0 items-center gap-2">
          <Avatar name={fullName(r)} />
          <div className="min-w-0">
            <div className="truncate font-medium text-foreground">{fullName(r)}</div>
            <div className="truncate text-xs text-muted-foreground">{r.title ?? '—'}</div>
          </div>
        </div>
      ),
    },
    { key: 'account', header: 'Account', sortKey: 'account', exportField: 'account_name', cell: (r) => r.account_name ?? '—' },
    { key: 'dept', header: 'Department', exportField: 'contact_department', cell: (r) => r.contact_department ?? '—' },
    { key: 'role', header: 'Role', exportField: 'is_hiring_manager',
      cell: (r) => (r.is_hiring_manager ? <Pill tone="violet">Hiring manager</Pill> : <span className="text-xs text-muted-foreground">Contact</span>) },
    { key: 'open_leads', header: 'Open leads', align: 'right', cell: (r) => <span className="tabular-nums">{r.stats?.open_leads ?? '…'}</span> },
    { key: 'reqs', header: 'Opps', align: 'right', cell: (r) => <span className="tabular-nums">{r.stats?.requirements ?? '…'}</span> },
    { key: 'won', header: 'Won', align: 'right', cell: (r) => <span className="tabular-nums">{r.stats?.won ?? '…'}</span> },
    { key: 'last', header: 'Last contact', cell: (r) => (r.stats ? agoLong(r.stats.last_contact_at) : '…') },
    { key: 'follow', header: 'Follow-up', exportField: 'next_follow_up_on', cell: (r) => shortDate(r.next_follow_up_on) },
  ];

  const mapParams = (f: { q: string; sort: string; order: string }) => ({
    q: f.q || undefined, sort: f.sort, order: f.order, is_hiring_manager: hmOnly ? true : undefined,
  });

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center gap-3">
        <span className="flex h-9 w-9 items-center justify-center rounded-lg bg-primary/10 text-primary"><Users className="h-5 w-5" /></span>
        <div>
          <h1 className="text-lg font-semibold">Contacts</h1>
          <p className="text-sm text-muted-foreground">People at our accounts — hiring managers are the ones who open positions</p>
        </div>
        <div className="ml-auto flex gap-2">
          <button onClick={() => setShowImport(true)} className="inline-flex items-center gap-1.5 rounded-lg border border-border bg-card px-3 py-1.5 text-sm font-medium hover:bg-accent"><Download className="h-4 w-4" /> Import</button>
          <button onClick={() => setShowCreate(true)} className="inline-flex items-center gap-1.5 rounded-lg gradient-primary px-3.5 py-1.5 text-sm font-medium text-primary-foreground shadow-glow"><Plus className="h-4 w-4" /> New Contact</button>
        </div>
      </div>
      <div className="grid grid-cols-2 gap-3 lg:grid-cols-5">
        <MetricCard icon={Users} tone="primary" label="Contacts" value={s?.contacts ?? '…'} sublabel={`across ${s?.accounts ?? 0} accounts`} />
        <MetricCard icon={UserCheck} tone="info" label="Hiring managers" value={s?.hiring_managers ?? '…'} sublabel="flagged contacts" />
        <MetricCard icon={Zap} tone="info" label="On an open lead" value={s?.hm_on_open_lead ?? '…'} sublabel="hiring managers" />
        <MetricCard icon={ClipboardList} tone="success" label="On an open opportunity" value={s?.hm_on_open_requirement ?? '…'} sublabel="hiring managers" />
        <MetricCard icon={CalendarClock} tone="warning" label={`Not contacted ${s?.not_contacted_days ?? 30}d+`} value={s?.hm_not_contacted ?? '…'} sublabel="hiring managers" />
      </div>
      <EntityGrid<ContactRow>
        key={`${gridKey}-${hmOnly}`}
        queryKey={['staffing-contacts', 'grid', hmOnly]}
        countLabel="contacts"
        savedViewsEntity="staffing_contacts"
        savedViewsNoun="contacts"
        fetchPage={async (f) => {
          const r = await ContactsApi.list({ page: f.page, page_size: f.pageSize, ...mapParams(f) });
          const rows = (r.items ?? []) as ContactRow[];
          const stats = await StaffingScreens.contactStats(rows.map((x) => x.id));
          return { rows: rows.map((x) => ({ ...x, stats: stats[x.id] })), total: r.total ?? 0 };
        }}
        exportDataset="contacts"
        exportIcon={Upload}
        exportParams={(f) => mapParams(f)}
        toolbarActions={
          <button onClick={() => setHmOnly((v) => !v)} aria-pressed={hmOnly} data-testid="hm-only"
            className={cn('inline-flex items-center gap-1.5 rounded-full border px-2.5 py-1 text-xs font-medium',
              hmOnly ? 'border-primary bg-primary/10 text-primary' : 'border-border bg-background hover:bg-accent')}>
            <UserCheck className="h-3.5 w-3.5" /> Hiring managers only
          </button>
        }
        columns={columns}
        rowKey={(r) => r.id}
        onRowClick={(r) => onOpen(r.id)}
        defaultSort={{ key: 'name', order: 'asc' }}
        searchPlaceholder="Filter contacts…"
        emptyTitle={hmOnly ? 'No hiring managers yet' : 'No contacts yet'}
        emptyMessage="Add the people you work with at each client — mark the ones who open positions as hiring managers."
      />
      <StaffingContactDialog open={showCreate} onClose={() => setShowCreate(false)}
        onSaved={(id) => { setGridKey((k) => k + 1); sum.retry(); if (id) onOpen(id); }} />
      <ImportDataModal open={showImport} onClose={() => setShowImport(false)} entityType="contact" entityLabel="contacts"
        onImported={() => { setGridKey((k) => k + 1); sum.retry(); }} />
    </div>
  );
};

// ─── Detail (3b) ─────────────────────────────────────────────────────────────

const ContactDetail = ({ id, onBack }: { id: string; onBack: () => void }) => {
  const [k, setK] = useState(0);
  const state = useRemoteData(['staffing', 'contact', id, k], async () => {
    const [c, stats] = await Promise.all([ContactsApi.get(id), StaffingScreens.contactStats([id])]);
    return { ...(c as ContactRow), stats: stats[id] } as ContactRow;
  }, { isEmpty: () => false });
  return (
    <div className="space-y-4">
      <Crumbs section="Contacts" current={state.status === 'ok' ? fullName(state.data) : '…'} onBack={onBack} />
      <RemoteBoundary state={state}>
        {(c) => <ContactBody contact={c} refreshKey={k} reload={() => setK((x) => x + 1)} />}
      </RemoteBoundary>
    </div>
  );
};

const ContactBody = ({ contact, refreshKey, reload }: { contact: ContactRow; refreshKey: number; reload: () => void }) => {
  const [edit, setEdit] = useState(false);
  const [newLead, setNewLead] = useState(false);
  const [logOpen, setLogOpen] = useState(false);
  const hm = Boolean(contact.is_hiring_manager);
  const st = contact.stats;
  const leads = useRemoteData(['staffing', 'hm-leads', contact.id, refreshKey],
    () => Staffing.leads({ hiring_manager_contact_id: contact.id, page_size: 50, sort: 'created', order: 'asc' }), { isEmpty: () => false });
  const leadRows = leads.status === 'ok' ? leads.data.items : [];
  const reqs = useRemoteData(['staffing', 'hm-reqs', contact.id, refreshKey],
    () => Staffing.requirements({ hiring_manager_contact_id: contact.id, page_size: 100, sort: 'created', order: 'asc' }),
    { isEmpty: () => false });
  const reqRows = reqs.status === 'ok' ? reqs.data.items : [];
  const btn = 'inline-flex items-center gap-1.5 rounded-lg border border-border bg-card px-3 py-1.5 text-sm hover:bg-accent';

  return (
    <>
      <div className="flex flex-wrap items-start gap-4 rounded-xl border border-border bg-card p-4">
        <span className="flex h-10 w-10 shrink-0 items-center justify-center rounded-lg bg-emerald-600 text-sm font-bold text-white">
          {fullName(contact).split(/\s+/).map((p) => p[0]).slice(0, 2).join('').toUpperCase()}
        </span>
        <div className="min-w-0 flex-1">
          <h1 className="text-lg font-semibold">{fullName(contact)}</h1>
          <div className="mt-0.5 flex flex-wrap gap-x-3 gap-y-1">
            <MetaItem label="Title">{contact.title ?? '—'}</MetaItem>
            <MetaItem label="Account">
              {contact.account_id ? <Link to={`/accounts?account_id=${contact.account_id}`} className="text-primary hover:underline">{contact.account_name ?? 'Open'}</Link> : '—'}
            </MetaItem>
            <MetaItem label="Department">{contact.contact_department ?? '—'}</MetaItem>
          </div>
          <div className="mt-2 flex flex-wrap gap-1.5">
            {hm && <Pill tone="violet"><UserCheck className="mr-1 h-3 w-3" />Hiring manager</Pill>}
            <Pill tone="green">Active</Pill>
            {contact.location && <Pill>{contact.location}</Pill>}
          </div>
        </div>
        <div className="flex flex-wrap gap-2">
          <BriefButton kind="contacts" id={contact.id} className={btn} />
          <button onClick={() => setEdit(true)} className={btn}><Pencil className="h-3.5 w-3.5" /> Edit</button>
          {contact.email && <a href={`mailto:${contact.email}`} className={btn}><Mail className="h-3.5 w-3.5" /> Email</a>}
          <button onClick={() => setLogOpen(true)} className={btn}><Phone className="h-3.5 w-3.5" /> Log activity</button>
          {contact.account_id && (
            <button onClick={() => setNewLead(true)} className="inline-flex items-center gap-1.5 rounded-lg gradient-primary px-3 py-1.5 text-sm font-medium text-primary-foreground shadow-glow"><Zap className="h-3.5 w-3.5" /> New lead</button>
          )}
        </div>
      </div>

      <div className="grid grid-cols-2 gap-3 lg:grid-cols-5">
        <MetricCard icon={Zap} tone="info" label="Leads" value={st?.leads ?? 0}
          sublabel={leadRows.length
            ? `${leadRows.filter((l) => l.status === 'closed_won').length} closed won · ${st?.open_leads ?? 0} open`
            : undefined} />
        <MetricCard icon={ClipboardList} tone="primary" label="Opportunities" value={st?.requirements ?? 0} sublabel={`${st?.positions ?? 0} positions`} />
        <MetricCard icon={CheckCircle2} tone="success" label="Positions won" value={st?.won ?? 0} />
        <MetricCard icon={CalendarClock} tone="warning" label="Last contact" value={agoLong(st?.last_contact_at)} />
        <MetricCard icon={CalendarCheck} tone="primary" label="Next follow-up" value={contact.next_follow_up_on ? shortDate(contact.next_follow_up_on) : '—'} />
      </div>
      {contact.is_hiring_manager && <MoneyCards money={st?.money} scope={`hm=${contact.id}`} />}

      <div className="grid gap-3 lg:grid-cols-3">
        <Panel title="Contact details" icon={IdCard}>
          <Field label="Email">{contact.email ? <a href={`mailto:${contact.email}`} className="text-primary hover:underline">{contact.email}</a> : '—'}</Field>
          <Field label="Phone">{contact.phone ?? '—'}</Field>
          <Field label="Reports to">{contact.reports_to ?? '—'}</Field>
          <Field label="Team size">{contact.team_size ?? '—'}</Field>
          <Field label="Hires for">{contact.hires_for ?? '—'}</Field>
          <Field label="Source">{contact.contact_source ?? '—'}</Field>
        </Panel>
        <Panel title="Leads and opportunities" icon={GitBranch}>
          {leads.status === 'loading' || reqs.status === 'loading' ? (
            <p className="py-2 text-sm text-muted-foreground">Loading…</p>
          ) : leadRows.length === 0 && reqRows.length === 0 ? (
            <p className="py-2 text-sm text-muted-foreground">Nothing linked to {contact.first_name ?? 'this contact'} yet.</p>
          ) : (
            <ul className="divide-y divide-border/60">
              {leadRows.map((l) => (
                <li key={l.id} className="flex items-center gap-2 py-2">
                  <div className="min-w-0 flex-1">
                    <Link to={`/leads?lead_id=${l.id}`} className="font-medium hover:text-primary hover:underline">{l.subject}</Link>
                    <div className="text-xs text-muted-foreground">Lead · {l.staffing_type_short ?? '—'} · {l.owner_name ?? 'Not assigned'} · {shortDate(l.created_at)}</div>
                  </div>
                  <LeadPill status={l.status} label={l.status_label} />
                </li>
              ))}
              {reqRows.map((r) => (
                <li key={r.id} className="flex items-center gap-2 py-2">
                  <div className="min-w-0 flex-1">
                    <Link to={`/requirements?requirement_id=${r.id}`} className="font-medium hover:text-primary hover:underline">{r.title} ×{r.positions_total}</Link>
                    <div className="text-xs text-muted-foreground">Opportunity · {r.staffing_type_short ?? '—'} · won {r.positions_won}{r.positions_lost ? `, lost ${r.positions_lost}` : ''}</div>
                  </div>
                  <span className="whitespace-nowrap text-xs tabular-nums text-emerald-700 dark:text-emerald-400" title="Profit">{profitLabel(r)}</span>
                  <ReqPill status={r.status} />
                </li>
              ))}
            </ul>
          )}
        </Panel>
        <Panel title="Activity">
          <ActivityFeed kind="contact" id={contact.id} refreshKey={refreshKey} />
        </Panel>
      </div>
      {/* News on the contact's company; renders only while research is on. */}
      <NewsCard compact kind="contacts" recordId={contact.id} />

      <StaffingContactDialog open={edit} onClose={() => setEdit(false)} contact={contact} onSaved={reload} />
      <StaffingLeadDialog open={newLead} onClose={() => setNewLead(false)} defaultAccountId={contact.account_id ?? undefined}
        defaultHiringManagerId={hm ? contact.id : undefined} onSaved={reload} />
      <LogActivityModal open={logOpen} onClose={() => setLogOpen(false)} contactId={contact.id}
        accountId={contact.account_id ?? undefined} anchorLabel={fullName(contact)} onLogged={reload} />
    </>
  );
};

export default StaffingContacts;
