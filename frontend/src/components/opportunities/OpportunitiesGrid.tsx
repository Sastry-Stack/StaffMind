/**
 * OpportunitiesGrid — the clean, D365-style listing (the daily muscle), now on
 * the shared EntityGrid so every entity list is ONE component (search · sort ·
 * facet-filter · paginate · export). One row per deal; click → the grand Deal
 * Workspace. A Stage quick-filter round-trips to the backend (?stage / the
 * won/lost outcomes → ?close_outcome).
 */
import { useEffect, useRef, useState } from 'react';
import { Link, useLocation, useNavigate } from 'react-router-dom';
import { returnToState } from '@/lib/navigation/returnTo';
import { ExternalLink, Pencil, Trash2 } from 'lucide-react';
import { toast } from 'sonner';
import {
  useRegionFacet,
  EntityGrid, AmountFacet, AmountFacetBody, decodeAmount, summarizeAmount, TextFilterBody,
  DateRangeFacetBody, decodeDateFacet, dayAfter,
  type Column, type GridFilterState,
} from '@/components/enterprise';
import { EntityMultiFacet, describeSelection } from '@/components/enterprise';
import {
  searchAccountFacet, resolveAccountFacet,
  searchContactFacet, resolveContactFacet,
} from '@/components/pickers';
import { RowActionsMenu, type RowAction } from '@/components/shared/RowActionsMenu';
import { BulkDeleteAction } from '@/components/shared/BulkDeleteAction';
import { InlineEditCell } from '@/components/shared/InlineEditCell';
import { AccountPicker, ContactPicker, UserPicker } from '@/components/pickers';
import { LifecycleStateCell } from '@/components/shared/LifecycleStateCell';
import {
  STAGE_DOT, closedStageLabel, isClosedStage, stageLabel,
} from '@/lib/opportunityStages';
import { EditDealDrawer } from '@/components/deal/EditDealDrawer';
import { OpportunityAnalyticsDrawer } from '@/components/opportunities/OpportunityAnalyticsDrawer';
import { useInvalidateEntity } from '@/lib/api/useInvalidateEntity';
import { Opportunities as OpportunitiesApi, Users as UsersApi, type UserDirectoryItem } from '@/lib/api/endpoints';
import { toOpportunity } from '@/lib/api/adapters';
import { formatApiError } from '@/lib/api/formatError';
import { formatCurrency, formatDate } from '@/lib/format';
import { canWritePipeline, isManagerPlus } from '@/lib/roles';
import { useAuth } from '@/contexts/AuthContext';
import type { Opportunity } from '@/lib/types';

// Deal Heat → a 4-bar signal meter. The backend scale runs
// sizzling > hot > warm > cold > comatose; more heat = more bars filled.
// Per design, the meter uses ONE colour (the system blue / primary) for every
// level — the STRENGTH (bar count) conveys the temperature, not the colour.
const HEAT_LEVEL: Record<string, number> = {
  comatose: 0, cold: 1, warm: 2, hot: 3, sizzling: 4,
};
const HEAT_BAR_HEIGHTS = [5, 9, 13, 17];
const HeatMeter = ({ heat }: { heat?: string }) => {
  const level = HEAT_LEVEL[(heat ?? '').toLowerCase()] ?? 0;
  return (
    <span className="inline-flex h-[17px] items-end gap-[2.5px]" aria-hidden>
      {HEAT_BAR_HEIGHTS.map((h, i) => (
        <i
          key={i}
          className={`w-1 rounded-sm ${level >= i + 1 ? 'bg-primary' : 'bg-muted-foreground/25'}`}
          style={{ height: h }}
        />
      ))}
    </span>
  );
};
/** Read-mode Account cell: a link to the account when there is one, plain
 *  text otherwise. Shared by the editable and read-only branches so the row
 *  looks identical whether or not you happen to be able to change it. */
const accountDisplay = (o: Opportunity) => (o.accountId && o.company && o.company !== '—' ? (
  <Link
    to={`/accounts?account_id=${o.accountId}`}
    onClick={(e) => e.stopPropagation()}
    className="text-primary hover:underline"
    title={`Open ${o.company}`}
  >
    {o.company}
  </Link>
) : (o.company || '—'));

const ENGAGEMENT_LABEL: Record<string, string> = {
  t_and_m: 'T&M', fixed_bid: 'Fixed Bid',
  managed_services: 'Managed Svcs', mixed: 'Mixed',
};

// OppStage enum (open stages) + the CloseOutcome values (won / won_provisional
// / lost) exposed 1:1 so the filter matches the backend exactly — no silent
// exclusion of provisional wins. The fetcher routes the four open stages to
// ?stage and the three outcomes to ?close_outcome.
const OUTCOME_VALUES = new Set(['won', 'won_provisional', 'lost']);
const STAGE_FACET = {
  key: 'stage',
  label: 'Stage',
  options: [
    { value: 'qualifying', label: 'Qualifying' },
    { value: 'developing', label: 'Developing' },
    { value: 'proposing', label: 'Proposing' },
    { value: 'closing', label: 'Closing' },
    { value: 'won', label: 'Closed Won' },
    { value: 'won_provisional', label: 'Closed Won (provisional)' },
    { value: 'lost', label: 'Closed Lost' },
  ],
};

