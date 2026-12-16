/**
 * The migration reconciliation report + its sign-off (006 §6).
 *
 * The migration's deliverable, and the one screen that answers "did everything
 * arrive?". It does that by showing TWO INDEPENDENT SOURCES side by side and
 * naming the difference:
 *
 *   • Source rows / Imported / Already held / Refused — the import LEDGER;
 *   • Live — the records actually carrying that source key, counted now.
 *
 * The two gap columns are the whole point and are deliberately given their own
 * space rather than being folded into a single "status":
 *
 *   Unaccounted — rows the ledger cannot place. A defect in the importer.
 *   Live gap    — imported-per-the-ledger minus records that exist. Positive
 *                 means records were created and have since been deleted;
 *                 negative means something else put records under this key.
 *
 * A separate component rather than more of `D365MigrationTab`, which is
 * already long — and because this is the piece that outlives the OData pull
 * buttons beside it (those retire with B6).
 */
import { Fragment, useCallback, useEffect, useState } from 'react';
import { toast } from 'sonner';
import { CheckCircle2, ChevronDown, ChevronRight, RefreshCw, ShieldCheck, TriangleAlert } from 'lucide-react';
import { MigrationApi } from '@/lib/api/endpoints';
import type { MigrationReconciliation } from '@/lib/api/endpoints';
import { formatApiError } from '@/lib/api/formatError';
import { useFieldGuard } from '@/lib/forms/useFieldGuard';
import { FieldError } from '@/components/shared/FieldError';
import { cn } from '@/lib/utils';

/** Verdict → how it reads. The wording is the report's whole contribution, so
 *  it lives in one place: "reconciled with refusals" is a PASS and must not
 *  look like a warning, while "in progress" must not look like a pass. */
const VERDICT: Record<string, { label: string; tone: string; hint: string }> = {
  clean: {
    label: 'Clean',
    tone: 'border-success/40 bg-success/10 text-success',
    hint: 'Every row became a record or was already held.',
  },
  reconciled_with_refusals: {
    label: 'Reconciled, with refusals',
    tone: 'border-success/40 bg-success/10 text-success',
    hint: 'Every row is accounted for. Some were refused — review them below, then sign off if you accept them.',
  },
  in_progress: {
    label: 'In progress',
    tone: 'border-warning/40 bg-warning/10 text-warning',
    hint: 'Rows are still awaiting review, or an entity has not been imported yet. A partly-run migration cannot be signed off.',
  },
  discrepancy: {
    label: 'Discrepancy',
    tone: 'border-destructive/40 bg-destructive/10 text-destructive',
    hint: 'Rows are unaccounted for, or the live records disagree with the import ledger. Resolve before signing.',
  },
  not_started: {
    label: 'Not started',
    tone: 'border-border bg-muted text-muted-foreground',
    hint: 'Nothing has been imported under this source system yet.',
  },
};

const NUM = 'px-2 py-1.5 text-right tabular-nums';

