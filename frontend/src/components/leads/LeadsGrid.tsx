/**
 * LeadsGrid — the clean Leads listing on the shared enterprise grid.
 * Server-driven keyword + column sort + a Created date-range quick-filter +
 * CSV export. Row → the page's grand Lead detail (via onOpen).
 *
 * Replaces the old client-side board/list that fetched 200 rows and filtered
 * in the browser — the grid now pages on the server (no client-side caps).
 */
import { useEffect, useRef, useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { ExternalLink, Pencil, Trash2, ArrowRight, Check, X } from 'lucide-react';
import { toast } from 'sonner';

import {
  EntityGrid, AmountFacet, AmountFacetBody, decodeAmount, summarizeAmount, TextFilterBody,
  type Column, type GridFilterState,
} from '@/components/enterprise';
import { EntityMultiFacet, describeSelection } from '@/components/enterprise';
import { useRegionFacet } from '@/components/enterprise';
import {
  searchAccountFacet, resolveAccountFacet,
  searchContactFacet, resolveContactFacet,
} from '@/components/pickers';
import { LifecycleStateCell } from '@/components/shared/LifecycleStateCell';
import { ConfirmActionDialog } from '@/components/shared/ConfirmActionDialog';
import { RowActionsMenu, type RowAction } from '@/components/shared/RowActionsMenu';
import { BulkDeleteAction } from '@/components/shared/BulkDeleteAction';
import { InlineEditCell } from '@/components/shared/InlineEditCell';
import { AccountPicker, UserPicker } from '@/components/pickers';
import { LeadEditDrawer } from '@/components/leads/LeadEditDrawer';
import { LeadAnalyticsDrawer } from '@/components/leads/LeadAnalyticsDrawer';
import { Leads as LeadsApi, Users as UsersApi, LeadSources as LeadSourcesApi, type UserDirectoryItem } from '@/lib/api/endpoints';
import { formatApiError } from '@/lib/api/formatError';
import { useInvalidateEntity } from '@/lib/api/useInvalidateEntity';
import { formatCurrency, formatDate, formatDateTime, type Currency } from '@/lib/format';
import { nextStepFor } from '@/lib/leadNextStep';
import { canWriteLeads, isManagerPlus } from '@/lib/roles';
import { useAuth } from '@/contexts/AuthContext';

type Row = {
  id: string;
  subject: string;
  source_channel: string | null;   // nullable since 0073 — a migrated lead may have none
  status: string;
  mql_status: string | null;
  sql_status: string | null;
  converted_opportunity_id: string | null;
  account_id: string | null;
  account_name: string | null;
  /** The owner's id — LeadResponse carries it (schemas/lead.py). Needed by the
   *  inline Owner editor to seed the select; `owner_name` alone can't identify
   *  which directory row is currently selected. */
  owner_user_id: string | null;
  owner_name: string | null;
  /** Region id + resolved name, both already on LeadResponse. A lead's region
   *  is its OWN column (unlike a contact's, which comes from its account).
   *  The wire field is `region_name` — the router builds a dict keyed
   *  "region" but LeadResponse serialises it as `region_name`, so reading
   *  `region` here renders a dash on every row. */
  region_id: string | null;
  region_name: string | null;
  /** THE PERSON ON THIS LEAD, in the two shapes rule 11 allows — and both are
   *  needed, not one. `primary_contact_name` is the LINKED contact (the
   *  existing-account branch); `contact_first_name`/`contact_last_name` are
   *  the person TYPED at capture (the net-new-company branch, and what the
   *  Dynamics import produces). On the current data 87 of 89 leads carry only
   *  the typed shape, so a column that read `primary_contact_name` alone
   *  would render a dash on nearly every row — the same way the Region column
   *  did before it was pointed at the field the wire actually sends. */
  primary_contact_id: string | null;
  primary_contact_name: string | null;
  contact_first_name: string | null;
  contact_last_name: string | null;
  contact_email: string | null;
  estimated_value: string | null;
  currency: string | null;
  created_at: string | null;
  /** Already soft-deleted. Distinct from terminal STATUS: a converted
   *  lead is removed, but a disqualified one may still be live. */
  is_deleted?: boolean;
};

// Glanceable "what does this lead need next" chip — same brain as the hero CTA.
const NEXT_STEP_TONE: Record<string, string> = {
  primary: 'bg-primary/10 text-primary',
  success: 'bg-success/10 text-success',
  muted: 'bg-muted text-muted-foreground',
};

const humanize = (s: string | null | undefined) =>
  (s || '').replace(/_/g, ' ').replace(/\b\w/g, (c) => c.toUpperCase()) || '—';

// "Needs you now" predicate — a non-terminal lead that is awaiting sales
// qualification (sql pending) OR has gone stale (created 7+ days ago). Used
// both for the toolbar chip's count and the chip's client-side filter, so the
// badge and the filtered rows always agree (same brain).
const NEEDS_ATTENTION_STALE_DAYS = 7;
const needsAttention = (r: Row): boolean => {
  if (r.status === 'converted' || r.status === 'disqualified') return false;
  if (r.sql_status === 'pending') return true;
  if (!r.created_at) return false;
  const ms = Date.parse(r.created_at);
  return Number.isFinite(ms) && (Date.now() - ms) / 86_400_000 >= NEEDS_ATTENTION_STALE_DAYS;
};

// Status reads as the application's default (foreground/black) text with only a
// small semantic dot as the accent — a calm, D365-style indicator rather than a
// loud fully-coloured chip (keeps the column scannable without over-colouring).
const STATUS_DOT: Record<string, string> = {
  new: 'bg-info',
  attempting_contact: 'bg-warning',
  engaged: 'bg-warning',
  qualified: 'bg-success',
  converted: 'bg-primary',
  disqualified: 'bg-destructive',
};

// Terminal statuses are always shown in the list, but rendered as the shared
// pill (not the calm active-lead dot) so a converted/disqualified lead — which
// lives on as an opportunity — is unmistakable at a glance. See
// LifecycleStateCell for the treatment, shared with the Opportunities grid.
const isTerminalStatus = (s: string) => s === 'converted' || s === 'disqualified';

// LeadStatus enum (src/models/lead.py) — the server-side status filter values.
const STATUS_FACET = {
  key: 'status',
  label: 'Status',
  options: [
    { value: 'new', label: 'New' },
    { value: 'attempting_contact', label: 'Attempting Contact' },
    { value: 'engaged', label: 'Engaged' },
    { value: 'qualified', label: 'Qualified' },
    { value: 'converted', label: 'Converted' },
    { value: 'disqualified', label: 'Disqualified' },
  ],
};

// MqlStatus / SqlStatus enums (src/models/lead.py).
// Estimated-value range. `render` because this is not a select -- AmountFacet
// is the ONE amount control (rule 12), and the header funnel correctly skips
// any facet carrying `render`. A lead's currency is nullable (it inherits the
// region default at convert time), so no currencyMix is claimed here: there is
// no currency-spread endpoint for leads, and an invented one would be worse
// than the honest generic note.
const VALUE_FACET_KEY = 'value_range';
const VALUE_FACET = {
  key: VALUE_FACET_KEY,
  label: 'Est. Value',
  options: [],
  render: (v: string, onChange: (nv: string) => void) => (
    <AmountFacet label="Est. Value" value={v} onChange={onChange} noun="Leads" />
  ),
  // Same control in the Est. Value column header (body-only; the funnel
  // supplies the popover).
  headerBody: (v: string, onChange: (nv: string) => void) => (
    <AmountFacetBody label="Est. Value" value={v} onChange={onChange} noun="Leads" />
  ),
  summarize: (v: string) => summarizeAmount(v, 'USD', 'money'),
};

// PER-COLUMN TEXT FILTERS — the twins of the Opportunities ones, same shared
// `TextFilterBody`, so the two grids behave identically (rule 12). Note the
// Account one matches BOTH a linked account and a typed net-new company,
// because a lead is one or the other (rule 11) and the column shows both.
const SUBJECT_TEXT_FACET = {
  key: 'subject_contains',
  label: 'Lead',
  options: [],
  headerBody: (v: string, on: (x: string) => void) => (
    <TextFilterBody value={v} onChange={on} placeholder="Lead contains…" />
  ),
  summarize: (v: string) => `contains “${v}”`,
};

const ACCOUNT_MULTI_FACET = {
  // SEARCHABLE multi-select, not a checklist: an org has thousands of
  // accounts, so the list has to be searched. Filters by ID rather than name
  // because two companies can share a fragment - "Ridge" matches Ridgeline
  // AND Ridgeway, which quietly widens the answer. The picker's own search box
  // is what replaced the old "contains" input.
  key: 'account_id',
  label: 'Account',
  options: [],
  headerBody: (v: string, on: (x: string) => void) => (
    <EntityMultiFacet
      value={v}
      onChange={on}
      search={searchAccountFacet}
      resolve={resolveAccountFacet}
      placeholder="Search accounts…"
      emptyLabel="No accounts match."
    />
  ),
  summarize: (v: string) => describeSelection(v),
};

// CONTACT — two facets for one column, because a lead's person has two
// legitimate shapes (rule 11) and no single control reaches both.
//
// `contact_contains` is the COLUMN'S FUNNEL: it matches the person whether
// they are a linked Contact or were typed at capture, which is the same union
// the cell renders. It has to be the funnel because 87 of 89 leads currently
// carry only the typed shape — an id-based funnel would look broken.
//
// `primary_contact_id` is the Opportunities-style searchable multi-select,
// available from the Filters picker. It travels as IDS and matches only
// linked contacts, which is exact and will become the more useful of the two
// as leads acquire real contact records.
const CONTACT_TEXT_FACET = {
  key: 'contact_contains',
  label: 'Contact',
  options: [],
  headerBody: (v: string, on: (x: string) => void) => (
    <TextFilterBody value={v} onChange={on} placeholder="Person contains…" />
  ),
  summarize: (v: string) => `contains “${v}”`,
};

const CONTACT_MULTI_FACET = {
  key: 'primary_contact_id',
  label: 'Linked contact',
  options: [],
  headerBody: (v: string, on: (x: string) => void) => (
    <EntityMultiFacet
      value={v}
      onChange={on}
      search={searchContactFacet}
      resolve={resolveContactFacet}
      placeholder="Search contacts…"
      emptyLabel="No contacts match."
    />
  ),
  summarize: (v: string) => describeSelection(v),
};

const MQL_STATUS_FACET = {
  key: 'mql_status',
  label: 'MQL status',
  options: [
    { value: 'pending', label: 'Pending' },
    { value: 'agent_recommended', label: 'Agent recommended' },
    { value: 'approved', label: 'Approved' },
    { value: 'rejected', label: 'Rejected' },
    { value: 'not_applicable', label: 'Not applicable' },
  ],
};
const SQL_STATUS_FACET = {
  key: 'sql_status',
  label: 'SQL status',
  options: [
    { value: 'pending', label: 'Pending' },
    { value: 'approved', label: 'Approved' },
    { value: 'rejected', label: 'Rejected' },
  ],
};

export const LeadsGrid = ({
  onOpen, reloadSignal = 0, funnelFacets, analyticsOpen = false, onCloseAnalytics,
  deepLinked = false,
}: {
  onOpen: (id: string) => void;
  /** True when the URL carried a drill-through, so the user's DEFAULT saved view
   *  must not auto-apply over the rows the link promised. */
  deepLinked?: boolean;
  reloadSignal?: number;
  /** Server facets pushed by the page's lead funnel (status/mql/sql). Merged
   *  with the internal analytics-panel facets and win over the toolbar. */
  funnelFacets?: Record<string, string>;
  /** Analytics panel visibility, owned by the page — its trigger lives in the
   *  KPI strip above this grid, so the state cannot live in here. */
  analyticsOpen?: boolean;
  onCloseAnalytics?: () => void;
}) => {
  const { user } = useAuth();
  const navigate = useNavigate();
  const canDelete = isManagerPlus(user?.role);
  // Owner is redundant on a rep's own-leads grid but essential for a manager
  // scanning the team — default-hide for reps, default-show for managers+.
  const ownerHiddenByDefault = !isManagerPlus(user?.role);
  // Bumped after an inline save so the grid refetches server truth.
  const [reloadKey, setReloadKey] = useState(0);
  // Every grid-local mutation below only refetches THIS grid's own query —
  // invalidate the page-level ['leads','list'] query too, or the header
  // count / filter chips / Board view go stale (found live).
  const invalidateLeads = useInvalidateEntity('leads');
  // Row-action "Edit details" — the SAME LeadEditDrawer the record page
  // uses, so a manager can fix a field without leaving the grid.
  const [editingLeadId, setEditingLeadId] = useState<string | null>(null);
  // Removing an already-CONVERTED lead is a cascade (it takes the opportunity
  // the lead became with it), so the confirm has to enumerate what will go —
  // hence a preview fetch rather than a generic warning string.
  const [removing, setRemoving] = useState<Row | null>(null);
  const [preview, setPreview] = useState<Awaited<ReturnType<typeof LeadsApi.removalPreview>> | null>(null);
  const [previewBusy, setPreviewBusy] = useState(false);
  // "Needs you now" chip count + the Lead-analytics drawer. The count is a real
  // client-side count over a 200-row snapshot, using the SAME predicate as the
  // chip's filter so the badge and the filtered rows always agree. Refreshes
  // whenever the grid reloads (create/edit/delete bump reloadKey/reloadSignal).
  const [attnCount, setAttnCount] = useState<number | null>(null);
  // Analytics open/close is OWNED BY THE PAGE now: its trigger moved to the KPI
  // strip above the grid, which lives in Leads.tsx. Lifted rather than
  // duplicated — two buttons opening the same panel would be two
  // implementations of one affordance.
  // Facets the analytics panel applies to the grid below (status/owner drills);
  // cleared when analytics closes so no hidden filter lingers on the grid.
  const [gridFacets, setGridFacets] = useState<Record<string, string>>({});
  // Clearing the drill-through facets stays here — they are grid state.
  const closeAnalytics = () => { onCloseAnalytics?.(); setGridFacets({}); };
  // When an analytics deck/count applies a grid filter, scroll down to the
  // grid so the user lands on the (now-filtered) leads table below the panel.
  const gridRef = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (Object.keys(gridFacets).length > 0) {
      gridRef.current?.scrollIntoView({ behavior: 'smooth', block: 'start' });
    }
  }, [gridFacets]);
  useEffect(() => {
    let cancelled = false;
    (async () => {
      try {
        const snap = (await LeadsApi.list({ page_size: 200, include_terminal: false })) as { items: Row[] };
        if (!cancelled) setAttnCount((snap.items ?? []).filter(needsAttention).length);
      } catch { if (!cancelled) setAttnCount(null); }
    })();
    return () => { cancelled = true; };
  }, [reloadSignal, reloadKey]);
  // Owner filter — fetched once for the Filters picker. A rep is correctly
  // denied the full directory (sales_manager+ gated); suppressErrorToast
  // keeps that anticipated 403 from popping a scary "Permission denied"
  // toast on an ordinary page load — the filter just stays empty for them.
  const [owners, setOwners] = useState<UserDirectoryItem[]>([]);
  useEffect(() => {
    UsersApi.directory(undefined, { suppressErrorToast: true })
      .then(setOwners)
      .catch(() => { /* owner filter stays empty */ });
  }, []);
  const OWNER_FACET = {
    key: 'owner_user_id',
    label: 'Owner',
    options: owners.map((u) => ({ value: u.id, label: u.full_name })),
  };
  // Source filter — the org's lead-source catalog (code → label).
  const [sources, setSources] = useState<{ code: string; label: string }[]>([]);
  useEffect(() => {
    LeadSourcesApi.list()
      .then((rows) => setSources(rows.filter((r) => r.is_active).map((r) => ({ code: r.code, label: r.label }))))
      .catch(() => { /* source filter stays empty */ });
  }, []);
  const SOURCE_FACET = {
    key: 'source_channel',
    label: 'Source',
    options: sources.map((s) => ({ value: s.code, label: s.label })),
  };
  // Region filter — the ONE shared facet (rule 12), the same control the
  // Accounts and Opportunities grids use.
  const { facet: REGION_FACET } = useRegionFacet();

  // ── Row-level inline editing ────────────────────────────────────────────
  // Every editable column funnels through ONE save path so the refetch /
  // cache-invalidate / toast behaviour cannot drift column by column, and so
  // every write lands on the SAME endpoint the Edit drawer uses (rule 12) —
  // meaning server-side validation, region scope and audit rows are identical
  // whether you edit here or there.
  //
  // WHAT IS DELIBERATELY NOT EDITABLE HERE, and why — this is the part that
  // must not regress:
  //   * Status, MQL, SQL, Next step — governed transitions with their own
  //     endpoints and gates (sql/approve, sql/reject, convert). A cell that
  //     flipped `status` would route around the machine that decides whether
  //     the flip is even legal (rule 7; the same reason the shared
  //     InlineEditCell's own docstring forbids status flips).
  //   * Any field on a TERMINAL row. Converted leads are already soft-deleted
  //     (they live on as their opportunity) and the service's write paths use
  //     the strict loader on purpose, "so nothing mutates a lead that has
  //     already converted" — a PATCH would 404, not save. Same rule the row
  //     menu's Edit already applies, read from the same helper.
  //   * Account — its options need searching and paging, which a cell-sized
  //     dropdown cannot do honestly. It stays in the drawer's AccountPicker.
  const canWrite = canWriteLeads(user?.role);
  const canEditRow = (r: Row) => canWrite && !isTerminalStatus(r.status);

  const saveField = async (
    leadId: string, patch: Record<string, unknown>, label: string,
  ) => {
    try {
      await LeadsApi.update(leadId, patch as Parameters<typeof LeadsApi.update>[1]);
      toast.success(`${label} updated`);
      setReloadKey((k) => k + 1);
      invalidateLeads();
    } catch (err) {
      toast.error(formatApiError(err, 'Update failed'));
      // Rethrow so the cell STAYS OPEN and turns red with what was typed
      // still in it. Swallowing here closed the editor and reverted the
      // value, leaving a toast that pointed at nothing the user could act on.
      throw err;
    }
  };

  // ── Status: the ONE governed field with a row-level editor ──────────────
  // It does NOT go through PATCH. `POST /leads/{id}/status` is the endpoint
  // the lead status machine actually owns, and it accepts ONLY the in-flight
  // lifecycle (new → attempting_contact → engaged). Qualified / Converted /
  // Disqualified carry side effects — MQL flags, opportunity creation, close
  // reasons — and belong to sql/approve, convert and sql/reject; offering
  // them here would either 422 or, worse, set a column while skipping the
  // work that is supposed to accompany it.
  //
  // So the editor mirrors the server's own rule rather than restating a
  // subset of it: only in-flight rows get an editor, and only in-flight
  // options are offered.
  const IN_FLIGHT: { value: string; label: string }[] = [
    { value: 'new', label: 'New' },
    { value: 'attempting_contact', label: 'Attempting Contact' },
    { value: 'engaged', label: 'Engaged' },
  ];
  const isInFlight = (s: string) => IN_FLIGHT.some((o) => o.value === s);

  // Forward moves are open to any lead-write role; moving a lead BACKWARD is
  // a correction and stays manager+ server-side. Offering a rep an option the
  // server will refuse would be a button that always fails, so the list is
  // truncated at the current position for everyone below manager.
  const statusOptionsFor = (current: string) => {
    if (canDelete) return IN_FLIGHT; // canDelete === isManagerPlus
    const at = IN_FLIGHT.findIndex((o) => o.value === current);
    return at < 0 ? IN_FLIGHT : IN_FLIGHT.slice(at);
  };

  const saveStatus = async (leadId: string, next: string) => {
    try {
      await LeadsApi.changeStatus(leadId, { new_status: next });
      toast.success('Status updated');
      setReloadKey((k) => k + 1);
      invalidateLeads();
    } catch (err) {
      toast.error(formatApiError(err, 'Status change failed'));
      throw err;  // keep the cell open + red — see saveField
    }
  };

  // Owner is NOT part of LeadUpdate — the schema excludes it on purpose so
  // reassignment keeps its own role gate on POST /leads/{id}/reassign. Same
  // cell affordance, different endpoint; sending it in the PATCH would be
  // silently ignored and look like a save that did nothing.
  const saveOwner = async (leadId: string, userId: string) => {
    if (!userId) return;
    try {
      await LeadsApi.reassign(leadId, { new_owner_user_id: userId });
      toast.success('Owner updated');
      setReloadKey((k) => k + 1);
      invalidateLeads();
    } catch (err) {
      toast.error(formatApiError(err, 'Reassign failed'));
      throw err;  // keep the cell open + red — see saveField
    }
  };

  // Per-row lifecycle. Delete = admin-only soft-delete (mirrors
  // LeadService.delete). Disqualify / close-without-conversion are business
  // outcomes owned by the record's own governed actions, not a grid removal.
  const rowActions = (r: Row, ctx: { refetch: () => void }): RowAction[] => {
    // Converted/disqualified leads are TERMINAL. A converted lead was already
    // soft-deleted by convert_lead (it lives on as its opportunity) and is only
    // shown here for pipeline history — so neither Edit nor Delete applies to it.
    // Offering Delete on it produced a misleading "Lead not found" (the service's
    // is_deleted=False lookup can't see an already-soft-deleted row), so Delete is
    // gated on the SAME terminal check as Edit.
    const isTerminal = isTerminalStatus(r.status);
    const actions: RowAction[] = [
      { key: 'open', label: 'Open lead', icon: ExternalLink, run: () => onOpen(r.id) },
    ];
    if (!isTerminal) {
      actions.push({ key: 'edit', label: 'Edit details', icon: Pencil, run: () => setEditingLeadId(r.id) });
    } else {
      // Editing a terminal lead stays closed: the service's write paths use the
      // strict loader on purpose, "so nothing mutates a lead that has already
      // converted". Say so rather than showing nothing.
      const why = r.status === 'converted'
        ? 'Converted — this lead now lives on as its opportunity.'
        : 'Disqualified — closed leads are kept as pipeline history.';
      actions.push({
        key: 'edit', label: 'Edit details', icon: Pencil, disabled: true, disabledReason: why,
      });
    }
    // DELETE is gated on whether the row is still REMOVABLE, not on its status.
    // Those are different things, and conflating them hid the action from admins
    // on rows they could genuinely delete: of the terminal leads in the dev
    // database, 9 converted rows are already soft-deleted (DELETE returns 404,
    // "Lead not found" — the row is gone already), but 2 DISQUALIFIED rows are
    // still live and delete cleanly. Gating on `is_deleted` gives an admin the
    // action wherever it works, and an accurate reason where it does not.
    if (canDelete && r.is_deleted && r.status === 'converted') {
      // A converted lead CAN be removed — but only together with the opportunity
      // it became, because deleting the lead alone would leave the deal parented
      // by a record no longer in the system. The dialog names both.
      actions.push({
        // Label does NOT presuppose the cascade — the dialog offers the choice.
        key: 'delete', label: 'Delete…', icon: Trash2,
        tone: 'danger', dividerBefore: true,
        run: async () => {
          setRemoving(r);
          setPreviewBusy(true);
          setPreview(null);
          try {
            setPreview(await LeadsApi.removalPreview(r.id));
          } catch (err) {
            toast.error(formatApiError(err, 'Could not check what would be removed'));
            setRemoving(null);
          } finally {
            setPreviewBusy(false);
          }
        },
      });
    } else if (canDelete && r.is_deleted) {
      // Disqualified history row (2026-08-04): an admin must be able to
      // delete ANY lead. This used to be a disabled no-op; the server's
      // admin-removal path now accepts disqualified leads (no opportunity
      // to cascade into), after which the row leaves the list and is
      // purgeable from Settings → Deleted records.
      actions.push({
        key: 'delete', label: 'Delete', icon: Trash2, tone: 'danger', dividerBefore: true,
        confirm: {
          title: 'Delete this disqualified lead?',
          message: `"${r.subject || 'This lead'}" is closed pipeline history. Deleting removes it from the Leads list; it stays recoverable in Settings → Deleted records until purged.`,
          confirmLabel: 'Delete', tone: 'danger',
        },
        run: async () => {
          try {
            await LeadsApi.removeConverted(r.id, 'lead_only');
            toast.success('Lead removed — recoverable in Settings → Deleted records');
            ctx.refetch();
            invalidateLeads();
          } catch (err) {
            toast.error(formatApiError(err, 'Remove failed'));
          }
        },
      });
    }
    if (!isTerminal && !canDelete) {
      // A rep will NEVER get Delete (rule 13: reps close, managers delete), so
      // the honest thing is to say so and name the action that is theirs —
      // "Close without conversion" on the record, which is owner-permitted and
      // achieves what they actually want (get this off my list).
      //
      // Deliberately a signpost, not a grid action: the comment above this
      // function records that close-without-conversion is owned by the record's
      // governed actions and is "not a grid removal". The friction was never
      // that the verb is on the record — it was that nothing said so.
      actions.push({
        key: 'delete', label: 'Delete', icon: Trash2, dividerBefore: true,
        disabled: true,
        disabledReason: 'Managers only. Open the lead and use “Close without conversion” to take it off your list.',
      });
    }
    if (canDelete && !r.is_deleted) {
      actions.push({
        key: 'delete', label: 'Delete', icon: Trash2, tone: 'danger', dividerBefore: true,
        confirm: {
          title: 'Delete lead?',
          message: `"${r.subject || 'This lead'}" will drop out of every list and board. Soft-delete — recoverable by an admin.`,
          confirmLabel: 'Delete', tone: 'danger',
        },
        run: async () => {
          try {
            await LeadsApi.delete(r.id);
            toast.success('Lead deleted (recoverable)');
            ctx.refetch();
            invalidateLeads();
          } catch (err) {
            toast.error(err && typeof err === 'object' && 'message' in err ? String((err as { message?: string }).message) : 'Delete failed');
          }
        },
      });
    }
    return actions;
  };

  const columns: Column<Row>[] = [
    {
      key: 'subject', header: 'Lead', sortKey: 'subject', filterKey: 'subject_contains',
      // Widened to show the whole name. These columns are the thing a person
      // scans a list for, and they were the ones being cut.
      exportField: 'subject', maxWidthPx: 400,
      cell: (r) => {
        const display = (
          <span className="block min-w-0 truncate font-medium text-foreground" title={r.subject || undefined}>
            {r.subject || '—'}
          </span>
        );
        return canEditRow(r) ? (
          <InlineEditCell
            ariaLabel="lead subject"
            value={r.subject ?? ''}
            display={display}
            placeholder="Lead subject"
            onSave={(v) => saveField(r.id, { subject: v }, 'Lead')}
          />
        ) : display;
      },
    },
    {
      key: 'account', header: 'Account', sortKey: 'account', filterKey: 'account_id',
      hideBelow: 'md',
      exportField: ['account_name', 'company_name'], maxWidthPx: 200,
      cell: (r) => {
        const display = r.account_id && r.account_name
          ? <Link to={`/accounts?account_id=${r.account_id}`} onClick={(e) => e.stopPropagation()} className="block truncate text-primary hover:underline" title={r.account_name}>{r.account_name}</Link>
          : <span className="block truncate" title={r.account_name || undefined}>{r.account_name || '—'}</span>;
        // The one column whose options can't be a plain dropdown: an org has
        // more accounts than a cell-sized <select> can honestly offer, so this
        // uses the shared AccountPicker (server-side search) through the cell
        // editor's escape hatch. The cell still owns the pencil, the spinner
        // and the unchanged-saves-nothing rule.
        return canEditRow(r) ? (
          <InlineEditCell
            ariaLabel="account"
            value={r.account_id ?? ''}
            display={display}
            editor={({ value, commit }) => (
              <AccountPicker
                value={value}
                // Picking IS the decision — commit straight away, like the
                // select variant.
                //
                // clearable={false}: detaching a lead from its account is not
                // "one field set to null" — it turns the lead into a NET-NEW
                // COMPANY lead, which requires a company name (rule 14's
                // exclusive branches). A cell cannot produce that, so the
                // affordance is withheld rather than offered and ignored — an
                // "×" that silently does nothing is worse than none.
                clearable={false}
                onChange={(id) => { if (id) commit(id); }}
              />
            )}
            onSave={(id) => saveField(r.id, { account_id: id }, 'Account')}
          />
        ) : display;
      },
    },
    {
      // CONTACT — the person on the lead, in whichever of the two shapes
      // rule 11 allows. A LINKED contact links through to its record; a
      // person TYPED at capture renders as plain text with a tooltip saying
      // so, because they are not a contact record yet and a link that 404s
      // is worse than no link. Rendering only the linked shape would show a
      // dash on 87 of 89 current rows.
      //
      // `exportField` carries all three so the file answers the same question
      // the screen does, whichever branch the row is on.
      key: 'contact', header: 'Contact', filterKey: 'contact_contains',
      hideBelow: 'lg',
      exportField: ['primary_contact_name', 'contact_first_name', 'contact_last_name'],
      maxWidthPx: 190,
      cell: (r) => {
        if (r.primary_contact_id && r.primary_contact_name) {
          return (
            <Link
              to={`/contacts?contact_id=${r.primary_contact_id}`}
              onClick={(e) => e.stopPropagation()}
              className="block truncate text-primary hover:underline"
              title={r.primary_contact_name}
            >
              {r.primary_contact_name}
            </Link>
          );
        }
        const typed = [r.contact_first_name, r.contact_last_name]
          .filter(Boolean).join(' ').trim();
        if (typed) {
          return (
            <span
              className="block truncate"
              title={`${typed}${r.contact_email ? ` · ${r.contact_email}` : ''} — captured on this lead, not yet a contact record`}
            >
              {typed}
            </span>
          );
        }
        return <span className="block truncate text-muted-foreground">—</span>;
      },
    },
    {
      key: 'source', header: 'Source', sortKey: 'source', hideBelow: 'xl', defaultHidden: true,
      filterKey: 'source_channel', exportField: 'source_channel', maxWidthPx: 170,
      // Options come from the SAME catalogue the Source filter already loaded —
      // no second fetch, and the editor can only offer codes the org actually
      // has. An empty catalogue means no editor rather than a blank dropdown.
      cell: (r) => (canEditRow(r) && sources.length > 0 ? (
        <InlineEditCell
          type="select"
          ariaLabel="source channel"
          value={r.source_channel ?? ''}
          options={sources.map((s) => ({ value: s.code, label: s.label }))}
          display={humanize(r.source_channel)}
          onSave={(v) => saveField(r.id, { source_channel: v }, 'Source')}
        />
      ) : humanize(r.source_channel)),
    },
    {
      key: 'status', header: 'Status', sortKey: 'status', exportField: 'status', maxWidthPx: 160,
      // ONE treatment, shared with the Opportunities grid's Stage column.
      cell: (r) => {
        const display = (
          <LifecycleStateCell
            state={r.status}
            label={humanize(r.status)}
            dotClass={STATUS_DOT[r.status]}
            terminal={isTerminalStatus(r.status)}
          />
        );
        // No editor on Qualified either — it is not terminal for the grid's
        // other columns, but it IS terminal for this endpoint: getting there
        // is sql/approve's job, and leaving it is convert's or sql/reject's.
        return canWrite && isInFlight(r.status) ? (
          <InlineEditCell
            type="select"
            ariaLabel="lead status"
            value={r.status}
            options={statusOptionsFor(r.status)}
            display={display}
            onSave={(v) => saveStatus(r.id, v)}
          />
        ) : display;
      },
    },
    {
      // Qualification = the MQL/SQL gate state (drives the funnel + Next Step).
      key: 'qualification', header: 'Qualification', hideBelow: 'lg', exportField: ['mql_status', 'sql_status'], maxWidthPx: 200,
      // Per-gate state: approved → green ✓, rejected → red ✕, else the status
      // word (e.g. "pending"). A leading dot summarises overall gate health.
      cell: (r) => {
        const gate = (label: string, status: string | null) => {
          const s = (status || '').toLowerCase();
          if (s === 'approved') return <span className="inline-flex items-center gap-0.5 text-foreground">{label} <Check className="h-3 w-3 text-success" /></span>;
          if (s === 'rejected') return <span className="inline-flex items-center gap-0.5 text-foreground">{label} <X className="h-3 w-3 text-destructive" /></span>;
          return <span className="text-muted-foreground">{label} {s || '—'}</span>;
        };
        const vals = [r.mql_status, r.sql_status].map((x) => (x || '').toLowerCase());
        const dot = vals.includes('rejected') ? 'bg-destructive'
          : vals.every((v) => v === 'approved') ? 'bg-success'
          : vals.includes('pending') ? 'bg-warning'
          : 'bg-muted-foreground';
        return (
          <span className="inline-flex items-center gap-1.5 text-xs">
            <span className={`h-1.5 w-1.5 shrink-0 rounded-full ${dot}`} />
            {gate('MQL', r.mql_status)}
            <span className="text-muted-foreground/50">·</span>
            {gate('SQL', r.sql_status)}
          </span>
        );
      },
    },
    {
      key: 'next_step', header: 'Next Step', maxWidthPx: 200,
      // Glanceable "what does this lead need" — same brain as the hero CTA.
      // Clickable: opens the lead with that exact action as the hero's primary
      // CTA (the fast, governed path — SQL/promote need the record's context,
      // so we route there rather than fire a gated action blind from the row).
      cell: (r) => {
        const ns = nextStepFor({
          status: r.status, mqlStatus: r.mql_status, sqlStatus: r.sql_status,
          convertedOpportunityId: r.converted_opportunity_id,
        });
        // A converted lead's next step lives on its opportunity — jump
        // straight there. Everything else opens the lead (its next action is
        // the hero's primary CTA).
        const toOpp = ns.ctaKind === 'view_opp' && r.converted_opportunity_id;
        return (
          <button
            type="button"
            onClick={(e) => {
              e.stopPropagation();
              if (toOpp) navigate(`/deals/${r.converted_opportunity_id}`);
              else onOpen(r.id);
            }}
            title={toOpp ? 'Open the opportunity' : `Open — ${ns.hint}`}
            className={`inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-xs font-medium transition-transform hover:scale-[1.03] ${NEXT_STEP_TONE[ns.tone]}`}
          >
            {toOpp ? 'View opportunity' : ns.hint}
            <ArrowRight className="h-3 w-3 opacity-60" />
          </button>
        );
      },
    },
    {
      // Mirrors the Opportunities Region column exactly — same visibility
      // defaults, same facet key — because the two grids are the same screen
      // to a user. Display-only here: the Lead record page owns region EDITS.
      key: 'region', header: 'Region', hideBelow: 'xl', defaultHidden: true,
      filterKey: 'region_id', exportField: 'region_name', maxWidthPx: 180,
      cell: (r) => r.region_name || '—',
    },
    {
      key: 'owner', header: 'Owner', sortKey: 'owner', hideBelow: 'lg',
      defaultHidden: ownerHiddenByDefault, filterKey: 'owner_user_id',
      exportField: 'owner_name', maxWidthPx: 180,
      // The directory is sales_manager+ gated, so `owners` is legitimately
      // empty for a rep — in which case there is no editor rather than an
      // empty dropdown that would 403 on save.
      cell: (r) => (canEditRow(r) && owners.length > 0 ? (
        <InlineEditCell
          ariaLabel="owner"
          value={r.owner_user_id ?? ''}
          display={r.owner_name || '—'}
          // Searchable — see the Opportunities grid for the reasoning.
          editor={({ value, commit }) => (
            <UserPicker
              value={value}
              clearable={false}  // a lead always has an owner
              onChange={(id) => { if (id) commit(id); }}
            />
          )}
          onSave={(v) => saveOwner(r.id, v)}
        />
      ) : (r.owner_name || '—')),
    },
    {
      key: 'value', header: 'Est. Value', align: 'right', sortKey: 'value',
      filterKey: VALUE_FACET_KEY,
      hideBelow: 'lg', defaultHidden: true, exportField: ['estimated_value', 'currency'],
      // Terminal leads (converted/disqualified) are read-only — a converted
      // lead's value lives on its opportunity now.
      cell: (r) => {
        const displayVal = r.estimated_value && Number(r.estimated_value) > 0
          ? <span className="tabular-nums">{formatCurrency(Number(r.estimated_value), ((r.currency as string) ?? 'USD') as Currency)}</span> : '—';
        // Same gate as every other editable column now — the inlined
        // terminal check here predated `canEditRow` and also ignored the
        // write-role gate, so a read-only role saw a pencil that would 403.
        return canEditRow(r) ? (
          <InlineEditCell
            type="number"
            align="right"
            ariaLabel="estimated value"
            value={r.estimated_value ? Number(r.estimated_value) : ''}
            display={displayVal}
            onSave={(v) => saveField(r.id, { estimated_value: v === '' ? 0 : Number(v) }, 'Est. value')}
          />
        ) : displayVal;
      },
    },
    { key: 'created', header: 'Created', sortKey: 'created', hideBelow: 'xl', defaultHidden: true, exportField: 'created_at', cell: (r) => (r.created_at ? formatDateTime(r.created_at) : '—') },
  ];

  // ONE mapping from grid filter state to leads API params — used by the page
  // fetch AND the export (rule 12), so a downloaded file is filtered exactly
  // like the list it came from.
  //
  // Terminal (converted / disqualified) leads stay VISIBLE at all times, marked
  // by the Status column badge, so the full lifecycle is in one place — a
  // converted lead is soft-deleted on the backend, so include_terminal is
  // required to surface it (the row menu still omits Delete for it).
  const toApiParams = ({ q, sort, order, dateFrom, dateTo, facets }: GridFilterState) => ({
    // Estimated-value range -> the two INCLUSIVE bounds the API takes (see
    // AmountFacet). Shared decoder so fetch and export agree.
    value_min: decodeAmount(facets[VALUE_FACET_KEY]).min,
    value_max: decodeAmount(facets[VALUE_FACET_KEY]).max,
    q: q || undefined, sort, order,
    date_from: dateFrom || undefined, date_to: dateTo || undefined,
  subject_contains: facets.subject_contains || undefined,
  account_contains: facets.account_contains || undefined,
  // Specific accounts by id (the Account column's multi-select). Matches
  // existing-account leads only - a net-new-company lead has no id, and
  // `account_contains` above is what still reaches it.
  account_id: facets.account_id || undefined,
    status: facets.status || undefined,
    owner_user_id: facets.owner_user_id || undefined,
    source_channel: facets.source_channel || undefined,
    region_id: facets.region_id || undefined,
    mql_status: facets.mql_status || undefined,
    sql_status: facets.sql_status || undefined,
    include_terminal: true,
  });

  return (
    <>
    {analyticsOpen && (
      // Lead analytics renders as a panel ABOVE the grid (same window). Its
      // status/owner drills filter the grid below via externalFacets; the grid
      // stays visible so the tabular data updates on selection.
      <div className="mb-3">
        <LeadAnalyticsDrawer
          open
          onClose={closeAnalytics}
          onOpen={onOpen}
          onFilterGrid={setGridFacets}
          gridFacets={gridFacets}
        />
      </div>
    )}
    <div ref={gridRef}>
    <EntityGrid<Row>
      queryKey={['leads', 'grid', reloadSignal, reloadKey]}
      columns={columns}
      defaultSort={{ key: 'created', order: 'desc' }}
      dateRangeLabel="Created"
      facets={[STATUS_FACET, OWNER_FACET, SUBJECT_TEXT_FACET, ACCOUNT_MULTI_FACET, CONTACT_TEXT_FACET, CONTACT_MULTI_FACET, VALUE_FACET, SOURCE_FACET, REGION_FACET, MQL_STATUS_FACET, SQL_STATUS_FACET]}
      searchPlaceholder="Filter leads…"
      emptyTitle="No leads"
      emptyMessage="Nothing matches this filter."
      rowKey={(r) => r.id}
      onRowClick={(r) => onOpen(r.id)}
      rowActions={(r, ctx) => <RowActionsMenu actions={rowActions(r, ctx)} />}
      selectable={canDelete}
      bulkActions={({ keys, clear, refetch }) => (
        <BulkDeleteAction
          keys={keys} clear={clear} refetch={refetch} noun="lead" entityKey="leads"
          del={LeadsApi.bulkDelete} restore={LeadsApi.bulkRestore}
        />
      )}
      exportDataset="leads"
      exportParams={toApiParams}
      exportDisabledReason={({ attentionActive }) => (attentionActive
        ? 'Turn off "Needs you now" to export — that chip is applied in the browser over a 200-row snapshot, so the server cannot reproduce it and the file would not match this list.'
        : null)}
      savedViewsEntity="leads"
      savedViewsNoun="leads"
      deepLinked={deepLinked}
      fetchPage={async ({ page, pageSize, ...filters }) => {
        // "Needs you now" — filter client-side over a 200-row snapshot using
        // the SAME predicate as the chip count, so the two always agree. Terminal
        // leads never "need you now" (include_terminal: false). Keyword + sort
        // still round-trip to the server; we paginate the filtered set here.
        // (This branch is why Export is disabled while the chip is on — see
        // exportDisabledReason above.)
        if (filters.attentionActive) {
          const snap = (await LeadsApi.list({
            q: filters.q || undefined, sort: filters.sort, order: filters.order,
            page: 1, page_size: 200, include_terminal: false,
          })) as { items: Row[] };
          const filtered = (snap.items ?? []).filter(needsAttention);
          const start = (page - 1) * pageSize;
          return { rows: filtered.slice(start, start + pageSize), total: filtered.length };
        }
        const r = (await LeadsApi.list({
          ...toApiParams(filters), page, page_size: pageSize,
        })) as { items: Row[]; total: number };
        return { rows: r.items ?? [], total: r.total ?? 0 };
      }}
      externalFacets={{ ...gridFacets, ...(funnelFacets ?? {}) }}
    />
    </div>
    {/* Two intentions, not a yes/no: removing the lead alone leaves the deal
        untouched, while removing both takes the opportunity out of the pipeline
        and therefore out of Forecast and Revenue Attainment. The admin picks;
        neither is a default that happens by accident. Effects are enumerated
        from the server preview so the dialog names real records. */}
    <ConfirmActionDialog
      open={!!removing}
      onClose={() => { setRemoving(null); setPreview(null); }}
      tone="danger"
      title="Delete this converted lead"
      confirmLabel="Delete lead + opportunity"
      confirmDisabled={!!preview?.blocked_reason || previewBusy}
      secondary={{
        label: 'Delete lead only',
        onClick: async () => {
          if (!removing) return;
          try {
            await LeadsApi.removeConverted(removing.id, 'lead_only');
            toast.success('Lead removed — its opportunity was kept');
            setRemoving(null); setPreview(null);
            setReloadKey((k) => k + 1); invalidateLeads();
          } catch (err) {
            toast.error(formatApiError(err, 'Remove failed'));
          }
        },
      }}
      onConfirm={async () => {
        if (!removing || preview?.blocked_reason) return;
        try {
          const res = await LeadsApi.removeConverted(removing.id, 'lead_and_opportunity');
          toast.success(`Removed the lead and “${res.opportunity_name}” — both recoverable in Settings → Deleted records`);
          setRemoving(null); setPreview(null);
          setReloadKey((k) => k + 1); invalidateLeads();
        } catch (err) {
          toast.error(formatApiError(err, 'Remove failed'));
        }
      }}
      message={
        previewBusy ? (
          <>Checking what this would affect…</>
        ) : (
          <>
            <span className="block">
              Lead{' '}
              <span className="font-medium text-foreground">
                {preview?.lead_subject || removing?.subject}
              </span>{' '}
              will be removed either way. Choose what happens to the deal it became:
            </span>
            <span className="mt-3 block font-medium text-foreground">Delete lead only</span>
            <span className="block text-muted-foreground">
              {preview?.opportunity
                ? <>Keeps the opportunity “{preview.opportunity.name}”. No effect on pipeline, forecast or revenue.</>
                : <>No opportunity is affected.</>}
            </span>
            <span className="mt-3 block font-medium text-foreground">Delete lead + opportunity</span>
            {preview?.blocked_reason ? (
              <span className="block text-destructive">
                Not available — {preview.blocked_reason} You can still delete the lead only.
              </span>
            ) : (
              <ul className="mt-1 list-disc space-y-0.5 pl-5 text-muted-foreground">
                {(preview?.cascade_effects ?? []).map((e) => <li key={e}>{e}</li>)}
              </ul>
            )}
            {preview?.not_removed?.length ? (
              <span className="mt-3 block text-muted-foreground">
                Never affected: {preview.not_removed.join(', ')}. Soft-delete — recoverable
                from Settings → Deleted records.
              </span>
            ) : null}
          </>
        )
      }
    />
    <LeadEditDrawer
      open={!!editingLeadId}
      leadId={editingLeadId}
      onClose={() => setEditingLeadId(null)}
      onSaved={() => { setEditingLeadId(null); setReloadKey((k) => k + 1); invalidateLeads(); }}
    />
    </>
  );
};

export default LeadsGrid;
