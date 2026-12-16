/**
 * Audit log — the organisation-wide history, for administrators.
 *
 * The companion to the per-record Changes segment on Account / Lead /
 * Opportunity. Same reader underneath (`GET /audit`), different question:
 * a record's own panel answers "what happened to THIS deal", this answers
 * "what happened across the org, by whom, when".
 *
 * It lives in Settings because it is an administrative screen, not daily flow
 * (CLAUDE.md rule 10), and it is org_admin / super_admin only — a record's own
 * history rides that record's visibility, but cross-record browsing is a
 * different privilege. The server is the real gate; this panel just avoids
 * showing a page that would 403.
 *
 * WHAT IT DELIBERATELY DOES NOT SHOW. `auth.*` and `email.*` rows are excluded
 * server-side: they carry email addresses and identity-provider ids and belong
 * to a SECURITY log with a different audience and a different retention
 * question. Sync/agent bookkeeping is hidden until asked for, because CLM status
 * polling alone is ~68% of the rows and would bury everything a person did.
 */
import { useCallback, useEffect, useState } from 'react';
import { History, RefreshCw, Search, X } from 'lucide-react';

import { Tabs, TabsList, TabsTrigger } from '@/components/ui/tabs';
import { ExportMenu, TOOLBAR_BUTTON_CLASS } from '@/components/shared/ExportMenu';
import { DateField } from '@/components/shared/DateField';
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select';
import {
  Audit, Users as UsersApi,
  type AuditEntry, type AuditActionFacet, type UserDirectoryItem,
} from '@/lib/api/endpoints';
import { formatApiError } from '@/lib/api/formatError';
import { formatDateTime } from '@/lib/format';

const PAGE_SIZE = 50;

const ENTITY_TABS: { key: string; label: string }[] = [
  { key: '', label: 'Everything' },
  { key: 'opportunities', label: 'Opportunities' },
  { key: 'leads', label: 'Leads' },
  { key: 'accounts', label: 'Accounts' },
  { key: 'contacts', label: 'Contacts' },
];

// A label + the SHARED DateField (rule 12). This used to be a second,
// page-embedded picker; the shared component now owns the theming AND the
// placement (side/sideOffset/collisionPadding), so there is one calendar in the
// product rather than one per form. `disablePast` stays OFF here — an audit
// filter looks backwards by definition.
const DateFilter = ({
  label, value, onChange, testid,
}: { label: string; value: string; onChange: (iso: string) => void; testid: string }) => (
  <label className="flex flex-col gap-1 text-xs text-muted-foreground">
    {label}
    <DateField
      value={value}
      onChange={onChange}
      placeholder="Any date"
      allowClear={false}
      triggerClassName="h-9 min-w-[150px] rounded-md border-input px-2"
      data-testid={testid}
    />
  </label>
);

