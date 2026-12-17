import { Fragment, useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  AlertTriangle, ArrowLeft, ArrowRight, Building2, CheckCircle2, FileSpreadsheet,
  Download, Loader2, Sparkles, Upload, X,
} from 'lucide-react';
import { useNavigate } from 'react-router-dom';
import { toast } from 'sonner';

import {
  BulkImport as BulkImportApi,
  LeadSources as LeadSourcesApi,
  type BulkImportRow,
  type ImportAnalysis,
  type ImportEntityType,
} from '@/lib/api/endpoints';
import { formatApiError } from '@/lib/api/formatError';
import { saveBlobResponse } from '@/lib/api/download';
import { ImportRowReview, canAcceptRow } from '@/components/shared/ImportRowReview';
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from '@/components/ui/dialog';
import { FieldError } from '@/components/shared/FieldError';
import { useFieldGuard } from '@/lib/forms/useFieldGuard';
import { cn } from '@/lib/utils';

const OTHER = '__other__';

const MATCH_STRENGTH: Record<string, { label: string; hint: string; tone: string }> = {
  exact:  { label: 'Exact',      tone: 'bg-success/10 text-success',
            hint: 'Your column name is this field’s name.' },
  alias:  { label: 'Known name', tone: 'bg-success/10 text-success',
            hint: 'A spelling this product already recognises for the field.' },
  fuzzy:  { label: 'Best guess', tone: 'bg-warning/10 text-warning',
            hint: 'Similar, not recognised — check this one before importing.' },
  none:   { label: 'Unmatched',  tone: 'bg-muted text-muted-foreground',
            hint: 'No field proposed. Choose one, or leave the column out.' },
};

type Step = 'file' | 'mapping' | 'preview' | 'review' | 'done';

type Props = {
  open: boolean;
  onClose: () => void;
  entityType: ImportEntityType;
  entityLabel: string;
  onImported?: (committed: number) => void;
};