export const MigrationReconciliationPanel = () => {
  // Pre-filled, because 'dynamics' is what this migration is. Editable
  // because an org that also imported a Salesforce list has a second,
  // separate reconciliation — mixing them would make either verdict
  // meaningless.
  const [sourceSystem, setSourceSystem] = useState('dynamics');
  const [report, setReport] = useState<MigrationReconciliation | null>(null);
  const [busy, setBusy] = useState(false);
  const [note, setNote] = useState('');
  const [open, setOpen] = useState<string | null>(null);
  const guard = useFieldGuard<'note' | 'sourceSystem'>();

  const load = useCallback(async (system: string) => {
    const wanted = system.trim();
    if (!wanted) {
      guard.block('sourceSystem', 'Name the source system to reconcile, e.g. dynamics.');
      return;
    }
    setBusy(true);
    try {
      setReport(await MigrationApi.reconciliation(wanted));
      guard.clear();
    } catch (err) {
      setReport(null);
      toast.error(formatApiError(err, "Couldn't load the reconciliation"));
    } finally {
      setBusy(false);
    }
  }, [guard]);

  // Loaded on mount: a report nobody pressed a button for is one more chance
  // that somebody signs a cutover without having looked.
  useEffect(() => { void load('dynamics'); /* eslint-disable-next-line */ }, []);

  const sign = async () => {
    if (note.trim().length < 3) {
      return guard.block('note', 'Say what you checked — a signature with no statement is not evidence.');
    }
    guard.clear();
    setBusy(true);
    try {
      setReport(await MigrationApi.signReconciliation(sourceSystem.trim(), note.trim()));
      setNote('');
      toast.success('Reconciliation signed off.');
    } catch (err) {
      toast.error(formatApiError(err, "Couldn't sign the reconciliation"));
    } finally {
      setBusy(false);
    }
  };

  const verdict = report ? (VERDICT[report.verdict] ?? VERDICT.not_started) : null;

  return (
    <div className="rounded-xl border border-border bg-card p-6 shadow-card">
      <div className="mb-3 flex flex-wrap items-start justify-between gap-3">
        <div>
          <h3 className="mb-1 text-base font-semibold">Migration reconciliation</h3>
          <p className="text-xs text-muted-foreground">
            Did everything arrive? Compares what the import ledger says against the
            records that actually exist, and names the difference.
          </p>
        </div>
        <div className="flex items-center gap-2">
          <input
            aria-label="Source system"
            value={sourceSystem}
            {...guard.mark('sourceSystem')}
            onChange={(e) => setSourceSystem(e.target.value)}
            placeholder="dynamics"
            className={cn(
              'h-8 w-40 rounded-md border border-border bg-background px-2 text-sm outline-none focus:border-primary',
              guard.bad('sourceSystem'),
            )}
          />
          <button
            onClick={() => void load(sourceSystem)}
            disabled={busy}
            data-testid="reconciliation-refresh"
            className="inline-flex items-center gap-1.5 rounded-md border border-border px-2.5 py-1.5 text-xs font-medium hover:bg-accent disabled:opacity-50"
          >
            <RefreshCw className={cn('h-3 w-3', busy && 'animate-spin')} /> Reconcile
          </button>
        </div>
      </div>
      <FieldError guard={guard} field="sourceSystem" />

      {report && verdict && (
        <>
          <div className={cn('mb-3 rounded-lg border px-3 py-2 text-xs', verdict.tone)}>
            <span className="font-semibold">{verdict.label}</span>
            <span className="ml-2 opacity-90">{verdict.hint}</span>
          </div>

          <div className="overflow-x-auto rounded-lg border border-border">
            <table className="w-full text-xs">
              <thead className="bg-muted/50 text-muted-foreground">
                <tr>
                  <th className="px-2 py-1.5 text-left font-medium">Entity</th>
                  <th className="px-2 py-1.5 text-right font-medium">Source rows</th>
                  <th className="px-2 py-1.5 text-right font-medium">Imported</th>
                  <th className="px-2 py-1.5 text-right font-medium" title="Not created because we already hold that record — the desired outcome of a re-run">Already held</th>
                  <th className="px-2 py-1.5 text-right font-medium">Refused</th>
                  <th className="px-2 py-1.5 text-right font-medium" title="Awaiting review, or accepted but not yet committed — not imported">In flight</th>
                  <th className="px-2 py-1.5 text-right font-medium" title="Records carrying this source key right now, counted independently of the ledger">Live</th>
                  <th className="px-2 py-1.5 text-right font-medium" title="Rows the ledger cannot place — a defect in the importer, not the data">Unaccounted</th>
                  <th className="px-2 py-1.5 text-right font-medium" title="Imported per the ledger, minus records that actually exist">Live gap</th>
                </tr>
              </thead>
              <tbody>
                {report.entities.map((e) => {
                  const bad = e.unaccounted !== 0 || e.live_gap !== 0 || e.unknown > 0;
                  const expandable = e.refusals.length > 0;
                  return (
                    <Fragment key={e.entity}>
                      <tr className="border-t border-border">
                        <td className="px-2 py-1.5">
                          {expandable ? (
                            <button
                              type="button"
                              onClick={() => setOpen(open === e.entity ? null : e.entity)}
                              className="inline-flex items-center gap-1 font-medium hover:underline"
                            >
                              {open === e.entity
                                ? <ChevronDown className="h-3 w-3" />
                                : <ChevronRight className="h-3 w-3" />}
                              {e.entity}
                            </button>
                          ) : (
                            <span className="font-medium capitalize">{e.entity}</span>
                          )}
                        </td>
                        <td className={NUM}>{e.source_rows.toLocaleString()}</td>
                        <td className={NUM}>{e.imported.toLocaleString()}</td>
                        <td className={cn(NUM, 'text-muted-foreground')}>{e.already_held.toLocaleString()}</td>
                        <td className={cn(NUM, e.refused > 0 && 'font-medium text-warning')}>{e.refused.toLocaleString()}</td>
                        <td className={cn(NUM, e.in_flight > 0 && 'font-medium text-warning')}>{e.in_flight.toLocaleString()}</td>
                        <td className={NUM}>{e.live_records.toLocaleString()}</td>
                        {/* Zero is shown as an em-dash, not "0": a column of
                            zeros trains the eye to skip it, and these are the
                            two numbers that must not be skipped. */}
                        <td className={cn(NUM, e.unaccounted !== 0 && 'font-semibold text-destructive')}>
                          {e.unaccounted === 0 ? '—' : e.unaccounted.toLocaleString()}
                        </td>
                        <td className={cn(NUM, e.live_gap !== 0 && 'font-semibold text-destructive')}>
                          {e.live_gap === 0 ? '—' : e.live_gap.toLocaleString()}
                        </td>
                      </tr>
                      {open === e.entity && (
                        <tr className="border-t border-border bg-muted/30">
                          <td colSpan={9} className="px-3 py-2">
                            {/* ENUMERATED, not just counted. "27 refused" is
                                the start of a reconciliation; the org has to
                                see which 27 before it can decide whether to
                                fix the sheet or accept the loss. */}
                            <p className="mb-1.5 font-medium">Refused rows</p>
                            <ul className="space-y-1">
                              {e.refusals.map((r) => (
                                <li key={`${r.file_name}-${r.row}`} className="text-muted-foreground">
                                  <span className="font-medium text-foreground">
                                    {r.file_name} row {r.row}
                                  </span>
                                  {' · '}{r.identity}{' — '}{r.reason}
                                </li>
                              ))}
                            </ul>
                          </td>
                        </tr>
                      )}
                    </Fragment>
                  );
                })}
              </tbody>
            </table>
          </div>

          {/* Stated, never inferred: a clean verdict here is not a claim that
              the whole migration is done. 006 §6 also wants 24 months of
              activities, which this importer cannot carry. */}
          {report.not_covered.length > 0 && (
            <p className="mt-2 text-[11px] text-muted-foreground">
              Covers {report.scope.join(', ')}. Not covered:{' '}
              <span className="font-medium text-foreground">{report.not_covered.join(', ')}</span>
              {' '}— a clean verdict here does not mean the whole migration is complete.
            </p>
          )}

          {/* ── the sign-off ── */}
          <div className="mt-4 rounded-lg border border-border bg-muted/30 p-3">
            {report.signed ? (
              <div className="text-xs">
                <p className="flex items-center gap-1.5 font-semibold text-success">
                  <ShieldCheck className="h-3.5 w-3.5" />
                  Signed off {new Date(report.signed.signed_at).toLocaleString()}
                </p>
                {report.signed.note && (
                  <p className="mt-1 text-muted-foreground">“{report.signed.note}”</p>
                )}
                {/* Drift is the point of keeping the counts as signed: if the
                    table above no longer matches them, the signature is
                    describing a state that has since changed. */}
                {report.signed.verdict_at_signing !== report.verdict && (
                  <p className="mt-1.5 flex items-center gap-1.5 font-medium text-warning">
                    <TriangleAlert className="h-3.5 w-3.5" />
                    Signed as “{VERDICT[report.signed.verdict_at_signing ?? '']?.label
                      ?? report.signed.verdict_at_signing}”, but the reconciliation now
                    reads “{verdict.label}”. Something has changed since it was signed.
                  </p>
                )}
              </div>
            ) : report.may_sign ? (
              <div>
                <label htmlFor="recon-note" className="mb-1 block text-xs font-medium text-muted-foreground">
                  What did you check? *
                </label>
                <textarea
                  id="recon-note"
                  rows={2}
                  value={note}
                  {...guard.mark('note')}
                  onChange={(e) => setNote(e.target.value)}
                  placeholder="e.g. Row counts match the D365 export; the 3 refused deals have no customer in the StaffMind and are out of scope."
                  className={cn(
                    'w-full resize-none rounded-md border border-border bg-background p-2 text-xs outline-none focus:border-primary',
                    guard.bad('note'),
                  )}
                />
                <FieldError guard={guard} field="note" />
                <button
                  onClick={() => void sign()}
                  disabled={busy}
                  data-testid="reconciliation-sign"
                  className="mt-2 inline-flex items-center gap-1.5 rounded-md bg-primary px-3 py-1.5 text-xs font-medium text-primary-foreground hover:bg-primary/90 disabled:opacity-50"
                >
                  <CheckCircle2 className="h-3.5 w-3.5" /> Sign off this reconciliation
                </button>
                <p className="mt-1.5 text-[11px] text-muted-foreground">
                  Recorded in the audit trail with the counts as signed, so a later
                  change is visible as drift rather than replacing what you signed.
                </p>
              </div>
            ) : (
              /* Blocked, and the reason NAMES the verdict — "discrepancy" and
                 "in progress" need completely different actions, and "not
                 ready" would leave the reader unable to tell which. */
              <p className="flex items-start gap-1.5 text-xs text-muted-foreground">
                <TriangleAlert className="mt-0.5 h-3.5 w-3.5 shrink-0 text-warning" />
                <span>{report.blocked_because}</span>
              </p>
            )}
          </div>
        </>
      )}
    </div>
  );
};