export const AuditLogPanel = ({ showHeading = true }: { showHeading?: boolean } = {}) => {
  const [entity, setEntity] = useState('');
  const [action, setAction] = useState('');
  const [userId, setUserId] = useState('');
  const [dateFrom, setDateFrom] = useState('');
  const [dateTo, setDateTo] = useState('');
  const [includeSystem, setIncludeSystem] = useState(false);
  const [page, setPage] = useState(0);

  const [rows, setRows] = useState<AuditEntry[]>([]);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const [facets, setFacets] = useState<AuditActionFacet[]>([]);
  const [people, setPeople] = useState<UserDirectoryItem[]>([]);

  // Filter OPTIONS come from the server so the dropdown offers what actually
  // exists in this org rather than every action the codebase can emit.
  useEffect(() => {
    Audit.actions().then(setFacets).catch(() => setFacets([]));
    UsersApi.directory().then((r) => setPeople(Array.isArray(r) ? r : [])).catch(() => setPeople([]));
  }, []);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const res = await Audit.global({
        entity_type: entity || undefined,
        action: action || undefined,
        user_id: userId || undefined,
        date_from: dateFrom || undefined,
        date_to: dateTo || undefined,
        include_system: includeSystem,
        limit: PAGE_SIZE,
        offset: page * PAGE_SIZE,
      });
      setRows(res.items ?? []);
      setTotal(res.total ?? 0);
    } catch (err) {
      setError(formatApiError(err, 'Could not load the audit log'));
      setRows([]);
      setTotal(0);
    } finally {
      setLoading(false);
    }
  }, [entity, action, userId, dateFrom, dateTo, includeSystem, page]);

  useEffect(() => { void load(); }, [load]);

  // Any filter change invalidates the page cursor — otherwise a narrower filter
  // can land the reader on page 4 of a 2-page result and look empty.
  const onFilter = (fn: () => void) => { fn(); setPage(0); };

  const from = total === 0 ? 0 : page * PAGE_SIZE + 1;
  const to = Math.min(total, (page + 1) * PAGE_SIZE);
  const pages = Math.max(1, Math.ceil(total / PAGE_SIZE));

  return (
    <div className="space-y-4">
      {showHeading && (
      <div>
        <h3 className="inline-flex items-center gap-2 text-sm font-semibold">
          <History className="h-4 w-4 text-primary" />
          Audit log
        </h3>
        <p className="mt-1 text-xs text-muted-foreground">
          Every recorded change across the organisation — what changed, when, and who
          changed it. A single record&rsquo;s own history is on the record itself, under
          Activity &rsaquo; Changes. Sign-in and outbound-email events are not shown here;
          they belong to the security log.
        </p>
      </div>
      )}

      {/* The two card-level actions ride the tab row, top-right: they act on
          the whole card (download what is filtered / re-read it), not on any one
          filter, so they belong beside the card's own title band rather than
          trailing the filter controls. Both wear TOOLBAR_BUTTON_CLASS — the one
          shared toolbar-button constant — so they are the same height, padding
          and type size by construction and cannot drift apart. */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <Tabs value={entity} onValueChange={(v) => onFilter(() => setEntity(v))}>
          <TabsList>
            {ENTITY_TABS.map((t) => (
              <TabsTrigger key={t.key || 'all'} value={t.key} data-testid={`audit-tab-${t.key || 'all'}`}>
                {t.label}
              </TabsTrigger>
            ))}
          </TabsList>
        </Tabs>

        <div className="flex items-center gap-2">
          {/* Downloads EXACTLY what the filters show — the route calls the same
              `global_log` this page does, so filter and scope parity are
              structural rather than hand-maintained. Every file leaves its own
              `export.generated` audit row, so pulling the audit trail is itself
              audited. */}
          <ExportMenu
            dataset="audit"
            noun="audit entries"
            count={total}
            params={{
              entity_type: entity || undefined,
              action: action || undefined,
              user_id: userId || undefined,
              date_from: dateFrom || undefined,
              date_to: dateTo || undefined,
              include_system: includeSystem,
            }}
          />
          <button type="button" onClick={() => void load()} className={TOOLBAR_BUTTON_CLASS}>
            <RefreshCw className="h-4 w-4" /> Refresh
          </button>
        </div>
      </div>

      <div className="flex flex-wrap items-end gap-2">
        {/* Themed Select, not a native <select>: the native dropdown is drawn
            by the browser, so it cannot match the app and rendered its list
            OVER the page header. Radix draws it in-app and below the trigger. */}
        <label className="flex flex-col gap-1 text-xs text-muted-foreground">
          Action
          <Select value={action || '__any'} onValueChange={(v) => onFilter(() => setAction(v === '__any' ? '' : v))}>
            <SelectTrigger className="h-9 min-w-[230px]" data-testid="audit-filter-action">
              <SelectValue placeholder="Any action" />
            </SelectTrigger>
            <SelectContent position="popper" side="bottom" sideOffset={6} className="max-h-72">
              <SelectItem value="__any">Any action</SelectItem>
              {facets.map((f) => (
                <SelectItem key={f.action} value={f.action}>{f.label} ({f.count})</SelectItem>
              ))}
            </SelectContent>
          </Select>
        </label>

        <label className="flex flex-col gap-1 text-xs text-muted-foreground">
          Changed by
          <Select value={userId || '__any'} onValueChange={(v) => onFilter(() => setUserId(v === '__any' ? '' : v))}>
            <SelectTrigger className="h-9 min-w-[190px]" data-testid="audit-filter-user">
              <SelectValue placeholder="Anyone" />
            </SelectTrigger>
            <SelectContent position="popper" side="bottom" sideOffset={6} className="max-h-72">
              <SelectItem value="__any">Anyone</SelectItem>
              {people.map((u) => (
                <SelectItem key={u.id} value={u.id}>{u.full_name || u.email}</SelectItem>
              ))}
            </SelectContent>
          </Select>
        </label>

        <DateFilter label="From" value={dateFrom} testid="audit-filter-from"
          onChange={(v) => onFilter(() => setDateFrom(v))} />
        <DateFilter label="To" value={dateTo} testid="audit-filter-to"
          onChange={(v) => onFilter(() => setDateTo(v))} />

      </div>

      {/* The system toggle sits on its OWN row beneath the filters rather than
          trailing after the date fields: it is not a filter field, it has no
          label column, and inline it broke the alignment of the row it was
          appended to. It is alone here by design — Export and Refresh moved up
          to the tab row because they act on the card, not on the result set. */}
      <div className="flex flex-wrap items-center gap-2 border-t border-border/60 pt-3">
        <label
          className="flex items-center gap-1.5 text-xs text-muted-foreground"
          title="Changes made by the system rather than a person: contract syncing, AI agent runs and notifications. Hidden by default because they outnumber human changes."
        >
          <input type="checkbox" checked={includeSystem}
            onChange={(e) => onFilter(() => setIncludeSystem(e.target.checked))}
            data-testid="audit-filter-system" />
          Also show changes made by the system
        </label>

      </div>

      {error && (
        <p className="rounded-lg border border-destructive/30 bg-destructive/5 px-3 py-2 text-xs text-destructive">
          {error}
        </p>
      )}

      {loading ? (
        <p className="text-xs text-muted-foreground">Loading…</p>
      ) : rows.length === 0 ? (
        /* Deliberately distinct from the error state above: "nothing matched"
           is an answer, not a failure. */
        <div className="flex flex-col items-center gap-1 rounded-lg border border-dashed border-border py-10 text-center">
          <Search className="h-5 w-5 text-muted-foreground" />
          <p className="text-sm font-medium">No matching activity</p>
          <p className="text-xs text-muted-foreground">
            {includeSystem
              ? 'Nothing was recorded for these filters.'
              : 'Nothing was recorded for these filters. Sync and automated events are excluded — tick the box above to include them.'}
          </p>
        </div>
      ) : (
        <div className="overflow-x-auto rounded-lg border border-border">
          <table className="w-full text-sm">
            <thead className="bg-muted/40 text-xs uppercase tracking-wider text-muted-foreground">
              <tr>
                <th className="px-3 py-2 text-left font-semibold">When</th>
                <th className="px-3 py-2 text-left font-semibold">Who</th>
                <th className="px-3 py-2 text-left font-semibold">What</th>
                <th className="px-3 py-2 text-left font-semibold">Record</th>
                <th className="px-3 py-2 text-left font-semibold">Change</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((r) => (
                <tr key={r.id} className="border-t border-border/60 align-top">
                  <td className="whitespace-nowrap px-3 py-2 text-xs text-muted-foreground">
                    {r.ts ? formatDateTime(r.ts) : '—'}
                  </td>
                  <td className="px-3 py-2 text-xs">{r.actor_name ?? 'System'}</td>
                  <td className="px-3 py-2">
                    <span className="text-sm">{r.action_label}</span>
                    {r.category === 'system' && (
                      <span className="ml-1.5 rounded-full bg-muted px-1.5 py-0.5 text-[11px] text-muted-foreground">
                        System
                      </span>
                    )}
                  </td>
                  <td className="px-3 py-2 text-xs">
                    {r.entity_label ?? <span className="italic text-muted-foreground">(deleted)</span>}
                  </td>
                  <td className="px-3 py-2">
                    {r.changes.length === 0 ? (
                      <span className="text-xs text-muted-foreground">—</span>
                    ) : (
                      <ul className="space-y-0.5">
                        {r.changes.map((c) => (
                          <li key={c.field} className="text-xs">
                            <span className="text-muted-foreground">{c.field_label}: </span>
                            {c.previous_missing ? (
                              <span className="italic text-muted-foreground" title="No earlier value was captured for this field.">
                                not recorded
                              </span>
                            ) : (
                              <span className="text-muted-foreground line-through decoration-muted-foreground/40">
                                {c.previous ?? '(empty)'}
                              </span>
                            )}
                            <span aria-hidden className="mx-1 text-muted-foreground">&rarr;</span>
                            <span className="font-medium">{c.current ?? '(cleared)'}</span>
                          </li>
                        ))}
                      </ul>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      {total > 0 && (
        <div className="flex items-center justify-between gap-2 text-xs text-muted-foreground">
          <span>{from}&ndash;{to} of {total}</span>
          <div className="flex items-center gap-2">
            <span>Page {page + 1} / {pages}</span>
            <button
              type="button"
              onClick={() => setPage((p) => Math.max(0, p - 1))}
              disabled={page === 0 || loading}
              aria-label="Previous page"
              className="rounded-md border border-border px-2 py-1 hover:bg-accent disabled:opacity-40"
            >
              Prev
            </button>
            <button
              type="button"
              onClick={() => setPage((p) => p + 1)}
              disabled={to >= total || loading}
              aria-label="Next page"
              className="rounded-md border border-border px-2 py-1 hover:bg-accent disabled:opacity-40"
            >
              Next
            </button>
          </div>
        </div>
      )}
    </div>
  );
};

export default AuditLogPanel;