export const ImportDataModal = ({
  open, onClose, entityType, entityLabel, onImported,
}: Props) => {
  const [step, setStep] = useState<Step>('file');
  const [file, setFile] = useState<File | null>(null);
  const [busy, setBusy] = useState(false);
  const [analysis, setAnalysis] = useState<ImportAnalysis | null>(null);
  const [mapping, setMapping] = useState<Record<string, string>>({});
  const [sourceCode, setSourceCode] = useState('');
  const [sourceOther, setSourceOther] = useState('');
  const [sources, setSources] = useState<{ code: string; label: string }[]>([]);
  const [result, setResult] = useState<{ committed: number; failed: number } | null>(null);
  const [jobCounts, setJobCounts] = useState<{ id: string; pending: number; duplicate: number; rejected: number } | null>(null);
  const [heldRows, setHeldRows] = useState<BulkImportRow[] | null>(null);
  const [downloading, setDownloading] = useState(false);
  const [reviewJobId, setReviewJobId] = useState<string | null>(null);
  const [reviewRows, setReviewRows] = useState<BulkImportRow[]>([]);
  const [busyRowId, setBusyRowId] = useState<string | null>(null);
  const [commitProgress, setCommitProgress] = useState<number | null>(null);
  const guard = useFieldGuard<'file' | 'source' | 'mapping'>();
  const navigate = useNavigate();
  const fileInput = useRef<HTMLInputElement>(null);

  const reset = useCallback(() => {
    setStep('file'); setFile(null); setAnalysis(null); setMapping({});
    setSourceCode(''); setSourceOther(''); setResult(null); setJobCounts(null);
    setHeldRows(null);
    setReviewJobId(null); setReviewRows([]); setBusyRowId(null);
    setCommitProgress(null);
    setBusy(false); guard.clear();
  }, [guard]);

  useEffect(() => { if (open) reset(); /* eslint-disable-next-line */ }, [open]);

  useEffect(() => {
    if (!open || entityType !== 'lead') return;
    let cancelled = false;
    LeadSourcesApi.list()
      .then((rows) => {
        if (cancelled) return;
        setSources(
          (rows as { code: string; label: string; is_active?: boolean }[])
            .filter((r) => r.is_active !== false)
            .map((r) => ({ code: r.code, label: r.label })),
        );
      })
      .catch(() => { });
    return () => { cancelled = true; };
  }, [open, entityType]);

  const [templating, setTemplating] = useState(false);
  const downloadTemplate = useCallback(async () => {
    setTemplating(true);
    try {
      const resp = await BulkImportApi.templateXlsx(entityType);
      saveBlobResponse(resp, `${entityType}-import-template.xlsx`);
    } catch (err) {
      toast.error(formatApiError(err, 'Could not download the template.'));
    } finally {
      setTemplating(false);
    }
  }, [entityType]);

  const downloadUnresolved = useCallback(async () => {
    const jobId = jobCounts?.id;
    if (!jobId) return;
    setDownloading(true);
    try {
      const resp = await BulkImportApi.failedRowsCsv(jobId);
      saveBlobResponse(resp, `${entityType}-import-unresolved.csv`);
    } catch (err) {
      toast.error(formatApiError(err));
    } finally {
      setDownloading(false);
    }
  }, [jobCounts, entityType]);

  const resolvedSource = sourceCode === OTHER ? sourceOther.trim() : sourceCode;
  const [sourceSystem, setSourceSystem] = useState('');
  const [promiseOpenDeals, setPromiseOpenDeals] = useState(false);
  const trimmedSystem = sourceSystem.trim();

  const requiredLabels = useMemo(
    () => (analysis?.fields ?? []).filter((f) => f.required).map((f) => f.label),
    [analysis],
  );

  const fieldsByName = useMemo(
    () => new Map((analysis?.fields ?? []).map((f) => [f.field, f])),
    [analysis],
  );

  const missingRequired = useMemo(() => {
    const mapped = new Set(Object.values(mapping).filter(Boolean));
    return (analysis?.fields ?? [])
      .filter((f) => f.required && !mapped.has(f.field))
      .map((f) => f.label);
  }, [analysis, mapping]);

  const ignoredColumns = useMemo(() => {
    const reasons = new Map(
      (analysis?.suggestions ?? []).map((s) => [s.header, s.not_importable ?? null]),
    );
    return (analysis?.headers ?? []).filter((h) => !mapping[h] && !reasons.get(h));
  }, [analysis, mapping]);

  const claimedBy = useMemo(() => {
    const m = new Map<string, string>();
    Object.entries(mapping).forEach(([h, f]) => { if (f) m.set(f, h); });
    return m;
  }, [mapping]);

  const hasSourceColumn = claimedBy.has('source_channel');

  const onPickFile = async (f: File | null) => {
    if (!f) return;
    const ok = /\.(csv|xlsx|xlsm)$/i.test(f.name);
    if (!ok) {
      guard.block('file', 'Choose a .csv or .xlsx file. Older .xls files must be re-saved first.');
      return;
    }
    setFile(f);
    guard.clear();
    setBusy(true);
    try {
      const a = await BulkImportApi.analyze(entityType, f, undefined, trimmedSystem);
      setAnalysis(a);
      setMapping(
        Object.fromEntries(
          a.suggestions.filter((s) => s.field).map((s) => [s.header, s.field as string]),
        ),
      );
      setStep('mapping');
    } catch (e) {
      guard.block('file', formatApiError(e, 'That file could not be read.'));
      setFile(null);
    } finally {
      setBusy(false);
    }
  };

  const goPreview = async () => {
    if (missingRequired.length > 0) {
      return guard.block('mapping', `Still unmapped: ${missingRequired.join(', ')}.`);
    }
    guard.clear();
    if (file) {
      setBusy(true);
      try {
        setAnalysis(
          await BulkImportApi.analyze(
            entityType, file, mapping, trimmedSystem,
            entityType === 'lead' ? resolvedSource : undefined,
          ),
        );
      } catch (e) {
        toast.error(formatApiError(e, 'Could not re-check the file.'));
        setBusy(false);
        return;
      }
      setBusy(false);
    }
    setStep('preview');
  };

  const doImport = async () => {
    if (!file || !analysis) return;
    setBusy(true);
    try {
      const job = await BulkImportApi.upload(entityType, file, {
        columnMapping: mapping,
        sourceChannel: entityType === 'lead' ? resolvedSource : undefined,
        sourceSystem: trimmedSystem || undefined,
        promiseOpenDeals: entityType === 'opportunity' && promiseOpenDeals,
      });
      let rows: BulkImportRow[] = [];
      if (job.total_rows > job.rows_committed) {
        try {
          rows = await BulkImportApi.listRows(job.id);
        } catch {
          rows = [];
        }
      }

      if (rows.some((r) => canAcceptRow(r, entityType))) {
        setReviewJobId(job.id);
        setReviewRows(rows);
        setStep('review');
        return;
      }

      setJobCounts({
        id: job.id,
        pending: 0,
        duplicate: job.rows_pending_review,
        rejected: job.rows_rejected + job.rows_failed,
      });
      setResult({ committed: job.rows_committed, failed: job.rows_failed });
      setHeldRows(rows.length ? rows.filter((r) => r.status !== 'committed') : null);
      setStep('done');
      onImported?.(job.rows_committed);
      if (job.rows_committed > 0) {
        toast.success(`Imported ${job.rows_committed} ${entityLabel}.`);
      }
    } catch (e) {
      toast.error(formatApiError(e, 'Import failed.'));
    } finally {
      setBusy(false);
    }
  };

  const errorByRow = useMemo(() => {
    const m = new Map<number, { field: string; message: string }>();
    for (const d of analysis?.duplicate_rows ?? []) {
      m.set(d.row, { field: 'subject', message: d.reason });
    }
    for (const e of analysis?.row_errors ?? []) {
      if (!m.has(e.row)) m.set(e.row, { field: e.field, message: e.message });
    }
    return m;
  }, [analysis]);

  const goToReview = () => { onClose(); navigate('/settings/bulk-import'); };


  const reloadReviewRows = async (jobId: string) => {
    try {
      setReviewRows(await BulkImportApi.listRows(jobId));
    } catch (e) {
      toast.error(formatApiError(e, 'Could not refresh the rows.'));
    }
  };

  const handleReviewRow = async (rowId: string, accept: boolean) => {
    if (!reviewJobId) return;
    setBusyRowId(rowId);
    try {
      await BulkImportApi.reviewRow(rowId, accept);
      await reloadReviewRows(reviewJobId);
    } catch (e) {
      toast.error(formatApiError(e, 'Review failed.'));
    } finally {
      setBusyRowId(null);
    }
  };

  const handleAcceptAll = async (acceptDuplicates: boolean) => {
    if (!reviewJobId) return;
    setBusy(true);
    try {
      const { accepted } = await BulkImportApi.bulkReview(reviewJobId, {
        accept_all_pending: true,
        accept_duplicates: acceptDuplicates,
      });
      toast.success(`${accepted} row${accepted === 1 ? '' : 's'} accepted.`);
      await reloadReviewRows(reviewJobId);
    } catch (e) {
      toast.error(formatApiError(e, 'Bulk accept failed.'));
    } finally {
      setBusy(false);
    }
  };

  const doCommit = async () => {
    if (!reviewJobId) return;
    setBusy(true);
    setCommitProgress(0);
    try {
      const r = await BulkImportApi.commitAll(reviewJobId, (done) => setCommitProgress(done));
      const job = await BulkImportApi.getJob(reviewJobId);
      setJobCounts({
        id: job.id,
        pending: 0,
        duplicate: job.rows_pending_review,
        rejected: job.rows_rejected + job.rows_failed,
      });
      setResult({ committed: r.committed, failed: r.failed });
      try {
        const rows = await BulkImportApi.listRows(job.id);
        setHeldRows(rows.filter((row) => row.status !== 'committed'));
      } catch {
        setHeldRows(null);
      }
      setStep('done');
      onImported?.(r.committed);
      if (r.committed > 0) toast.success(`Imported ${r.committed} ${entityLabel}.`);
    } catch (e) {
      toast.error(formatApiError(e, 'Import failed.'));
    } finally {
      setBusy(false);
      setCommitProgress(null);
    }
  };

  const acceptedCount = reviewRows.filter((r) => r.status === 'accepted').length;
  const pendingCount = reviewRows.filter((r) => r.status === 'pending_review').length;
  const duplicateCount = reviewRows.filter((r) => r.status === 'duplicate').length;

  const railLabels = reviewJobId
    ? ['File', 'Mapping', 'Preview', 'Review', 'Done']
    : ['File', 'Mapping', 'Preview', 'Done'];
  const stepIndex = reviewJobId
    ? { file: 0, mapping: 1, preview: 2, review: 3, done: 4 }[step]
    : { file: 0, mapping: 1, preview: 2, review: 3, done: 3 }[step];

  return (
    <Dialog open={open} onOpenChange={(o) => { if (!o && !busy) onClose(); }}>
      <DialogContent className="flex max-h-[90vh] max-w-3xl flex-col gap-3">
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2">
            <Upload className="h-5 w-5 text-primary" /> Import {entityLabel}
          </DialogTitle>
          <DialogDescription>
            Upload a spreadsheet, confirm how its columns map, review the result, then import.
            Nothing is created until you confirm.
          </DialogDescription>
        </DialogHeader>

        <ol className="flex items-center gap-1.5 text-xs">
          {railLabels.map((label, i) => (
            <li key={label} className="flex items-center gap-1.5">
              <span className={cn(
                'flex h-5 w-5 items-center justify-center rounded-full text-xs font-semibold',
                i < stepIndex ? 'bg-success text-white'
                  : i === stepIndex ? 'bg-primary text-primary-foreground'
                  : 'border border-border text-muted-foreground',
              )}>{i < stepIndex ? '✓' : i + 1}</span>
              <span className={i === stepIndex ? 'font-semibold' : 'text-muted-foreground'}>{label}</span>
              {i < railLabels.length - 1 && <span className="mx-1 text-muted-foreground/50">/</span>}
            </li>
          ))}
        </ol>

        <div className="min-h-0 flex-1 overflow-y-auto pr-1">
          {step === 'file' && (
            <div className="space-y-4">
              <div className="rounded-lg border border-border bg-muted/30 p-3 text-xs">
                <p className="mb-1.5 font-semibold text-foreground">
                  How importing works
                </p>
                <ul className="space-y-1.5 text-muted-foreground">
                  <li>
                    <span className="font-medium text-foreground">
                      Keep your own column names.
                    </span>{' '}
                    Export straight out of your CRM — the next step proposes a
                    mapping from your headers to our fields, and you confirm or
                    change every one before anything is read.
                  </li>
                  <li>
                    <span className="font-medium text-foreground">
                      Nothing is created until you confirm.
                    </span>{' '}
                    The Preview step counts exactly what will be imported,
                    what will be skipped as already-held, and what will be
                    refused — with the reason, per row.
                  </li>
                  <li>
                    <span className="font-medium text-foreground">
                      Existing records are never overwritten.
                    </span>{' '}
                    A row we already hold is held back for review, not merged
                    over the top of what is there.
                  </li>
                  <li>
                    <span className="font-medium text-foreground">
                      A column we cannot use is listed, not silently dropped.
                    </span>{' '}
                    Some carry a reason (a status this app owns, a field that
                    does not exist here); the rest are shown as ignored so
                    leaving data behind is your choice, not a surprise.
                  </li>
                  <li>
                    <span className="font-medium text-foreground">
                      Values are read as written.
                    </span>{' '}
                    Amounts lose their currency symbols and separators;
                    empty cells stay empty rather than becoming zeros or
                    defaults. Dates must be YYYY-MM-DD or one consistent
                    day/month order across the whole file.
                  </li>
                  <li>
                    <span className="font-medium text-foreground">
                      1,000 rows per file, or 10,000 for a migration.
                    </span>{' '}
                    The larger limit applies once you name the source system
                    the export came from, on the next step — that makes every
                    row re-runnable, so a big import can be undone and redone
                    without creating duplicates.
                  </li>
                  <li>
                    <span className="font-medium text-foreground">
                      Order matters when files reference each other.
                    </span>{' '}
                    Import accounts before contacts, leads and opportunities:
                    those name their company as text, and a company we do not
                    hold is refused rather than invented.
                  </li>
                </ul>
              </div>

              <div>
                <div className="mb-3 flex flex-wrap items-center justify-center gap-2 text-xs">
                  <span className="text-muted-foreground">
                    Don't have a file yet?
                  </span>
                  <button
                    type="button"
                    onClick={() => void downloadTemplate()}
                    disabled={templating}
                    className="inline-flex items-center gap-1.5 rounded-md border border-border px-2.5 py-1 font-medium text-foreground transition-colors hover:bg-accent disabled:opacity-60"
                  >
                    {templating
                      ? <Loader2 className="h-3.5 w-3.5 animate-spin" />
                      : <Download className="h-3.5 w-3.5" />}
                    Download a blank {entityLabel} template
                  </button>
                  <span className="text-muted-foreground">
                    Column headings only — fill it in and upload it back.
                  </span>
                </div>

                <button
                  type="button"
                  onClick={() => fileInput.current?.click()}
                  disabled={busy}
                  className="flex w-full flex-col items-center gap-2 rounded-xl border-2 border-dashed border-border bg-card/50 px-4 py-8 text-sm transition-colors hover:border-primary/50 hover:bg-accent/40 disabled:opacity-60"
                >
                  {busy
                    ? <Loader2 className="h-6 w-6 animate-spin text-primary" />
                    : <FileSpreadsheet className="h-6 w-6 text-primary" />}
                  <span className="font-semibold">
                    {busy ? 'Reading your file…' : 'Choose a CSV or Excel file'}
                  </span>
                  <span className="text-xs text-muted-foreground">
                    .csv, .xlsx — up to 10 MB, 1,000 rows per file
                  </span>
                </button>
                <input
                  ref={fileInput} type="file" accept=".csv,.xlsx,.xlsm" className="hidden"
                  onChange={(e) => void onPickFile(e.target.files?.[0] ?? null)}
                />

                <FieldError guard={guard} field="file" />
              </div>
            </div>
          )}

          {step === 'mapping' && analysis && (
            <div className="space-y-4">
              {entityType === 'lead' && (
                <div className="rounded-lg border border-border bg-muted/30 p-3">
                  <label className="mb-1 block text-xs font-semibold uppercase tracking-wide text-muted-foreground">
                    Source{' '}
                    <span className="font-normal normal-case tracking-normal">
                      {hasSourceColumn ? '(fallback for blank rows)' : '(optional)'}
                    </span>
                  </label>
                  <div className="flex flex-wrap items-center gap-2">
                    <select
                      value={sourceCode}
                      onChange={(e) => setSourceCode(e.target.value)}
                      {...guard.mark('source')}
                      className="h-9 min-w-[14rem] rounded-lg border border-border bg-background px-3 text-sm outline-none focus:border-primary"
                    >
                      <option value="">Select a source…</option>
                      {sources.map((s) => (
                        <option key={s.code} value={s.code}>{s.label}</option>
                      ))}
                      <option value={OTHER}>Other (type your own)…</option>
                    </select>
                    {sourceCode === OTHER && (
                      <input
                        autoFocus
                        value={sourceOther}
                        onChange={(e) => setSourceOther(e.target.value)}
                        placeholder="e.g. Trade show Dubai 2026"
                        className="h-9 min-w-[16rem] flex-1 rounded-lg border border-border bg-background px-3 text-sm outline-none focus:border-primary"
                      />
                    )}
                  </div>
                  <p className="mt-1.5 text-xs text-muted-foreground">
                    {hasSourceColumn ? (
                      <>
                        Your file has its own{' '}
                        <span className="font-medium text-foreground">
                          {claimedBy.get('source_channel')}
                        </span>{' '}
                        column, and that wins wherever a row fills it in. This is
                        the fallback for the rows that leave it blank — leave it
                        empty and those leads import with no source, which you
                        can set later. A source-less lead does not appear in the
                        source filter or the per-source counts.
                      </>
                    ) : (
                      <>
                        Applied to every row in this file, and optional — leave it
                        and these leads import with no source. A new value is
                        added to your lead sources so you can filter and report
                        on it.
                      </>
                    )}
                  </p>
                  <FieldError guard={guard} field="source" />
                </div>
              )}

              {claimedBy.has('source_record_id') && (
                <div className="rounded-lg border border-border bg-muted/30 p-3">
                  <label
                    htmlFor="import-source-system"
                    className="mb-1 block text-xs font-semibold uppercase tracking-wide text-muted-foreground"
                  >
                    Source system
                    <span className="ml-1 font-normal normal-case tracking-normal">
                      (optional)
                    </span>
                  </label>
                  <input
                    id="import-source-system"
                    list="import-source-system-options"
                    value={sourceSystem}
                    onChange={(e) => setSourceSystem(e.target.value)}
                    placeholder="e.g. dynamics"
                    className="h-9 min-w-[16rem] rounded-lg border border-border bg-background px-3 text-sm outline-none focus:border-primary"
                  />
                  <datalist id="import-source-system-options">
                    <option value="dynamics" />
                    <option value="salesforce" />
                    <option value="hubspot" />
                  </datalist>
                  <p className="mt-1.5 text-xs text-muted-foreground">
                    {trimmedSystem
                      ? `Rows are tagged ${trimmedSystem}. Re-running this file will
                         report every row as already imported instead of creating a
                         second copy.`
                      : `This file has a source id column. Name the system it came
                         from and the import becomes re-runnable; leave it blank and
                         a second upload will create duplicates.`}
                  </p>
                </div>
              )}

              <div className="rounded-lg border border-info/30 bg-info/5 p-3 text-xs">
                <p className="font-semibold text-foreground">What this step does</p>
                <p className="mt-1 text-muted-foreground">
                  Your file&rsquo;s column names are on the left. For each one, choose
                  which StaffMind field it should fill on the right. Anything left as
                  &ldquo;Don&rsquo;t import&rdquo; is simply skipped &mdash; the rest of the
                  row still imports.
                </p>
                <p className="mt-1 text-muted-foreground">
                  {requiredLabels.length > 0 ? (
                    <>
                      Required:{' '}
                      <span className="font-medium text-foreground">
                        {requiredLabels.join(', ')}
                      </span>
                      .{' '}
                    </>
                  ) : null}
                  Some columns cannot be imported at all because the app
                  sets them itself; those say so instead of offering a field.
                </p>
              </div>

              <div className="flex flex-wrap items-center justify-between gap-2">
                <p className="text-sm">
                  <span className="text-base font-bold">{analysis.total_rows}</span>{' '}
                  {entityLabel} found in{' '}
                  <span className="font-medium">{analysis.file_name}</span>
                </p>
                <span className="inline-flex items-center gap-1 text-xs text-muted-foreground">
                  <Sparkles className="h-3 w-3 text-primary" />
                  {analysis.suggestions.filter((s) => s.confident).length} matched
                  automatically
                  {(() => {
                    const guesses = analysis.suggestions.filter(
                      (s) => s.basis === 'fuzzy').length;
                    const unmatched = analysis.suggestions.filter(
                      (s) => !s.field && !s.not_importable).length;
                    const owned = analysis.suggestions.filter(
                      (s) => s.not_importable).length;
                    return [
                      guesses > 0 ? `${guesses} to check` : '',
                      unmatched > 0 ? `${unmatched} unmatched` : '',
                      owned > 0 ? `${owned} the app sets itself` : '',
                    ].filter(Boolean).map((t) => `, ${t}`).join('');
                  })()}
                </span>
              </div>

              {missingRequired.length > 0 && (
                <div className="flex items-start gap-2 rounded-lg border border-warning/40 bg-warning/10 p-2.5 text-xs text-warning">
                  <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
                  <span>Map these before continuing: <strong>{missingRequired.join(', ')}</strong></span>
                </div>
              )}
              <FieldError guard={guard} field="mapping" />

              <div className="overflow-hidden rounded-lg border border-border">
                <table className="w-full text-xs">
                  <thead className="bg-muted/50 text-muted-foreground">
                    <tr>
                      <th className="px-2.5 py-2 text-left font-semibold">Your column</th>
                      <th className="px-2.5 py-2 text-left font-semibold">Match</th>
                      <th className="px-2.5 py-2 text-left font-semibold">Example value</th>
                      <th className="px-2.5 py-2 text-left font-semibold">Imports as</th>
                    </tr>
                  </thead>
                  <tbody>
                    {analysis.headers.map((h) => {
                      const sugg = analysis.suggestions.find((s) => s.header === h);
                      const sample = analysis.sample.find((r) => (r[h] ?? '') !== '')?.[h] ?? '';
                      const chosen = mapping[h] ?? '';
                      return (
                        <tr key={h} className="border-t border-border">
                          <td className="px-2.5 py-1.5">
                            <span className="font-medium">{h}</span>
                          </td>
                          <td className="px-2.5 py-1.5">
                            {sugg?.not_importable ? (
                              <span className="rounded bg-muted px-1.5 py-0.5 text-muted-foreground">
                                App-owned
                              </span>
                            ) : (() => {
                              const m = MATCH_STRENGTH[
                                chosen && chosen !== sugg?.field ? 'exact' : (sugg?.basis ?? 'none')
                              ] ?? MATCH_STRENGTH.none;
                              const label = chosen && chosen !== sugg?.field ? 'You chose' : m.label;
                              return (
                                <span
                                  title={chosen && chosen !== sugg?.field
                                    ? 'You set this mapping.' : m.hint}
                                  className={cn('rounded px-1.5 py-0.5 font-medium', m.tone)}
                                >
                                  {label}
                                </span>
                              );
                            })()}
                          </td>
                          <td className="max-w-[12rem] truncate px-2.5 py-1.5 text-muted-foreground" title={String(sample)}>
                            {String(sample) || <span className="italic">empty</span>}
                          </td>
                          <td className="px-2.5 py-1.5">
                            {sugg?.not_importable && !chosen ? (
                              <div className="rounded border border-dashed border-border bg-muted/30 px-2 py-1.5">
                                <p className="font-medium text-muted-foreground">Not importable</p>
                                <p className="mt-0.5 text-muted-foreground">{sugg.not_importable}</p>
                              </div>
                            ) : (
                            <select
                              value={chosen}
                              onChange={(e) => setMapping((prev) => {
                                const next = { ...prev };
                                const v = e.target.value;
                                if (!v) delete next[h]; else next[h] = v;
                                return next;
                              })}
                              className={cn(
                                'h-8 w-full rounded border bg-background px-2 text-xs outline-none focus:border-primary',
                                chosen ? 'border-border' : 'border-dashed border-border text-muted-foreground',
                              )}
                            >
                              <option value="">Don&rsquo;t import this column</option>
                              {(analysis.fields ?? []).map((f) => {
                                const takenBy = claimedBy.get(f.field);
                                const taken = takenBy !== undefined && takenBy !== h;
                                return (
                                  <option key={f.field} value={f.field} disabled={taken}>
                                    {f.label}{f.required ? ' *' : ''}
                                    {taken ? ` — already used by "${takenBy}"` : ''}
                                  </option>
                                );
                              })}
                            </select>
                            )}
                            {chosen && fieldsByName.get(chosen)?.hint && (
                              <p className="mt-0.5 text-xs text-muted-foreground">
                                {fieldsByName.get(chosen)?.hint}
                              </p>
                            )}
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>

              {ignoredColumns.length > 0 && (
                <p className="text-xs text-muted-foreground">
                  Not importing: <strong>{ignoredColumns.join(', ')}</strong> — set a
                  field above if any of these should come across.
                </p>
              )}
            </div>
          )}

          {step === 'preview' && analysis && (
            <div className="space-y-3">
              <div className="rounded-lg border border-border bg-card p-3">
                <div className="flex flex-wrap items-baseline gap-x-4 gap-y-1">
                  <p className="text-sm">
                    <span className="text-lg font-bold text-success">{analysis.importable_rows}</span>{' '}
                    <span className="font-medium">of {analysis.total_rows}</span> {entityLabel} ready
                    to import
                  </p>
                  {entityType === 'lead' && (resolvedSource || hasSourceColumn) && (
                    <p className="text-xs text-muted-foreground">
                      source:{' '}
                      {hasSourceColumn ? (
                        <>
                          <span className="font-medium text-foreground">
                            from the file
                          </span>
                          {resolvedSource ? (
                            <>
                              , falling back to{' '}
                              <span className="font-medium text-foreground">
                                {resolvedSource}
                              </span>{' '}
                              where a row is blank
                            </>
                          ) : (
                            <> — rows that leave it blank import with no source</>
                          )}
                        </>
                      ) : (
                        <span className="font-medium text-foreground">{resolvedSource}</span>
                      )}
                    </p>
                  )}
                </div>
                {analysis.row_issues.length > 0 && (
                  <ul className="mt-2 space-y-1 border-t border-border/60 pt-2">
                    {analysis.row_issues.map((iss) => (
                      <li key={iss.code} className="flex items-start gap-2 text-xs text-warning">
                        <AlertTriangle className="mt-0.5 h-3 w-3 shrink-0" />
                        <span><strong>{iss.count}</strong> {iss.label} &mdash; skipped</span>
                      </li>
                    ))}
                  </ul>
                )}
              </div>
              {(analysis.account_plan?.matched.length > 0
                || analysis.account_plan?.will_create.length > 0) && (
                <div className="space-y-2 rounded-lg border border-border bg-card p-3">
                  <p className="text-sm font-medium">Accounts in this file</p>
                  {analysis.account_plan.matched.length > 0 && (
                    <div className="flex flex-wrap items-baseline gap-x-2 gap-y-1 text-xs">
                      <span className="inline-flex items-center gap-1 font-medium text-success">
                        <CheckCircle2 className="h-3.5 w-3.5" />
                        {analysis.account_plan.matched.length} matched
                      </span>
                      <span className="text-muted-foreground">
                        {analysis.account_plan.matched.join(' · ')}
                      </span>
                    </div>
                  )}
                  {analysis.account_plan.will_create.length > 0 && (
                    <div className="flex flex-wrap items-baseline gap-x-2 gap-y-1 text-xs">
                      <span className={cn(
                        'inline-flex items-center gap-1 font-medium',
                        analysis.account_plan.unmatched_effect === 'created'
                          ? 'text-primary'
                          : 'text-warning',
                      )}>
                        <Building2 className="h-3.5 w-3.5" />
                        {analysis.account_plan.will_create.length}{' '}
                        {analysis.account_plan.unmatched_effect === 'created'
                          ? 'will be created'
                          : 'not found'}
                      </span>
                      <span className="text-muted-foreground">
                        {analysis.account_plan.will_create.join(' · ')}
                      </span>
                    </div>
                  )}
                  <p className="text-xs text-muted-foreground">
                    {analysis.account_plan.unmatched_effect === 'created'
                      ? 'A name we already hold is matched to that account; anything else is created as a new account (region US) and the lead is attached to it. Check the spelling of a new one — a typo makes a second account, not a match.'
                      : analysis.account_plan.unmatched_effect === 'imported_unlinked'
                        ? 'These people still import — with no company attached, which is normal here. No account is created from a contacts file: one typo would spawn a second company and quietly reparent half the file to it. Check the spelling above if you expected a match, and note an unlinked contact is not visible to region-scoped users.'
                        : 'Rows naming an account we don’t hold will be refused — a deal has to have a customer. Import those accounts first.'}
                  </p>
                </div>
              )}

              {analysis.region_plan && analysis.region_plan.left_blank > 0 && (
                <div className="rounded-lg border border-warning/40 bg-warning/5 p-3">
                  <p className="mb-1 text-xs font-semibold text-warning">
                    {analysis.region_plan.left_blank} row(s) will import with{' '}
                    <span className="font-bold">no region</span>
                  </p>
                  <p className="text-xs text-muted-foreground">
                    Neither a Region column nor a country that matches one of
                    your regions, so the territory is left empty rather than
                    guessed — these used to inherit yours
                    {analysis.region_plan.actor_region
                      ? ` (${analysis.region_plan.actor_region})`
                      : ''}
                    , which put a whole migrated book in one region.
                    {' '}Worth knowing:{' '}
                    <span className="font-medium text-foreground">
                      a record with no region is not visible to region-scoped
                      users
                    </span>{' '}
                    (pre-sales and restricted partners; reps and managers see
                    everything) — and for an account that extends to its
                    contacts. Add a{' '}
                    <span className="font-medium text-foreground">Region</span>{' '}
                    column, or set them afterwards from the grid.
                  </p>
                  {analysis.region_plan.unresolved_values.length > 0 && (
                    <p className="mt-1.5 text-xs text-destructive">
                      Regions in the file we don&apos;t hold (those rows are
                      refused): {analysis.region_plan.unresolved_values.join(' · ')}
                    </p>
                  )}
                </div>
              )}

              {entityType === 'opportunity' && (
                <div className="rounded-lg border border-border bg-muted/30 p-3">
                  <label className="flex cursor-pointer items-start gap-2">
                    <input
                      type="checkbox"
                      checked={promiseOpenDeals}
                      onChange={(e) => setPromiseOpenDeals(e.target.checked)}
                      className="mt-0.5 h-4 w-4 shrink-0 accent-primary"
                      data-testid="import-promise-open-deals"
                    />
                    <span>
                      <span className="block text-xs font-semibold uppercase tracking-wide text-muted-foreground">
                        Add open deals to the forecast
                      </span>
                      <span className="mt-1 block text-xs text-muted-foreground">
                        {promiseOpenDeals
                          ? `Open deals in this file will count in weighted
                             pipeline, gap and coverage — as though their owner
                             had committed to them. Recorded on each deal's
                             audit trail as your decision. Closed deals are
                             never affected.`
                          : `Off: these deals will appear in Opportunities and
                             the pipeline but NOT in the forecast, because a
                             forecast commitment belongs to the deal's owner.
                             Tick this if you already forecast on this book
                             elsewhere and want the numbers to match.`}
                      </span>
                    </span>
                  </label>
                </div>
              )}
              <p className="text-sm">
                The first {Math.min(analysis.sample.length, 5)} rows, as they will import:
              </p>
              <div className="overflow-x-auto rounded-lg border border-border">
                <table className="w-full text-xs">
                  <thead className="bg-muted/50 text-muted-foreground">
                    <tr>
                      {Object.values(mapping).filter(Boolean).map((f) => (
                        <th key={f} className="whitespace-nowrap px-2.5 py-2 text-left font-semibold">
                          {fieldsByName.get(f)?.label ?? f}
                        </th>
                      ))}
                    </tr>
                  </thead>
                  <tbody>
                    {analysis.sample.slice(0, 5).map((row, i) => {
                      const bad = errorByRow.get(i + 1);
                      return (
                        <Fragment key={i}>
                          <tr className={cn('border-t border-border', bad && 'bg-destructive/5')}>
                            {Object.entries(mapping).filter(([, f]) => f).map(([h, f]) => (
                              <td
                                key={f}
                                className={cn(
                                  'max-w-[10rem] truncate px-2.5 py-1.5',
                                  bad?.field === f && 'font-semibold text-destructive',
                                )}
                                title={row[h] ?? ''}
                              >
                                {row[h] || <span className="italic text-muted-foreground">empty</span>}
                              </td>
                            ))}
                          </tr>
                          {bad && (
                            <tr className="bg-destructive/5">
                              <td
                                colSpan={Object.values(mapping).filter(Boolean).length}
                                className="px-2.5 pb-1.5 text-destructive"
                              >
                                <span className="inline-flex items-start gap-1.5">
                                  <AlertTriangle className="mt-0.5 h-3 w-3 shrink-0" />
                                  <span>Row {i + 1} won&apos;t import — {bad.message}</span>
                                </span>
                              </td>
                            </tr>
                          )}
                        </Fragment>
                      );
                    })}
                  </tbody>
                </table>
              </div>
              {(analysis.duplicate_rows.length > 0 || analysis.row_errors.length > 0) && (
                <div className="space-y-2 rounded-lg border border-warning/40 bg-warning/10 p-3">
                  <p className="text-sm font-medium text-warning">
                    {analysis.duplicate_rows.length + analysis.row_errors.length}
                    {analysis.row_errors_truncated ? '+' : ''} of {analysis.total_rows}{' '}
                    row(s) won&apos;t be imported
                  </p>
                  <ul className="space-y-1">
                    {analysis.duplicate_rows.slice(0, 8).map((d) => (
                      <li key={`dup-${d.row}`} className="text-xs text-foreground">
                        <span className="font-semibold">Row {d.row}</span>
                        <span className="text-muted-foreground"> ({d.value}): </span>
                        {d.reason}
                      </li>
                    ))}
                    {analysis.row_errors.slice(0, 8).map((e) => (
                      <li key={`err-${e.row}-${e.field}`} className="text-xs text-foreground">
                        <span className="font-semibold">Row {e.row}</span>
                        <span className="text-muted-foreground">
                          {' '}({fieldsByName.get(e.field)?.label ?? e.field}):{' '}
                        </span>
                        {e.message}
                      </li>
                    ))}
                  </ul>
                  {(analysis.duplicate_rows.length + analysis.row_errors.length) > 16 && (
                    <p className="text-xs text-muted-foreground">
                      &hellip;and more. Every one is listed in the import history
                      afterwards.
                    </p>
                  )}
                  <p className="text-xs text-muted-foreground">
                    Import the rest now &mdash; these rows are left out, never
                    silently changed. Or fix the sheet and upload it again.
                  </p>
                </div>
              )}
              {analysis.duplicate_note && (
                <p className="text-xs text-muted-foreground">
                  {analysis.duplicate_note}
                </p>
              )}
              <p className="text-xs text-muted-foreground">
                Importing creates these records straight away. Rows matching a
                record you already have are skipped rather than duplicated, and
                anything that can&apos;t be imported is listed with its reason in
                Settings &rarr; Bulk Import.
              </p>
            </div>
          )}

          {step === 'review' && (
            <div className="space-y-3 py-1">
              <div
                data-testid="import-review"
                className="flex items-start gap-2 rounded-lg border border-warning/40 bg-warning/10 p-3 text-sm text-warning"
              >
                <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" />
                <span>
                  <strong>Nothing has been created yet.</strong> These rows are
                  staged. Accept the ones you want, then import &mdash;{' '}
                  {entityLabel} are what the rest of your records key to, so a
                  duplicate here is the expensive kind.
                </span>
              </div>

              <p className="text-sm text-muted-foreground">
                {pendingCount > 0 && <><strong className="text-foreground">{pendingCount}</strong> waiting for a decision. </>}
                {duplicateCount > 0 && <><strong className="text-foreground">{duplicateCount}</strong> look like records you already have. </>}
                {acceptedCount > 0 && <><strong className="text-foreground">{acceptedCount}</strong> accepted and ready to import.</>}
              </p>

              <div className="flex flex-wrap gap-2">
                <button
                  onClick={() => void handleAcceptAll(false)}
                  disabled={busy || pendingCount === 0}
                  className="rounded-lg border border-border px-3 py-1.5 text-sm hover:bg-accent disabled:opacity-50"
                >
                  Accept all {pendingCount} waiting
                </button>
                {duplicateCount > 0 && (
                  <button
                    onClick={() => void handleAcceptAll(true)}
                    disabled={busy}
                    title="Imports the possible duplicates too — use when you know they are different records."
                    className="rounded-lg border border-border px-3 py-1.5 text-sm hover:bg-accent disabled:opacity-50"
                  >
                    Accept the {duplicateCount} possible duplicate{duplicateCount === 1 ? '' : 's'} as well
                  </button>
                )}
              </div>

              <div className="rounded-lg border border-border">
                <ImportRowReview
                  rows={reviewRows}
                  entityType={entityType}
                  onReview={(rowId, accept) => void handleReviewRow(rowId, accept)}
                  busyRowId={busyRowId}
                  dense
                />
              </div>
            </div>
          )}

          {step === 'done' && (
            <div className="space-y-3 py-2">
              {(result?.committed ?? 0) > 0 && (
                <div
                  data-testid="import-created"
                  className="flex items-start gap-2 rounded-lg border border-success/40 bg-success/10 p-3 text-sm text-success"
                >
                  <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0" />
                  <span>
                    Created <strong>{result?.committed}</strong> {entityLabel}.
                    {' '}They are in the list now.
                  </span>
                </div>
              )}
              {heldRows && heldRows.length > 0 && (
                <div className="space-y-2 rounded-lg border border-border bg-card p-3">
                  <p className="text-sm font-medium">
                    {heldRows.length} row(s) weren&apos;t imported
                  </p>
                  <div className="max-h-56 overflow-y-auto rounded-lg border border-border">
                    <ImportRowReview rows={heldRows} entityType={entityType} dense />
                  </div>
                  <div className="flex flex-wrap items-center gap-3">
                    <button
                      type="button"
                      onClick={() => void downloadUnresolved()}
                      disabled={downloading || !jobCounts?.id}
                      className="inline-flex items-center gap-1.5 rounded-lg border border-border bg-background px-2.5 py-1.5 text-xs font-semibold hover:bg-accent disabled:opacity-50"
                    >
                      {downloading
                        ? <Loader2 className="h-3.5 w-3.5 animate-spin" />
                        : <Download className="h-3.5 w-3.5" />}
                      Download these rows (CSV)
                    </button>
                    <button
                      type="button"
                      onClick={goToReview}
                      className="inline-flex items-center gap-1 text-xs font-medium text-primary hover:underline"
                    >
                      Open the full import history <ArrowRight className="h-3 w-3" />
                    </button>
                  </div>
                </div>
              )}
              {!heldRows && (jobCounts?.rejected ?? 0) > 0 && (
                <div className="space-y-2 rounded-lg border border-warning/40 bg-warning/10 p-3 text-sm text-warning">
                  <div className="flex items-start gap-2">
                    <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" />
                    <span>
                      <strong>{jobCounts?.rejected}</strong> row(s) couldn&apos;t be
                      imported.
                    </span>
                  </div>
                  <button
                    type="button"
                    onClick={goToReview}
                    className="inline-flex items-center gap-1 text-xs font-medium underline hover:no-underline"
                  >
                    See the reason for each one <ArrowRight className="h-3 w-3" />
                  </button>
                </div>
              )}
              {!result?.committed && !jobCounts?.duplicate && !jobCounts?.rejected && (
                <div className="rounded-lg border border-border bg-muted/40 p-3 text-sm text-muted-foreground">
                  Nothing to import — the file had no data rows.
                </div>
              )}
            </div>
          )}
        </div>

        <div className="flex items-center justify-between gap-2 border-t border-border pt-3">
          <button
            onClick={() => {
              if (step === 'mapping') { setStep('file'); setFile(null); setAnalysis(null); }
              else if (step === 'preview') setStep('mapping');
              else onClose();
            }}
            disabled={busy}
            className="inline-flex items-center gap-1.5 rounded-lg border border-border px-3.5 py-2 text-sm hover:bg-accent disabled:opacity-50"
          >
            {step === 'file' || step === 'done' || step === 'review'
              ? <><X className="h-4 w-4" /> Close</>
              : <><ArrowLeft className="h-4 w-4" /> Back</>}
          </button>

          {step === 'mapping' && (
            <button
              onClick={() => void goPreview()}
              disabled={busy}
              className="inline-flex items-center gap-1.5 rounded-lg gradient-primary px-4 py-2 text-sm font-semibold text-primary-foreground shadow-glow disabled:opacity-50"
            >
              Preview <ArrowRight className="h-4 w-4" />
            </button>
          )}
          {step === 'preview' && (
            <button
              onClick={() => void doImport()}
              disabled={busy || (analysis?.importable_rows ?? 0) === 0}
              title={(analysis?.importable_rows ?? 0) === 0
                ? `Nothing new in this file — every row is already on file or listed above.`
                : undefined}
              className="inline-flex items-center gap-1.5 rounded-lg gradient-primary px-4 py-2 text-sm font-semibold text-primary-foreground shadow-glow disabled:opacity-50"
            >
              {busy ? <Loader2 className="h-4 w-4 animate-spin" /> : <Upload className="h-4 w-4" />}
              {(analysis?.importable_rows ?? 0) === 0
                ? 'Nothing new to import'
                : `Import ${analysis?.importable_rows ?? 0} ${entityLabel}`}
            </button>
          )}
          {step === 'review' && (
            <button
              onClick={() => void doCommit()}
              disabled={busy || acceptedCount === 0}
              title={acceptedCount === 0
                ? 'Accept at least one row first — nothing is imported until you do.'
                : undefined}
              className="inline-flex items-center gap-1.5 rounded-lg gradient-primary px-4 py-2 text-sm font-semibold text-primary-foreground shadow-glow disabled:opacity-50"
            >
              {busy ? <Loader2 className="h-4 w-4 animate-spin" /> : <Upload className="h-4 w-4" />}
              {commitProgress !== null
                ? `Importing… ${commitProgress} of ${acceptedCount}`
                : acceptedCount === 0
                  ? 'Accept rows to import'
                  : `Import ${acceptedCount} accepted ${entityLabel}`}
            </button>
          )}
        </div>
      </DialogContent>
    </Dialog>
  );
};