// PER-COLUMN TEXT FILTERS — the funnels on the Opportunity and Account
// columns. These carry no `options`, which is exactly why they could not
// exist before `headerBody`: the header funnel could only render a checklist.
//
// They are HEADER-ONLY by intent (not listed in the toolbar `facets` array):
// the toolbar already has a keyword box, and offering "Opportunity contains"
// beside it would invite the reader to wonder which of the two to use. In the
// column header there is no ambiguity about what it narrows.
const NAME_TEXT_FACET = {
  key: 'name_contains',
  label: 'Opportunity',
  options: [],
  headerBody: (v: string, on: (x: string) => void) => (
    <TextFilterBody value={v} onChange={on} placeholder="Name contains…" />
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

const CONTACT_MULTI_FACET = {
  // The Contact column had a sort arrow and no funnel at all. Searchable
  // multi-select for the same reason the Account one is: an org has thousands
  // of contacts, and two people share a surname far more often than two
  // companies share a name, so this travels as IDS, never a name fragment.
  // It narrows on the deal's PRIMARY contact — the person this column shows.
  // A deal with no primary contact (every imported D365 deal today) therefore
  // matches no value here, which is what the dash in the column already says.
  key: 'primary_contact_id',
  label: 'Contact',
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

// EST. CLOSE — the last column that had a sort arrow and no filter, which is
// what "all I get is A-Z and Z-A" meant. It rides a FACET key rather than the
// grid's top-level date range, because that range is already spoken for by
// Created and a grid has only one of it.
const CLOSE_FACET_KEY = 'close_range';
const CLOSE_FACET = {
  key: CLOSE_FACET_KEY,
  label: 'Est. Close',
  options: [],
  headerBody: (v: string, onChange: (nv: string) => void) => (
    <DateRangeFacetBody label="Est. Close" value={v} onChange={onChange} />
  ),
  summarize: (v: string) => {
    const r = decodeDateFacet(v);
    return r.from || r.to ? `${r.from ?? '…'} → ${r.to ?? '…'}` : 'set';
  },
};

const HAS_PROMISE_FACET = {
  key: 'has_promise',
  label: 'Promise',
  // Single-select: this is a boolean on the backend (has / has-not), not a
  // multi-value IN filter — selecting both would be meaningless.
  multi: false,
  options: [
    { value: 'true', label: 'Has promise' },
    { value: 'false', label: 'No promise' },
  ],
};

// Rating (OppHeat enum) — the header funnel on the Rating column + a toolbar
// facet. Multi-select by default.
const HEAT_FACET = {
  key: 'heat',
  label: 'Deal Heat',
  options: [
    { value: 'sizzling', label: 'Sizzling' },
    { value: 'hot', label: 'Hot' },
    { value: 'warm', label: 'Warm' },
    { value: 'cold', label: 'Cold' },
    { value: 'comatose', label: 'Comatose' },
  ],
};

// Engagement (EngagementType enum) — header funnel on the Engagement column.
const ENGAGEMENT_FACET = {
  key: 'engagement_type',
  label: 'Engagement',
  options: [
    { value: 't_and_m', label: 'T&M' },
    { value: 'fixed_bid', label: 'Fixed Bid' },
    { value: 'managed_services', label: 'Managed Svcs' },
    { value: 'mixed', label: 'Mixed' },
  ],
};

const PAGE_SIZE = 25;

// Expected TCV range. `render` because this is not a select -- AmountFacet is
// the ONE amount control (rule 12); the header funnel correctly skips any facet
// carrying `render`. `options` stays empty and unused for a render facet.
const TCV_FACET_KEY = 'tcv_range';

// Probability range. Same control, `format="percent"` -- see AmountFacet.
//
// Its footnote is NOT the money one. probability_pct is NOT NULL, so no row
// drops out for lacking a value; what bites instead is that close_won pins 100
// and close_lost pins 0, so "at least 70%" matches every won deal ever unless
// the caller also narrows by stage. The server keeps that literal (a bound that
// silently applied open_only would filter something nobody asked for), so the
// warning belongs here, where the person choosing the number can read it.
const PROB_FACET_KEY = 'prob_range';
const PROB_NOTE = 'Won deals sit at 100% and lost at 0% — add a Stage filter to '
  + 'see only live deals.';

// CLOSED amount range (RD §H / 0071). Same control again, money format — but
// the ONE range facet here that narrows the POPULATION as well as the value,
// and the note has to say so or the filter looks broken.
//
// The server pins the outcome to won/won-provisional, because COALESCE falls
// back to the pursuit estimate and an OPEN deal would otherwise match on a
// number its Closed Amount cell renders as an em-dash. That is not a bound
// with a debatable answer, it is a category error — unlike the probability
// window above, where the literal reading is defensible and the server
// deliberately keeps it literal.
//
// Second sentence of the note is the other half nobody would guess: a win that
// captured no amount is matched on its estimate, which is exactly the figure
// the column shows muted as "est.". A filter that skipped those rows would
// hide deals the grid is displaying with a number in them.
const BOOKED_FACET_KEY = 'booked_range';
const BOOKED_NOTE = 'Shows won deals only — an open deal has no closed amount. '
  + 'A win that captured none is matched on its pursuit estimate, the figure '
  + 'the column shows as “est.”.';

export const OpportunitiesGrid = ({
  accountId, reloadSignal = 0, funnelFacets, appliedFilterChips,
  analyticsOpen = false, onCloseAnalytics, deepLinked = false, currencyMix,
}: {
  accountId?: string;
  /** Currency spread over the org's deals, from the page's entity-KPI `board`.
   *  Handed down so the TCV filter can NAME the currencies it is comparing
   *  across instead of implying a single one -- tcv_amount is stored per deal
   *  in its own currency and nothing is FX-converted in a WHERE clause. */
  currencyMix?: Record<string, number>;
  /** True when the URL carried a drill-through, so the user's DEFAULT saved view
   *  must not auto-apply over the rows the link promised. Computed by the page,
   *  which is the only place that knows what its own params mean. */
  deepLinked?: boolean;
  /** External bump (e.g. after a create on the page) to force a refetch —
   *  without it a freshly created deal is invisible until the next refetch. */
  reloadSignal?: number;
  /** Server facets pushed by the page's pipeline funnel (stage/heat). Merged
   *  with the internal analytics-panel facets and win over the toolbar. */
  funnelFacets?: Record<string, string>;
  /** Externally-applied filter chips (account deep-link, KPI drill-through),
   *  rendered in the grid's own FILTER ROW rather than as a separate banner. */
  appliedFilterChips?: React.ReactNode;
  /** Analytics panel visibility, owned by the PAGE — its trigger belongs with
   *  the other page-level header actions, exactly as on Leads. Deal analytics
   *  is a destination, not a grid tool, and burying its trigger in the grid
   *  toolbar made the same capability discoverable on Leads but hidden here. */
  analyticsOpen?: boolean;
  onCloseAnalytics?: () => void;
} = {}) => {
  const navigate = useNavigate();
  const location = useLocation();
  const { user } = useAuth();
  // Owner filter — the org's user roster, fetched once for the Filters
  // picker (owner_user_id round-trips to the server, added alongside
  // Stage/Promise so "my deals" is available without cluttering the
  // toolbar by default).
  // A rep is correctly denied the full directory (sales_manager+ gated);
  // suppressErrorToast keeps that anticipated 403 from popping a scary
  // "Permission denied" toast on an ordinary page load — the filter just
  // stays empty for them.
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
  // Region filter + the Region column's inline-edit options, from the ONE
  // shared facet (rule 12) — not a per-grid copy of the same fetch.
  const { regions, facet: REGION_FACET } = useRegionFacet();
  const TCV_FACET = {
    key: TCV_FACET_KEY,
    label: 'Expected TCV',
    options: [],
    render: (v: string, onChange: (nv: string) => void) => (
      <AmountFacet
        label="Expected TCV" value={v} onChange={onChange}
        currencyMix={currencyMix} noun="Deals"
      />
    ),
    // The SAME control in the column header, body-only (the funnel supplies
    // the popover). Money columns had no header filter before this, because
    // the funnel could render only an enumerated checklist.
    headerBody: (v: string, onChange: (nv: string) => void) => (
      <AmountFacetBody
        label="Expected TCV" value={v} onChange={onChange}
        currencyMix={currencyMix} noun="Deals"
      />
    ),
    summarize: (v: string) => summarizeAmount(v, 'USD', 'money'),
  };
  const PROB_FACET = {
    key: PROB_FACET_KEY,
    label: 'Probability',
    options: [],
    render: (v: string, onChange: (nv: string) => void) => (
      <AmountFacet
        label="Probability" value={v} onChange={onChange}
        format="percent" note={PROB_NOTE}
      />
    ),
    headerBody: (v: string, onChange: (nv: string) => void) => (
      <AmountFacetBody
        label="Probability" value={v} onChange={onChange}
        format="percent" note={PROB_NOTE}
      />
    ),
    summarize: (v: string) => summarizeAmount(v, 'USD', 'percent'),
  };
  const BOOKED_FACET = {
    key: BOOKED_FACET_KEY,
    label: 'Closed Amount',
    options: [],
    render: (v: string, onChange: (nv: string) => void) => (
      <AmountFacet
        label="Closed Amount" value={v} onChange={onChange}
        // Same currency spread as Expected TCV: `won_currency` is per deal too,
        // so the control must NAME the currencies it compares across rather
        // than implying one. `noteExtra`, not `note`, so the money caveat
        // survives and this is added to it.
        currencyMix={currencyMix} noun="Won deals" noteExtra={BOOKED_NOTE}
      />
    ),
    headerBody: (v: string, onChange: (nv: string) => void) => (
      <AmountFacetBody
        label="Closed Amount" value={v} onChange={onChange}
        currencyMix={currencyMix} noun="Won deals" noteExtra={BOOKED_NOTE}
      />
    ),
    summarize: (v: string) => summarizeAmount(v, 'USD', 'money'),
  };
  const canDelete = isManagerPlus(user?.role);
  // Owner is redundant on a rep's own-records grid (every row is theirs) but
  // essential for a manager scanning across the team — so default-hide it for
  // reps, default-show it for managers+. One click in Columns overrides either.
  const ownerHiddenByDefault = !isManagerPlus(user?.role);
  // Bumped after an inline save so the grid refetches server truth.
  const [reloadKey, setReloadKey] = useState(0);
  // Row-action "Edit details" — the SAME EditDealDrawer the Deal Workspace
  // uses (C-7), so a manager can fix a field without leaving the grid.
  const [editingOpp, setEditingOpp] = useState<Opportunity | null>(null);
  // Every grid-local mutation below only refetches THIS grid's own query —
  // invalidate the page-level ['opportunities','list'] query too, or the
  // header count / filter chips / Board view go stale (found live).
  const invalidateOpportunities = useInvalidateEntity('opportunities');
  // Opportunity-analytics panel (renders ABOVE the grid). Its stage/owner
  // drills filter the grid below via externalFacets; cleared when the panel
  // closes so no hidden filter lingers on the grid.
  const [gridFacets, setGridFacets] = useState<Record<string, string>>({});
  const closeAnalytics = () => { onCloseAnalytics?.(); setGridFacets({}); };
  // When an analytics deck/count applies a grid filter, scroll down to the
  // grid so the user lands on the (now-filtered) deals table below the panel.
  const gridRef = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (Object.keys(gridFacets).length > 0) {
      gridRef.current?.scrollIntoView({ behavior: 'smooth', block: 'start' });
    }
  }, [gridFacets]);

  // Inline edit (safe scalars only): TCV + expected close via the existing
  // PATCH /details, OPEN deals only — closed deals are immutable for audit
  // (Down-Size is the closed-won TCV path). Stage/probability/Won/Lost are
  // governed and never inline-editable. Owner-or-manager enforced server-side;
  // a refused edit surfaces the server's 403 honestly.
  const isOpen = (o: Opportunity) => o.stage !== 'closed_won' && o.stage !== 'closed_lost';
  // Rename. Its own helper rather than `patchDetails` because an empty box
  // must never reach the server: `name` is NOT NULL with min_length=3, so a
  // cleared field is a slip, not an instruction to blank the deal.
  const saveName = async (oppId: string, name: string) => {
    const next = name.trim();
    if (next.length < 3) {
      toast.error('A deal needs a name of at least 3 characters.');
      throw new Error('name required');
    }
    try {
      await OpportunitiesApi.updateDetails(oppId, { name: next });
      toast.success('Deal renamed');
      setReloadKey((k) => k + 1);
      invalidateOpportunities();
    } catch (err) {
      toast.error(formatApiError(err, 'Rename failed'));
      // Rethrow — same contract as patchDetails below: the cell stays open
      // and red with the typed value still in it.
      throw err;
    }
  };

  const patchDetails = async (
    oppId: string,
    body: { tcv_amount?: number | null; expected_close_date?: string | null },
  ) => {
    try {
      await OpportunitiesApi.updateDetails(oppId, body);
      toast.success('Deal updated');
      setReloadKey((k) => k + 1);
      invalidateOpportunities();
    } catch (err) {
      toast.error(formatApiError(err, 'Update failed'));
      // Rethrow so the cell STAYS OPEN and turns red with what was typed
      // still in it (InlineEditCell.settle). Swallowing here closed the editor
      // and reverted the value, leaving a toast that pointed at a cell no
      // longer showing the rejected input — nothing the user could act on.
      throw err;
    }
  };

  // ── Row-level editing ───────────────────────────────────────────────────
  // Each field goes to the endpoint that OWNS it, never a blanket PATCH:
  //   details PATCH  region_id · primary_contact_id · engagement_type
  //   /stage         the governed transition machine
  //   /probability   its own setter (forecast-affecting)
  //   /reassign      owner, manager+ server-side
  // A closed deal is read-only here: stage, probability and the detail fields
  // all belong to the close/reopen/revert-won flows once an outcome exists.
  const canWrite = canWritePipeline(user?.role);
  const editable = (o: Opportunity) => canWrite && isOpen(o);

  const runEdit = async (fn: () => Promise<unknown>, label: string) => {
    try {
      await fn();
      toast.success(`${label} updated`);
      setReloadKey((k) => k + 1);
      invalidateOpportunities();
    } catch (err) {
      toast.error(formatApiError(err, 'Update failed'));
      throw err;  // keeps the cell open + red — see the inline-edit contract
    }
  };

  // STAGE is the one governed field with a cell editor, and it offers ONLY the
  // adjacent stages the machine permits (RD §C.3: no skipping). Closed
  // outcomes are absent entirely — reaching Won/Lost carries evidence gates,
  // CS handoff and Book-of-Business consequences that belong to close-won /
  // close-lost, not a dropdown.
  const STAGE_ORDER = ['qualifying', 'developing', 'proposing', 'closing'];
  const stageOptionsFor = (current: string) => {
    const at = STAGE_ORDER.indexOf(current);
    if (at < 0) return [];
    return STAGE_ORDER
      .filter((_, i) => Math.abs(i - at) <= 1)
      .map((v) => ({ value: v, label: stageLabel(v) }));
  };

  // Per-row lifecycle. Delete is a soft-delete (recoverable), admin-only —
  // mirrors OpportunityService.delete. Closing a deal (Won/Lost) is NOT here:
  // that is a governed stage transition on the record, never a grid action.
  const rowActions = (o: Opportunity, ctx: { refetch: () => void }): RowAction[] => {
    const actions: RowAction[] = [
      { key: 'open', label: 'Open deal', icon: ExternalLink, run: () => navigate(`/deals/${o.id}`) },
    ];
    // Closed deals are immutable for audit integrity — same gate as the
    // Deal Workspace's own Edit button (Down-Size is the closed-won TCV path).
    if (isOpen(o)) {
      actions.push({ key: 'edit', label: 'Edit details', icon: Pencil, run: () => setEditingOpp(o) });
    }
    if (!canDelete && isOpen(o)) {
      // Same signpost as LeadsGrid: a rep cannot delete (rule 13), and the
      // action that IS theirs is closing the deal Lost — which the comment above
      // deliberately keeps on the record, not here, because it is a governed
      // stage transition with a required reason and forecast consequences.
      // Naming it removes the dead end without moving the transition.
      actions.push({
        key: 'delete', label: 'Delete', icon: Trash2, dividerBefore: true,
        disabled: true,
        disabledReason: 'Managers only. Open the deal and close it as Lost to take it out of your pipeline.',
      });
    }
    if (canDelete) {
      actions.push({
        key: 'delete', label: 'Delete', icon: Trash2, tone: 'danger', dividerBefore: true,
        confirm: {
          title: 'Delete opportunity?',
          message: `"${o.name}" will be removed from lists, boards, and reports. This is a soft-delete — recoverable by an admin.`,
          confirmLabel: 'Delete', tone: 'danger',
        },
        run: async () => {
          try {
            await OpportunitiesApi.delete(o.id);
            toast.success('Opportunity deleted (recoverable)');
            ctx.refetch();
            invalidateOpportunities();
          } catch (err) {
            toast.error(err && typeof err === 'object' && 'message' in err ? String((err as { message?: string }).message) : 'Delete failed');
          }
        },
      });
    }
    return actions;
  };

  const columns: Column<Opportunity>[] = [
    {
      key: 'name', header: 'Opportunity', sortKey: 'name', filterKey: 'name_contains',
      exportField: ['short_id', 'name'],
      // Bounded to one line: long names truncate with an ellipsis (full name on
      // hover) so the column stays tidy and the id chips align. Drag the column
      // wider to reveal more (the truncation follows the resized width).
      // Widened, and the OPP-id chip removed from the cell.
      //
      // The chip sat inside this column and took roughly a third of it, so the
      // thing people actually scan — the deal name — was the part that got cut
      // ("Proseware Analytics - …"). An identifier nobody reads in a list was
      // crowding out the one they do.
      //
      // The id is NOT gone: it is on the deal page (DealDetail), it stays in
      // every export via `exportField` below, and it is available here as an
      // opt-in "Deal ID" column through the Columns chooser. So anyone who
      // quotes OPP-xxxxx in an email can still get at it; it just no longer
      // charges every other user for the privilege.
      maxWidthPx: 400,
      // Renameable since 2026-10-28 — a typo caught after save previously had
      // no correction path anywhere in the product. A deal name is
      // "name-like text", explicitly in scope for inline editing
      // (InlineEditCell.tsx:9-12), and mirrors AccountsGrid's name cell.
      cell: (o) => (editable(o) ? (
        <InlineEditCell
          ariaLabel="deal name"
          value={o.name}
          placeholder="Deal name"
          display={(
            <span className="block min-w-0 truncate font-medium text-foreground" title={o.name}>
              {o.name}
            </span>
          )}
          onSave={(v) => saveName(o.id, v)}
        />
      ) : (
        <span className="block min-w-0 truncate font-medium text-foreground" title={o.name}>
          {o.name}
        </span>
      )),
    },
    {
      // sortKey 'account' sorts by the customer's NAME, not the FK — the
      // server reads it through a scalar subquery (UAT: group deals by
      // account). Same key the Leads grid already uses.
      key: 'account', header: 'Account', sortKey: 'account', filterKey: 'account_id',
      hideBelow: 'md', exportField: 'account_name', maxWidthPx: 200,
      // The account NAME lives on `company` in the adapter; `accountId` is the
      // link target.
      cell: (o) => (editable(o) ? (
        <InlineEditCell
          ariaLabel="account"
          value={o.accountId ?? ''}
          display={accountDisplay(o)}
          editor={({ value, commit }) => (
            // clearable={false}: opportunities.account_id is NOT NULL, so a
            // deal always has a customer. Rendering an "×" that the handler
            // then ignores is a dead control — reported, correctly, as broken.
            <AccountPicker
              value={value}
              clearable={false}
              onChange={(id) => { if (id) commit(id); }}
            />
          )}
          // Moving the deal also CLEARS a primary contact that belonged to the
          // old account — the server does it in the same call, so the row comes
          // back consistent rather than pointing at a person at another company.
          onSave={(id) => runEdit(
            () => OpportunitiesApi.updateDetails(o.id, { account_id: id }), 'Account')}
        />
      ) : accountDisplay(o)),
    },
    // Stage sits near the front (not last): it's a primary attribute reviewers
    // scan for, and burying it as the 10th column made it read as "missing".
    {
      // Rendered like the Leads grid's Status (rule 12 — ONE treatment): a
      // coloured dot + label while the deal is open, the StatusBadge pill once
      // it is closed. Flat muted text made every stage look the same.
      key: 'stage', header: 'Stage', sortKey: 'stage', exportField: ['stage', 'close_outcome'], maxWidthPx: 170,
      cell: (o) => {
        const badge = (
        <LifecycleStateCell
          state={o.stage}
          // A provisional win is not a booked win (H-8) — say so in the list.
          label={isClosedStage(o.stage) ? closedStageLabel(o.stage, o.wonProvisional) : stageLabel(o.stage)}
          dotClass={STAGE_DOT[o.stage]}
          terminal={isClosedStage(o.stage)}
          tone={o.stage === 'closed_won' && o.wonProvisional ? 'warning' : undefined}
          title={o.wonProvisional ? 'Won provisionally — revenue is not booked until it is finalized' : undefined}
        />
        );
        // Only ADJACENT stages, and only while the deal is open. Won/Lost are
        // absent by design: reaching them carries evidence gates, the CS
        // handoff and Book-of-Business consequences that belong to
        // close-won / close-lost, not a dropdown.
        const options = editable(o) ? stageOptionsFor(o.stage) : [];
        return options.length > 1 ? (
          <InlineEditCell
            type="select"
            ariaLabel="stage"
            value={o.stage}
            options={options}
            display={badge}
            onSave={(v) => runEdit(() => OpportunitiesApi.changeStage(o.id, v), 'Stage')}
          />
        ) : badge;
      },
    },
    {
      key: 'close', header: 'Est. Close', sortKey: 'close_date', filterKey: CLOSE_FACET_KEY,
      hideBelow: 'lg', exportField: 'expected_close_date',
      cell: (o) => (isOpen(o) ? (
        <InlineEditCell
          type="date"
          ariaLabel="expected close date"
          value={(o.expectedClose || '').slice(0, 10)}
          display={o.expectedClose ? formatDate(o.expectedClose) : '—'}
          onSave={(v) => patchDetails(o.id, { expected_close_date: v || null })}
        />
      ) : (o.expectedClose ? formatDate(o.expectedClose) : '—')),
    },
    {
      key: 'tcv', header: 'Expected TCV', align: 'right', sortKey: 'tcv',
      filterKey: TCV_FACET_KEY, exportField: ['tcv_amount', 'tcv_currency'],
      cell: (o) => (isOpen(o) ? (
        <InlineEditCell
          type="number"
          align="right"
          ariaLabel="expected TCV"
          value={o.value ?? 0}
          display={<span className="tabular-nums">{formatCurrency(o.value ?? 0, o.currency)}</span>}
          onSave={(v) => patchDetails(o.id, { tcv_amount: v === '' ? null : Number(v) })}
        />
      ) : (
        <span className="tabular-nums">{formatCurrency(o.value ?? 0, o.currency)}</span>
      )),
    },
    {
      // RD §H — what the deal ACTUALLY closed at (migration 0071), kept as its
      // own column beside Expected TCV rather than folded into it. Folding
      // them would recreate the exact ambiguity the separate column removes:
      // one number that silently means "estimate" on an open row and
      // "outcome" on a won one.
      //
      // Sorted on `booked` (the COALESCE), not `won_amount`, so the sort
      // agrees with what the cell shows — see OpportunityService
      // ._SORT_EXPRESSIONS.
      //
      // Default-VISIBLE, and `hideBelow: 'lg'` so it yields on narrow
      // screens rather than crushing the eight columns that carry an open
      // deal. It is empty by definition on open pipeline, which is most rows —
      // that emptiness is information ("nothing closed yet"), and a closed
      // amount nobody can find is not an intake, it is a database column.
      // Hideable from the column picker for anyone who disagrees.
      key: 'booked', header: 'Closed Amount', align: 'right', sortKey: 'booked',
      filterKey: BOOKED_FACET_KEY,
      hideBelow: 'lg',
      exportField: ['won_amount', 'won_currency', 'won_amount_source'],
      cell: (o) => {
        // An OPEN deal has closed nothing. Blank, not a zero and not the
        // estimate — either would read as an outcome that has not happened.
        if (isOpen(o)) return <span className="text-muted-foreground">—</span>;
        if (o.stage === 'closed_lost') {
          return <span className="text-muted-foreground">—</span>;
        }
        if (o.wonAmount !== undefined) {
          return (
            <span className="tabular-nums font-medium">
              {formatCurrency(o.wonAmount, o.wonCurrency ?? o.currency)}
            </span>
          );
        }
        // Won, but nothing was captured — every deal won before 0071, and any
        // close where the seller did not state a figure. It books the estimate,
        // so the estimate is what the row is worth; showing it MUTED and
        // marked "est." is the honest rendering. A blank here would be a lie
        // by omission (the deal did contribute revenue), and an unmarked
        // number would claim an outcome nobody stated.
        return (
          <span
            className="tabular-nums text-muted-foreground"
            title="No closed amount was captured — this deal books its pursuit estimate"
          >
            {formatCurrency(o.value ?? 0, o.currency)}
            <span className="ml-1 text-[10px] uppercase">est.</span>
          </span>
        );
      },
    },
    {
      key: 'contact', header: 'Contact', hideBelow: 'xl', defaultHidden: true,
      filterKey: 'primary_contact_id',
      exportField: 'primary_contact_name', maxWidthPx: 200,
      // The contact must belong to the deal's account, so the picker is scoped
      // to it — and a deal with no account has nobody to pick from yet.
      cell: (o) => (editable(o) && o.accountId ? (
        <InlineEditCell
          ariaLabel="primary contact"
          value={o.primaryContactId ?? ''}
          display={o.primaryContactName || '—'}
          editor={({ value, commit }) => (
            // Contact IS nullable, so the "×" stays AND does something:
            // clearing commits an empty value, which the save below sends as
            // null to detach the contact.
            <ContactPicker
              accountId={o.accountId ?? null}
              value={value}
              onChange={(id) => commit(id)}
            />
          )}
          onSave={(id) => runEdit(
            () => OpportunitiesApi.updateDetails(
              o.id, { primary_contact_id: id || null }), 'Contact')}
        />
      ) : (o.primaryContactName || '—')),
    },
    {
      key: 'engagement', header: 'Engagement', hideBelow: 'xl', defaultHidden: true,
      filterKey: 'engagement_type', exportField: 'engagement_type', maxWidthPx: 150,
      cell: (o) => {
        const label = o.engagementType ? (ENGAGEMENT_LABEL[o.engagementType] || o.engagementType) : '—';
        return editable(o) ? (
          <InlineEditCell
            type="select"
            ariaLabel="engagement type"
            value={o.engagementType ?? ''}
            options={ENGAGEMENT_FACET.options}
            display={label}
            onSave={(v) => runEdit(
              () => OpportunitiesApi.updateDetails(o.id, { engagement_type: v }), 'Engagement')}
          />
        ) : label;
      },
    },
    // Visible by default (2026-08-04): probability drives weighted pipeline —
    // hiding it made users think the D365 import had dropped the field.
    {
      key: 'prob', header: 'Prob.', align: 'right', sortKey: 'probability',
      filterKey: PROB_FACET_KEY,
      hideBelow: 'lg', exportField: 'probability_pct',
      cell: (o) => {
        const label = <span className="tabular-nums">{o.probability ?? 0}%</span>;
        // Its own endpoint, not the details PATCH — probability feeds weighted
        // pipeline, so the server keeps its own gate and audit on it.
        return editable(o) ? (
          <InlineEditCell
            type="number"
            align="right"
            ariaLabel="probability"
            value={o.probability ?? 0}
            display={label}
            onSave={(v) => runEdit(
              () => OpportunitiesApi.changeProbability(o.id, Number(v || 0)), 'Probability')}
          />
        ) : label;
      },
    },
    {
      key: 'heat', header: 'Deal Heat', sortKey: 'heat', hideBelow: 'lg', defaultHidden: true, exportField: 'heat', maxWidthPx: 160,
      cell: (o) => o.heat ? (
        <span className="inline-flex items-center gap-2 whitespace-nowrap text-xs font-medium capitalize text-foreground/80">
          <HeatMeter heat={o.heat} /> {o.heat}
        </span>
      ) : '—',
    },
    {
      key: 'region', header: 'Region', hideBelow: 'xl', defaultHidden: true,
      filterKey: 'region_id', exportField: 'region_name', maxWidthPx: 180,
      // Options are the catalogue the Region filter already loaded — no second
      // fetch, and an empty catalogue means no editor rather than a blank list.
      cell: (o) => (editable(o) && regions.length > 0 ? (
        <InlineEditCell
          type="select"
          ariaLabel="region"
          value={o.regionId ?? ''}
          options={regions.map((r) => ({ value: r.id, label: r.name }))}
          display={o.region || '—'}
          onSave={(v) => runEdit(
            () => OpportunitiesApi.updateDetails(o.id, { region_id: v }), 'Region')}
        />
      ) : (o.region || '—')),
    },
    // Owner header funnel drives the same server-side owner facet as the toolbar.
    {
      // `sortKey` matches the Leads grid, where Owner has always sorted. The
      // two grids are the same screen to a user, and a column that sorts on
      // one and not the other reads as a broken column, not a decision.
      key: 'owner', header: 'Owner', sortKey: 'owner',
      hideBelow: 'lg', defaultHidden: ownerHiddenByDefault,
      filterKey: 'owner_user_id', exportField: 'owner_name', maxWidthPx: 180,
      // Reassignment is manager+ server-side and the directory is gated to the
      // same roles — so `owners` is empty for a rep, and they get no editor
      // rather than a dropdown that would 403 on save.
      cell: (o) => (editable(o) && canDelete && owners.length > 0 ? (
        <InlineEditCell
          ariaLabel="owner"
          value={o.ownerUserId ?? ''}
          display={o.owner || '—'}
          // A searchable picker, not a native <select>: the directory runs to
          // dozens of names, and scrolling an unfiltered list to find one is
          // the opposite of quick. UserPicker also shows each person's role,
          // and disambiguates same-named users by email.
          editor={({ value, commit }) => (
            <UserPicker
              value={value}
              clearable={false}  // a deal always has an owner
              onChange={(id) => { if (id) commit(id); }}
            />
          )}
          onSave={(v) => runEdit(
            () => OpportunitiesApi.reassign(o.id, { new_owner_user_id: v }), 'Owner')}
        />
      ) : (o.owner || '—')),
    },
    // When the deal was raised. Visible by default (not defaultHidden like the
    // Leads grid's): pipeline age is the question this column answers, and a
    // column nobody knows to switch on answers nothing. `created` is an
    // accepted server sort key, so the header sorts rather than reordering
    // only the page you can see.
    {
      key: 'created', header: 'Created', sortKey: 'created', hideBelow: 'xl',
      exportField: 'created_at', maxWidthPx: 140,
      cell: (o) => (o.createdAt
        ? <span className="whitespace-nowrap" title={o.createdAt}>{formatDate(o.createdAt)}</span>
        : '—'),
    },
  ];

  // ONE mapping from grid filter state to opportunities API params — consumed
  // by BOTH the page fetch and the export (rule 12). Keeping it single matters
  // most here: the Stage facet partition below is easy to get subtly wrong, and
  // a second copy in an export path would drift the moment either changed.
  // `dateFrom`/`dateTo` were NOT destructured here before, so even if the
  // toolbar had carried a Created range, this function would have dropped it
  // on the floor for both the fetch and the export.
  const toApiParams = ({ q, sort, order, facets, dateFrom, dateTo }: GridFilterState) => {
    // The Stage facet is multi-select and spans two columns: open stages
    // (→ ?stage, scoped open_only) and the won/lost outcomes
    // (→ ?close_outcome). Partition the selected CSV; the backend combines
    // the two lists with OR (open deals in those stages OR closed deals
    // with those outcomes).
    const closeRange = decodeDateFacet(facets[CLOSE_FACET_KEY]);
    const stageVals = (facets.stage || '').split(',').filter(Boolean);
    const openStages = stageVals.filter((v) => !OUTCOME_VALUES.has(v));
    const outcomes = stageVals.filter((v) => OUTCOME_VALUES.has(v));
    return {
      q: q || undefined,
      // Created window — same param names and same inclusive meaning as the
      // Leads grid sends, because it is the same control.
      date_from: dateFrom || undefined,
      date_to: dateTo || undefined,
      // Per-column text filters. Ride facet keys like every other filter, so
      // saved views persist them and the export (this same function) agrees.
      name_contains: facets.name_contains || undefined,
      account_contains: facets.account_contains || undefined,
      // The deep-link PROP scopes the page to one account and wins; the
      // facet is the user's own multi-select. Reading only the prop here is
      // what made the new Account filter tick four companies and change
      // nothing - the value never reached the query.
      account_id: accountId || facets.account_id || undefined,
      stage: openStages.length ? openStages.join(',') : undefined,
      // open_only is EITHER derived from an open-stage selection OR requested by
      // a drill-through. It used to be derived only, so a caller passing
      // open_only through externalFacets was silently ignored and the landing
      // list still showed decided deals.
      open_only: openStages.length || facets.open_only ? true : undefined,
      close_outcome: outcomes.length ? outcomes.join(',') : undefined,
      owner_user_id: facets.owner_user_id || undefined,
      heat: facets.heat || undefined,
      engagement_type: facets.engagement_type || undefined,
      region_id: facets.region_id || undefined,
      primary_contact_id: facets.primary_contact_id || undefined,
      // Arrives only as a DRILL param from Revenue Attainment (there is no
      // offering picker in this toolbar yet); without this line the
      // narrowing would be dropped here and the list would silently widen.
      service_offering_id: facets.service_offering_id || undefined,
      has_promise: facets.has_promise === 'true' ? true : facets.has_promise === 'false' ? false : undefined,
      // Expected-TCV range -> the two INCLUSIVE bounds the API takes. Decoded
      // by the shared helper, never re-parsed here, so the fetch and the export
      // (which is this same function) cannot disagree about what it meant.
      tcv_min: decodeAmount(facets[TCV_FACET_KEY]).min,
      tcv_max: decodeAmount(facets[TCV_FACET_KEY]).max,
      // Probability range -> the same two INCLUSIVE bounds, 0..100.
      prob_min: decodeAmount(facets[PROB_FACET_KEY]).min,
      prob_max: decodeAmount(facets[PROB_FACET_KEY]).max,
      booked_min: decodeAmount(facets[BOOKED_FACET_KEY]).min,
      booked_max: decodeAmount(facets[BOOKED_FACET_KEY]).max,
      // Date-window drills from the KPI tiles. These were built by the page and
      // handed in as facets, but never forwarded here — so "Closing this quarter"
      // and "Won this quarter" landed on the UNFILTERED list while the banner
      // above claimed a window was applied. All four are real query params on
      // GET /opportunities.
      // The KPI drill params win when present (they ARE a close window, and
      // the tile already resolved its own boundary); otherwise the column
      // funnel supplies one.
      //
      // NOTE the +1 day. `close_date_to` is EXCLUSIVE on the server — it is a
      // period boundary, so a quarter is [start, next start) and a deal
      // cannot be counted in two quarters. The picker hands back INCLUSIVE
      // days, because a person choosing "to 31 March" means the 31st. Passing
      // it straight through would silently drop every deal closing on the
      // last day of the range the user picked.
      close_date_from: facets.close_date_from || closeRange.from || undefined,
      close_date_to:
        facets.close_date_to || (closeRange.to ? dayAfter(closeRange.to) : undefined),
      outcome_from: facets.outcome_from || undefined,
      outcome_to: facets.outcome_to || undefined,
      sort, order,
    };
  };

  return (
    <>
    {analyticsOpen && (
      // Opportunity analytics renders as a panel ABOVE the grid (same window).
      // Its stage/owner drills filter the grid below via externalFacets; the
      // grid stays visible so the tabular data updates on selection.
      <div className="mb-3">
        <OpportunityAnalyticsDrawer
          open
          onClose={closeAnalytics}
          onOpen={(id) => navigate(`/deals/${id}`)}
          onFilterGrid={setGridFacets}
          gridFacets={gridFacets}
        />
      </div>
    )}
    <div ref={gridRef}>
    <EntityGrid<Opportunity>
      queryKey={['opportunities', 'grid', accountId ?? '', reloadKey, reloadSignal]}
      columns={columns}
      defaultSort={{ key: 'close_date', order: 'asc' }}
      pageSize={PAGE_SIZE}
      // Created range — presets plus a custom two-date range, the SAME
      // `DateRangeFilter` the Leads toolbar renders. `created_at` is an
      // instant, so the default 'instant' field mode applies: EntityGrid
      // converts the picked local days to UTC bounds before they reach the
      // API, exactly as it does for Leads.
      dateRangeLabel="Created"
      // The two text facets are header-only (see their definitions); they sit
      // in this list because it is the ONE place EntityGrid reads facets from,
      // and `Filters` shows them alongside the rest so a user can find them.
      facets={[STAGE_FACET, OWNER_FACET, NAME_TEXT_FACET, ACCOUNT_MULTI_FACET, CONTACT_MULTI_FACET, CLOSE_FACET, TCV_FACET, BOOKED_FACET, PROB_FACET, HEAT_FACET, ENGAGEMENT_FACET, REGION_FACET, HAS_PROMISE_FACET]}
      externalFacets={{ ...gridFacets, ...(funnelFacets ?? {}) }}
      toolbarActions={appliedFilterChips}
      searchPlaceholder="Filter by keyword…"
      emptyTitle="No opportunities"
      emptyMessage="Nothing matches this filter. Clear the keyword or create a new opportunity."
      rowKey={(o) => o.id}
      // Carry the current list URL (filters, facets, page) so the deal page's
      // Back pill and breadcrumb return to the view the user left, not to an
      // unfiltered list.
      onRowClick={(o) => navigate(`/deals/${o.id}`, returnToState(location))}
      rowActions={(o, ctx) => <RowActionsMenu actions={rowActions(o, ctx)} />}
      selectable={canDelete}
      bulkActions={({ keys, clear, refetch }) => (
        <BulkDeleteAction
          keys={keys} clear={clear} refetch={refetch} noun="opportunity" entityKey="opportunities"
          del={OpportunitiesApi.bulkDelete} restore={OpportunitiesApi.bulkRestore}
        />
      )}
      exportDataset="opportunities"
      exportParams={toApiParams}
      savedViewsEntity="opportunities"
      savedViewsNoun="opportunities"
      deepLinked={deepLinked}
      fetchPage={async ({ page, pageSize, ...filters }) => {
        const r = (await OpportunitiesApi.list({
          ...toApiParams(filters), page, page_size: pageSize,
        })) as { items: Record<string, unknown>[]; total: number };
        return { rows: (r.items ?? []).map(toOpportunity), total: r.total ?? 0 };
      }}
    />
    </div>
    <EditDealDrawer
      open={!!editingOpp}
      opportunity={editingOpp}
      onClose={() => setEditingOpp(null)}
      onSaved={() => { setEditingOpp(null); setReloadKey((k) => k + 1); invalidateOpportunities(); }}
    />
    </>
  );
};

export default OpportunitiesGrid;
