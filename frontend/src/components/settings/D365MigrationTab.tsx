/**
 * Settings → D365 Migration — the UI for the Dynamics 365 first sync.
 *
 * Wraps the existing migration API (nothing re-implemented here):
 *   • REPEATABLE OData pulls (accounts → contacts → leads → opportunities).
 *     Amended 2026-08-20: pulls were once-per-org×entity and the button
 *     disappeared behind a "Slot used" chip afterwards. The org asked for
 *     flexibility, and it is safe because duplicates are prevented per ROW
 *     (normalized-name dedup, source_record_id unique index) rather than by
 *     rationing the button. A pull already IN FLIGHT still hides it, because
 *     the server refuses a concurrent run at the database
 *     (a completed run shows WHEN it ran and what it created — no dead Run
 *     button, no silent 409);
 *   • the CSV corrections path (re-runnable; source keys make re-import
 *     idempotent);
 *   • reconciliation counts.
 *
 * Full recipe: docs/transformation/journeys/D365-MIGRATION-RUNBOOK.md.
 * D365 is READ-ONLY throughout — the connector only ever GETs.
 */
import { useCallback, useEffect, useState } from 'react';
import { motion } from 'framer-motion';
import { toast } from 'sonner';
import { CheckCircle2, ClipboardCopy, CloudDownload, FileUp, Loader2, RefreshCw } from 'lucide-react';
import { buildD365ExtractScript } from '@/lib/migration/d365ExtractScript';
import {
  MigrationApi, Regions,
  type MigrationReport, type MigrationStatus, type RegionRow,
} from '@/lib/api/endpoints';
import { formatApiError } from '@/lib/api/formatError';
import { MigrationReconciliationPanel } from './MigrationReconciliationPanel';
import { ConfirmActionDialog } from '@/components/shared/ConfirmActionDialog';

type Entity = 'accounts' | 'contacts' | 'leads' | 'opportunities';
const PULL_ORDER: Entity[] = ['accounts', 'contacts', 'leads', 'opportunities'];
const LABEL: Record<Entity, string> = {
  accounts: 'Accounts', contacts: 'Contacts', leads: 'Leads', opportunities: 'Opportunities',
};
const CSV_COLUMNS: Record<Entity, string> = {
  accounts: 'name (required), domain, country, industry',
  contacts: 'email (required), first_name, last_name, phone, title, account',
  leads: 'subject, first_name, last_name, company, email, phone, title, source_record_id',
  opportunities: 'name, account (required), amount, currency, stage, status, probability, close_date, source_record_id',
};

const reportSummary = (e: Entity, r: MigrationReport): string => {
  const created = r.accounts_created + r.contacts_created + r.leads_created + r.opportunities_created;
  const skipped = r.accounts_dedup_skipped + r.contacts_dedup_skipped
    + r.leads_dedup_skipped + r.opportunities_dedup_skipped;
  return `${LABEL[e]}: ${created} created, ${skipped} skipped (already present), ${r.errors.length} errors of ${r.total_rows} rows`;
};

export const D365MigrationTab = () => {
  const [status, setStatus] = useState<MigrationStatus | null>(null);
  const [statusError, setStatusError] = useState<string | null>(null);
  const [regions, setRegions] = useState<RegionRow[]>([]);
  const [regionId, setRegionId] = useState('');
  const [running, setRunning] = useState<Entity | null>(null);
  const [confirming, setConfirming] = useState<Entity | null>(null);
  const [lastReport, setLastReport] = useState<{ entity: Entity; report: MigrationReport } | null>(null);
  const [recon, setRecon] = useState<Record<string, number> | null>(null);

  // CSV corrections state
  const [csvEntity, setCsvEntity] = useState<Entity>('accounts');
  const [csvFile, setCsvFile] = useState<File | null>(null);
  const [csvBusy, setCsvBusy] = useState(false);

  // Browser-session extract state
  const [extractUrl, setExtractUrl] = useState('');
  const [copied, setCopied] = useState(false);

  const copyScript = async () => {
    const script = buildD365ExtractScript(extractUrl);
    try {
      await navigator.clipboard.writeText(script);
      setCopied(true);
      toast.success('Script copied — paste it into your Dynamics tab console (F12).');
      window.setTimeout(() => setCopied(false), 4000);
    } catch {
      // Clipboard can be blocked (permissions, http origin). Never leave the
      // user stuck: hand them the script in a window they can copy from.
      const w = window.open('', '_blank');
      if (w) {
        w.document.write(`<pre style="white-space:pre-wrap;font:12px monospace;padding:16px">${
          script.replace(/[<&]/g, (c) => (c === '<' ? '&lt;' : '&amp;'))
        }</pre>`);
        w.document.title = 'D365 extract script — select all and copy';
        toast.info('Clipboard blocked — the script opened in a new tab to copy manually.');
      } else {
        toast.error('Clipboard blocked and the popup was blocked. Allow one of them and retry.');
      }
    }
  };

  const refresh = useCallback(async () => {
    try {
      const s = await MigrationApi.status();
      setStatus(s);
      setStatusError(null);
      // Prefill the extract URL from DYNAMICS_BASE_URL when it is set — it is
      // known even when the secrets are not, so the browser-session path costs
      // no retyping. Never overwrite what the user typed.
      if (s.base_url) setExtractUrl((prev) => prev || s.base_url || '');
    } catch (err) {
      setStatusError(formatApiError(err, "Couldn't load migration status"));
    }
  }, []);

  useEffect(() => {
    void refresh();
    Regions.list()
      .then((rows) => {
        const active = rows.filter((r) => r.is_active !== false);
        setRegions(active);
        if (active.length === 1) setRegionId(active[0].id);
      })
      .catch(() => setRegions([]));
  }, [refresh]);

  const runBy = (e: Entity) => status?.runs.find((r) => r.entity === e);

  const runPull = async (e: Entity) => {
    setRunning(e);
    setLastReport(null);
    try {
      const report =
        e === 'accounts' ? await MigrationApi.pullAccounts(regionId)
        : e === 'contacts' ? await MigrationApi.pullContacts()
        : e === 'leads' ? await MigrationApi.pullLeads(regionId)
        : await MigrationApi.pullOpportunities(regionId);
      setLastReport({ entity: e, report });
      toast.success(reportSummary(e, report));
      await refresh();
    } catch (err) {
      toast.error(formatApiError(err, `${LABEL[e]} pull failed`));
    } finally {
      setRunning(null);
    }
  };

  const runCsv = async () => {
    if (!csvFile) return;
    setCsvBusy(true);
    setLastReport(null);
    try {
      const text = await csvFile.text();
      const report =
        csvEntity === 'accounts' ? await MigrationApi.csvAccounts(text, regionId)
        : csvEntity === 'contacts' ? await MigrationApi.csvContacts(text)
        : csvEntity === 'leads' ? await MigrationApi.csvLeads(text, regionId)
        : await MigrationApi.csvOpportunities(text, regionId);
      setLastReport({ entity: csvEntity, report });
      toast.success(reportSummary(csvEntity, report));
      await refresh();
    } catch (err) {
      toast.error(formatApiError(err, 'CSV import failed'));
    } finally {
      setCsvBusy(false);
    }
  };

  const loadRecon = async () => {
    try {
      setRecon((await MigrationApi.recordCounts()).counts);
    } catch (err) {
      toast.error(formatApiError(err, "Couldn't load reconciliation"));
    }
  };

  const needsRegion = (e: Entity) => e !== 'contacts';
  const regionSelect = (
    <select
      value={regionId}
      onChange={(e) => setRegionId(e.target.value)}
      data-testid="migration-region-select"
      className="rounded-md border border-border bg-background px-2 py-1.5 text-sm"
    >
      <option value="">Landing region…</option>
      {regions.map((r) => (
        <option key={r.id} value={r.id}>{r.name} ({r.code})</option>
      ))}
    </select>
  );

  return (
    <motion.div initial={{ opacity: 0 }} animate={{ opacity: 1 }} className="space-y-6">
      {/* ── Connection ── */}
      <div className="rounded-xl border border-border bg-card p-6 shadow-card">
        <div className="flex items-start justify-between gap-3">
          <div>
            <h3 className="mb-1 text-base font-semibold">Dynamics 365 connection</h3>
            {status === null && !statusError && (
              <p className="text-xs text-muted-foreground"><Loader2 className="mr-1 inline h-3 w-3 animate-spin" />Checking…</p>
            )}
            {statusError && <p className="text-xs text-destructive">{statusError}</p>}
            {status && status.configured && (
              <p className="text-xs text-muted-foreground">
                <CheckCircle2 className="mr-1 inline h-3.5 w-3.5 text-emerald-600" />
                Configured → <span className="font-medium text-foreground">{status.base_url}</span>
                {status.mock && (
                  <span className="ml-2 rounded bg-warning/10 px-1.5 py-0.5 font-medium text-warning">
                    MOCK MODE — set DYNAMICS_DEV_MOCK=false for real data
                  </span>
                )}
              </p>
            )}
            {status && !status.configured && (
              <p className="text-xs text-muted-foreground">
                Not configured. Set <code className="rounded bg-muted px-1">DYNAMICS_TENANT_ID / DYNAMICS_CLIENT_ID / DYNAMICS_CLIENT_SECRET / DYNAMICS_BASE_URL</code> in
                <code className="mx-1 rounded bg-muted px-1">.env</code> and recreate the api container.
                The CSV corrections path below works without any of this.
                Full recipe: <code className="rounded bg-muted px-1">docs/transformation/journeys/D365-MIGRATION-RUNBOOK.md</code>
              </p>
            )}
          </div>
          <button
            onClick={() => void refresh()}
            className="inline-flex items-center gap-1.5 rounded-md border border-border px-2.5 py-1.5 text-xs font-medium hover:bg-accent"
          >
            <RefreshCw className="h-3 w-3" /> Refresh
          </button>
        </div>
      </div>

      {/* ── One-time OData pulls ── */}
      <div className="rounded-xl border border-border bg-card p-6 shadow-card space-y-4">
        <div>
          <h3 className="mb-1 text-base font-semibold">Live pull from Dynamics</h3>
          <p className="text-xs text-muted-foreground">
            Pulls directly from Dynamics (read-only) in order — accounts first, opportunities last.
            Each entity can be pulled <span className="font-medium text-foreground">as often as you like</span>:
            re-running re-reads Dynamics and skips what is already here, so a pull is a
            refresh rather than a duplicate. Only one pull of the same entity may run at a
            time. The CSV path below stays available for offline corrections.
          </p>
        </div>
        {/* The blocking reason is VISIBLE, not tooltip-only: a disabled button
            whose "why" lives in a title attribute reads as a broken button
            (2026-08-05 — a user picked a region and still saw Run pull
            disabled, with no on-screen explanation). */}
        {status && !status.configured && (
          <div className="rounded-lg border border-warning/40 bg-warning/5 p-3 text-xs">
            <p className="font-medium text-warning">Live pull unavailable — the Dynamics connector is not configured.</p>
            <p className="mt-1 text-muted-foreground">
              It needs <code className="rounded bg-muted px-1">DYNAMICS_TENANT_ID</code>,{' '}
              <code className="rounded bg-muted px-1">DYNAMICS_CLIENT_ID</code> and{' '}
              <code className="rounded bg-muted px-1">DYNAMICS_CLIENT_SECRET</code> from an Azure app
              registration (plus a Dataverse application user), then{' '}
              <code className="rounded bg-muted px-1">DYNAMICS_DEV_MOCK=false</code> and an api container recreate.
              Picking a region does not unblock it.
            </p>
            <p className="mt-1 font-medium text-foreground">
              No Azure access? Use <span className="underline">CSV import</span> below — it needs no credentials and imports the same data.
            </p>
          </div>
        )}
        {status?.configured && status.mock && (
          <div className="rounded-lg border border-warning/40 bg-warning/5 p-3 text-xs">
            <p className="font-medium text-warning">Mock mode is on — a pull would import fixture rows, not your tenant's data.</p>
            <p className="mt-1 text-muted-foreground">
              Set <code className="rounded bg-muted px-1">DYNAMICS_DEV_MOCK=false</code> and recreate the api container first.
            </p>
          </div>
        )}
        <div className="flex items-center gap-2 text-xs">
          <span className="text-muted-foreground">Landing region (accounts / leads / opportunities):</span>
          {regionSelect}
          {!regionId && status?.configured && (
            <span className="font-medium text-warning">← pick one to enable the pulls</span>
          )}
        </div>
        <div className="space-y-2">
          {PULL_ORDER.map((e, i) => {
            const run = runBy(e);
            const busy = running === e;
            const blocked = !status?.configured || (needsRegion(e) && !regionId);
            return (
              <div key={e} className="flex items-center justify-between gap-3 rounded-lg border border-border px-3 py-2">
                <div className="min-w-0">
                  <p className="text-sm font-medium">{i + 1}. {LABEL[e]}</p>
                  {run ? (
                    <p className="text-xs text-muted-foreground">
                      <CheckCircle2 className="mr-1 inline h-3 w-3 text-emerald-600" />
                      Last pulled {run.completed_at ? new Date(run.completed_at).toLocaleString() : '— in progress'} —{' '}
                      {run.rows_created} created · {run.rows_skipped} already here · {run.error_count} errors of {run.rows_total} rows
                      {(run.run_count ?? 1) > 1 && ` · ${run.run_count} runs`}
                    </p>
                  ) : (
                    <p className="text-xs text-muted-foreground">Not pulled yet for this org.</p>
                  )}
                </div>
                {/* The button is ALWAYS offered now. It used to disappear
                    behind a "Slot used" chip once an entity had been pulled,
                    which was honest about the old one-time rule and is simply
                    wrong under the new one (2026-08-20: "not strict to one pull
                    — whenever they want they can pull using Run pull").

                    A pull already IN FLIGHT is the one thing that still blocks
                    it: the server refuses a concurrent run at the database, so
                    offering the button would only produce a 409. */}
                <div className="flex shrink-0 items-center gap-2">
                  {run?.running ? (
                    <span className="inline-flex items-center gap-1.5 text-xs text-muted-foreground">
                      <Loader2 className="h-3 w-3 animate-spin" /> Pull in progress
                    </span>
                  ) : (
                    <>
                      {blocked && (
                        <span className="text-xs text-muted-foreground">
                          {!status?.configured ? 'Connector not configured' : 'Pick a region'}
                        </span>
                      )}
                      <button
                        disabled={blocked || busy}
                        onClick={() => setConfirming(e)}
                        data-testid={`pull-${e}`}
                        title={!status?.configured ? 'Connector not configured — see the notice above' : (needsRegion(e) && !regionId ? 'Pick a landing region first' : undefined)}
                        className="inline-flex shrink-0 items-center gap-1.5 rounded-md bg-primary px-3 py-1.5 text-xs font-medium text-primary-foreground disabled:cursor-not-allowed disabled:opacity-50"
                      >
                        {busy ? <Loader2 className="h-3 w-3 animate-spin" /> : <CloudDownload className="h-3 w-3" />}
                        {busy ? 'Pulling…' : run ? 'Pull again' : 'Run pull'}
                      </button>
                    </>
                  )}
                </div>
              </div>
            );
          })}
        </div>
      </div>

      {/* ── Browser-session extract (no credentials) ── */}
      <div className="rounded-xl border border-border bg-card p-6 shadow-card space-y-3">
        <div>
          <h3 className="mb-1 text-base font-semibold">Extract with your own Dynamics login (no credentials needed)</h3>
          <p className="text-xs text-muted-foreground">
            This is the path when you have no Azure app registration: if you can SEE the records in
            Dynamics, your signed-in session can read them. Copy the script below, run it in a
            Dynamics tab, and it downloads four CSVs already shaped for the importer — stages,
            won/lost outcomes, currencies, 2-letter countries and D365 record ids all mapped for you.
            It only ever <span className="font-medium text-foreground">reads</span> from Dynamics.
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2 text-xs">
          <span className="text-muted-foreground">Your Dynamics URL:</span>
          <input
            type="text"
            value={extractUrl}
            onChange={(e) => setExtractUrl(e.target.value)}
            placeholder="https://yourorg.crm.dynamics.com"
            data-testid="extract-url-input"
            className="min-w-[280px] flex-1 rounded-md border border-border bg-background px-2 py-1.5 text-sm"
          />
          <button
            onClick={copyScript}
            disabled={!extractUrl.trim()}
            data-testid="copy-extract-script"
            className="inline-flex items-center gap-1.5 rounded-md bg-primary px-3 py-1.5 text-xs font-medium text-primary-foreground disabled:cursor-not-allowed disabled:opacity-50"
          >
            {copied ? <CheckCircle2 className="h-3 w-3" /> : <ClipboardCopy className="h-3 w-3" />}
            {copied ? 'Copied' : 'Copy extract script'}
          </button>
        </div>
        <ol className="ml-4 list-decimal space-y-1.5 text-xs text-muted-foreground">
          <li>Sign in to Dynamics 365 in another browser tab (any page of your org).</li>
          <li>
            In <span className="font-medium text-foreground">that</span> tab open the developer console:{' '}
            <kbd className="rounded border border-border bg-muted px-1">F12</kbd> (or{' '}
            <kbd className="rounded border border-border bg-muted px-1">Ctrl</kbd>+
            <kbd className="rounded border border-border bg-muted px-1">Shift</kbd>+
            <kbd className="rounded border border-border bg-muted px-1">J</kbd>, or right-click →
            Inspect), then pick the <span className="font-medium text-foreground">Console</span> tab.
            Click next to the <code className="rounded bg-muted px-1">&gt;</code> prompt.
          </li>
          <li>
            Paste and press Enter.{' '}
            <span className="font-medium text-foreground">
              First time, Chrome/Edge refuses the paste and asks you to type{' '}
              <code className="rounded bg-muted px-1">allow pasting</code> + Enter
            </span>{' '}
            — do that once, then paste again. (It is the browser protecting you from pasting code you
            haven't read; the script is above if you want to read it first.)
          </li>
          <li>
            It logs progress per entity, then downloads{' '}
            <code className="rounded bg-muted px-1">d365-accounts.csv</code>,{' '}
            <code className="rounded bg-muted px-1">d365-contacts.csv</code>,{' '}
            <code className="rounded bg-muted px-1">d365-leads.csv</code>,{' '}
            <code className="rounded bg-muted px-1">d365-opportunities.csv</code> to your Downloads
            folder. <span className="font-medium text-foreground">Click Allow</span> if the browser
            asks about downloading multiple files.
          </li>
          <li>Upload them below <span className="font-medium text-foreground">in that order</span> — accounts must exist before the records that reference them.</li>
        </ol>
        <p className="text-xs text-muted-foreground">
          If the console reports that your user has no security roles, a Dynamics admin has to grant
          one — no script can work around Dynamics' own permissions.
        </p>
      </div>

      {/* ── CSV corrections ── */}
      <div className="rounded-xl border border-border bg-card p-6 shadow-card space-y-3">
        <div>
          <h3 className="mb-1 text-base font-semibold">CSV import (corrections path)</h3>
          <p className="text-xs text-muted-foreground">
            Re-runnable any time — rows already imported are skipped, never duplicated.
            Import accounts before anything that references them.
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <select
            value={csvEntity}
            onChange={(e) => setCsvEntity(e.target.value as Entity)}
            data-testid="csv-entity-select"
            className="rounded-md border border-border bg-background px-2 py-1.5 text-sm"
          >
            {PULL_ORDER.map((e) => <option key={e} value={e}>{LABEL[e]}</option>)}
          </select>
          <input
            type="file"
            accept=".csv,text/csv"
            data-testid="csv-file-input"
            onChange={(e) => setCsvFile(e.target.files?.[0] ?? null)}
            className="block text-sm text-foreground file:mr-3 file:rounded-md file:border-0 file:bg-secondary file:px-3 file:py-1.5 file:text-sm file:cursor-pointer"
          />
          <button
            disabled={!csvFile || csvBusy || (csvEntity !== 'contacts' && !regionId)}
            onClick={() => void runCsv()}
            data-testid="csv-import-button"
            className="inline-flex items-center gap-1.5 rounded-md bg-primary px-3 py-1.5 text-xs font-medium text-primary-foreground disabled:cursor-not-allowed disabled:opacity-50"
          >
            {csvBusy ? <Loader2 className="h-3 w-3 animate-spin" /> : <FileUp className="h-3 w-3" />}
            {csvBusy ? 'Importing…' : 'Import CSV'}
          </button>
        </div>
        <p className="text-xs text-muted-foreground">
          Columns for {LABEL[csvEntity]}: <code className="rounded bg-muted px-1 py-0.5">{CSV_COLUMNS[csvEntity]}</code>
        </p>
      </div>

      {/* ── Last result ── */}
      {lastReport && (
        <div className="rounded-xl border border-border bg-card p-6 shadow-card space-y-2">
          <h3 className="text-base font-semibold">Last run — {LABEL[lastReport.entity]}</h3>
          <p className="text-sm">{reportSummary(lastReport.entity, lastReport.report)}</p>
          {lastReport.report.errors.length > 0 && (
            <div className="rounded-lg border border-warning/40 bg-warning/5 p-3">
              <p className="mb-1 text-xs font-medium text-warning">
                {lastReport.report.errors.length} rows were refused (honest errors — nothing was guessed):
              </p>
              <ul className="max-h-40 space-y-0.5 overflow-y-auto text-xs text-muted-foreground">
                {lastReport.report.errors.slice(0, 25).map((e, i) => <li key={i}>• {e}</li>)}
                {lastReport.report.errors.length > 25 && (
                  <li>…and {lastReport.report.errors.length - 25} more.</li>
                )}
              </ul>
            </div>
          )}
        </div>
      )}

      {/* The migration's DELIVERABLE (006 §6) — did everything arrive?
          Above the headcount below it, because that is the question, and the
          headcount is only context. */}
      <MigrationReconciliationPanel />

      {/* ── Record counts ── */}
      <div className="rounded-xl border border-border bg-card p-6 shadow-card">
        <div className="flex items-center justify-between gap-3">
          <div>
            <h3 className="mb-1 text-base font-semibold">Record counts</h3>
            {recon ? (
              <p className="text-sm">
                {Object.entries(recon).map(([k, v]) => `${k}: ${v.toLocaleString()}`).join('  ·  ')}
              </p>
            ) : (
              <p className="text-xs text-muted-foreground">Live row counts in this org, for checking against the source.</p>
            )}
          </div>
          <button
            onClick={() => void loadRecon()}
            data-testid="recon-button"
            className="inline-flex items-center gap-1.5 rounded-md border border-border px-2.5 py-1.5 text-xs font-medium hover:bg-accent"
          >
            <RefreshCw className="h-3 w-3" /> Count now
          </button>
        </div>
      </div>

      {/* One-time pulls consume the org's only slot — always a deliberate,
          confirmed act (shared dialog, rule 12 — never a bespoke modal). */}
      <ConfirmActionDialog
        open={confirming !== null}
        onClose={() => setConfirming(null)}
        tone="default"
        title={confirming ? `Run the ${LABEL[confirming]} pull?` : ''}
        confirmLabel="Run pull"
        message={
          confirming
            ? `This pulls every ${LABEL[confirming].toLowerCase()} record from Dynamics into this org. It can run ONLY ONCE per org — after it completes, corrections go through the CSV path. Dynamics itself is never modified.`
            : ''
        }
        onConfirm={async () => {
          const e = confirming;
          setConfirming(null);
          if (e) await runPull(e);
        }}
      />
    </motion.div>
  );
};
