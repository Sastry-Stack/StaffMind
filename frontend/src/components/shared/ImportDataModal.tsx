/**
 * ImportDataModal — the ONE import flow: file -> source -> mapping -> preview -> confirm.
 *
 * Reusable by design, and since 2026-08-21 actually reused: Accounts, Contacts,
 * Leads and Opportunities all mount THIS component. Everything entity-specific
 * arrives from the server's `analyze` response — the field catalogue, the
 * suggestions, the required fields, what is not importable. Nothing in this
 * file branches on the entity except the Source picker, which is lead-only
 * because `source_channel` is a lead column and no other entity has one.
 * Adding an entity means filling in its server-side catalogue, not writing a
 * second modal (CLAUDE.md rule 12).
 *
 * WHY A MODAL ON THE RECORD PAGE, not the Settings screen: importing leads is
 * daily selling work, and rule 10 keeps admin/catalog screens out of the daily
 * flow. The existing Settings → Bulk Import page still works and is unchanged;
 * this is a second ENTRY POINT to the same governed backend, not a second
 * implementation.
 *
 * Honest-affordance rules this follows:
 *   * Nothing is created until the user presses the final confirm. Upload only
 *     stages rows; the server materialises them on commit.
 *   * A fuzzy suggestion is shown as unconfirmed and never silently applied.
 *   * Columns that will be IGNORED are named, so dropping data is a choice.
 *   * Duplicates are NOT auto-accepted. The user is sent to review, because
 *     "we found 12 possible duplicates" is not something to decide for them.
 */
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

/** Sentinel for the free-text branch of the Source picker. */
const OTHER = '__other__';

/**
 * How each proposed mapping was reached, in the user's words.
 *
 * The org asked for a confidence indicator (High / Medium / Low / Unmapped).
 * These are the honest equivalent, and deliberately NOT called AI confidence:
 * the matcher is a deterministic table of names and aliases plus a string
 * similarity score — no model is involved (CLAUDE.md rule 3), and the platform
 * does not display uncalibrated confidence anywhere (F-15 / H-3).
 *
 * The distinction matters to the person reading the screen: "we know this
 * name" is a fact they can skim past, while "this looks similar" is a guess
 * they need to check. A single blended percentage would hide exactly that.
 */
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

/**
 * `review` exists only for the entities the SERVER holds back.
 *
 * Leads auto-commit inside the upload (`AUTO_COMMIT_ENTITIES`), so their job
 * arrives already decided and the step is skipped entirely. Accounts, contacts
 * and opportunities land `ready_for_review` — and until 2026-11-17 the only
 * place to finish them was Settings → Bulk Import, which made the page-level
 * Import button a half-journey: it staged rows and created nothing.
 *
 * Whether the step appears is decided by the JOB, never by a list of entity
 * names kept in this file. If the server's auto-commit set ever changes, this
 * modal follows it without an edit.
 */
type Step = 'file' | 'mapping' | 'preview' | 'review' | 'done';

type Props = {
  open: boolean;
  onClose: () => void;
  /** Which entity is being imported. All four have a server catalogue. */
  entityType: ImportEntityType;
  /** Human label for copy ("15 leads"). */
  entityLabel: string;
  /** Called after a successful commit so the caller can refresh its list. */
  onImported?: (committed: number) => void;
};

export const ImportDataModal = ({
  open, onClose, entityType, entityLabel, onImported,
}: Props) => {
  const [step, setStep] = useState<Step>('file');
  const [file, setFile] = useState<File | null>(null);
  const [busy, setBusy] = useState(false);
  const [analysis, setAnalysis] = useState<ImportAnalysis | null>(null);
  /** header -> field. Seeded from the server's suggestions, then the user's. */
  const [mapping, setMapping] = useState<Record<string, string>>({});
  const [sourceCode, setSourceCode] = useState('');
  const [sourceOther, setSourceOther] = useState('');
  const [sources, setSources] = useState<{ code: string; label: string }[]>([]);
  const [result, setResult] = useState<{ committed: number; failed: number } | null>(null);
  const [jobCounts, setJobCounts] = useState<{ id: string; pending: number; duplicate: number; rejected: number } | null>(null);
  /** The rows the import held back or refused, shown on the final step so
   *  the uploader can deal with them here instead of being sent to
   *  Settings -> Bulk Import (org decision 2026-08-20). */
  const [heldRows, setHeldRows] = useState<BulkImportRow[] | null>(null);
  const [downloading, setDownloading] = useState(false);
  /** The staged job awaiting review, for the entities the server holds back.
   *  Null on the lead path, which never reaches the review step. */
  const [reviewJobId, setReviewJobId] = useState<string | null>(null);
  const [reviewRows, setReviewRows] = useState<BulkImportRow[]>([]);
  /** Which row is mid-submit, so ImportRowReview can disable just that one. */
  const [busyRowId, setBusyRowId] = useState<string | null>(null);
  /** Rows committed so far. A chunked commit on a 3,000-row file runs for the
   *  better part of a minute; a bare spinner for that long reads as a hang. */
  const [commitProgress, setCommitProgress] = useState<number | null>(null);
  const guard = useFieldGuard<'file' | 'source' | 'mapping'>();
  const navigate = useNavigate();
  const fileInput = useRef<HTMLInputElement>(null);

  const reset = useCallback(() => {
    setStep('file'); setFile(null); setAnalysis(null); setMapping({});
    setSourceCode(''); setSourceOther(''); setResult(null); setJobCounts(null);
    // Held rows belong to ONE job. Without this, reopening the modal showed the
    // previous import's skipped rows against the new one's counts.
    setHeldRows(null);
    // Same reasoning for the review state — a stale job id here would point the
    // commit button at the PREVIOUS upload.
    setReviewJobId(null); setReviewRows([]); setBusyRowId(null);
    setCommitProgress(null);
    setBusy(false); guard.clear();
  }, [guard]);

  useEffect(() => { if (open) reset(); /* eslint-disable-next-line */ }, [open]);

  // The Source list is the org's own catalogue — the dropdown must never be a
  // hardcoded list that drifts from Settings → Lead Sources.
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
      .catch(() => { /* a failed catalogue read still leaves the Other branch */ });
    return () => { cancelled = true; };
  }, [open, entityType]);

  /** Hand the unresolved rows back as a file. Server-rendered and audited —
   *  see `BulkImport.failedRowsCsv`. */
  /** The blank template for THIS entity. One button on the one shared modal,
   *  so contacts / leads / opportunities / accounts each get it on their own
   *  page without four copies of it (rule 12). */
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
  // Where this FILE came from (0072). Not a column: a source system is a
  // property of the file, and requiring one per row meant hand-pasting
  // "dynamics" into 1,019 cells — whose only outcomes are "skipped it" (silent
  // duplicates on the next run) and "typo'd one row" (that row outside the
  // unique index). Applies to all four entities, unlike the lead-only source
  // channel above it.
  const [sourceSystem, setSourceSystem] = useState('');
  // OFF by default, and deliberately not remembered between imports: this is a
  // statement about ONE file's deals, not a preference.
  const [promiseOpenDeals, setPromiseOpenDeals] = useState(false);
  const trimmedSystem = sourceSystem.trim();

  /** Required fields, named by the SERVER's catalogue. This copy used to read
   *  "Only Subject is required", which is true of leads and of nothing else —
   *  an account import told the user to map a field it does not have. */
  const requiredLabels = useMemo(
    () => (analysis?.fields ?? []).filter((f) => f.required).map((f) => f.label),
    [analysis],
  );

  const fieldsByName = useMemo(
    () => new Map((analysis?.fields ?? []).map((f) => [f.field, f])),
    [analysis],
  );

  /** Required fields the CURRENT mapping still fails to cover. Recomputed from
   *  the user's edits rather than trusting the server's first pass. */
  const missingRequired = useMemo(() => {
    const mapped = new Set(Object.values(mapping).filter(Boolean));
    return (analysis?.fields ?? [])
      .filter((f) => f.required && !mapped.has(f.field))
      .map((f) => f.label);
  }, [analysis, mapping]);

  /** Columns the user could map but has not. App-owned columns are excluded:
   *  listing "Status, MQL Status, Created" as data being dropped reads as a
   *  warning when it is simply how the importer works. */
  const ignoredColumns = useMemo(() => {
    const reasons = new Map(
      (analysis?.suggestions ?? []).map((s) => [s.header, s.not_importable ?? null]),
    );
    return (analysis?.headers ?? []).filter((h) => !mapping[h] && !reasons.get(h));
  }, [analysis, mapping]);

  /** A field already claimed by another column — offering it twice would let the
   *  second silently overwrite the first at commit. */
  const claimedBy = useMemo(() => {
    const m = new Map<string, string>();
    Object.entries(mapping).forEach(([h, f]) => { if (f) m.set(f, h); });
    return m;
  }, [mapping]);

  // Does the FILE carry its own Source column? That changes what the picker
  // below IS: a per-file value, or a fallback for the rows that leave it
  // blank. The server implements the second reading — the row wins and this
  // fills the gaps — so the screen has to stop claiming the first.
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
    // NOT required at all since 0073. `leads.source_channel` is nullable, so
    // a lead with no Source is a legal record — the D365 export's column is
    // mostly empty, and blocking the import would refuse a file the database
    // would happily accept. Leads with no source anywhere import with the
    // field empty, which the copy below states.
    if (missingRequired.length > 0) {
      return guard.block('mapping', `Still unmapped: ${missingRequired.join(', ')}.`);
    }
    guard.clear();
    // Re-count against the mapping the user actually confirmed. Showing the
    // first pass's numbers after they edited the mapping would report an import
    // nobody is about to run.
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
      // The SERVER commits the rows now (BulkImportService.AUTO_COMMIT_ENTITIES,
      // org decision 2026-08-20: "this approval is not required"). This client
      // used to accept the rows and then call commit itself, which meant the
      // API's own contract was "uploaded, nothing created" for every other
      // caller. Nothing to orchestrate here any more — just report what
      // happened.
      //
      // `rows_pending_review` counts the duplicates: `_recount_job` folds
      // pending + duplicate into it, and after an auto-commit there are no
      // pending rows left, so what remains is what dedup held back.
      // The rows are needed either way — to decide whether a review is owed,
      // and to show what was held back when it is not — so they are fetched
      // once here rather than by each branch.
      let rows: BulkImportRow[] = [];
      if (job.total_rows > job.rows_committed) {
        try {
          rows = await BulkImportApi.listRows(job.id);
        } catch {
          // A failed row-load must not swallow a successful import — the
          // counts still tell the truth, and the page link remains.
          rows = [];
        }
      }

      // WHO DECIDES THERE IS A REVIEW STEP: the rows, not a list of entity
      // names kept in this file. `canAcceptRow` is the exported rule, so this
      // asks the same question the buttons do. A lead's duplicates can never
      // be accepted, so the lead path never qualifies and is unchanged.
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
      // Anything not imported is worth SHOWING, not summarising: a count sends
      // the user hunting, and the hunt used to end on an admin-only page.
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

  /** Row number -> the refusal the import would give it. The preview table is
   *  1-indexed over DATA rows, which is the same numbering the Bulk Import
   *  review page uses, so the two screens agree on "row 3". */
  const errorByRow = useMemo(() => {
    const m = new Map<number, { field: string; message: string }>();
    // Duplicates first: a row that is BOTH already on file and unreadable is
    // reported once, and "we already have this" is the more useful sentence.
    for (const d of analysis?.duplicate_rows ?? []) {
      m.set(d.row, { field: 'subject', message: d.reason });
    }
    for (const e of analysis?.row_errors ?? []) {
      if (!m.has(e.row)) m.set(e.row, { field: e.field, message: e.message });
    }
    return m;
  }, [analysis]);

  /** Open the uploader's own import review. Closes the modal first so the
   *  navigation is not happening underneath an overlay. */
  const goToReview = () => { onClose(); navigate('/settings/bulk-import'); };

  // ── The review step's three actions ────────────────────────────────────
  // All three go through the SAME endpoints Settings → Bulk Import uses, so
  // the two surfaces cannot drift on what "accepted" or "committed" means.

  const reloadReviewRows = async (jobId: string) => {
    try {
      setReviewRows(await BulkImportApi.listRows(jobId));
    } catch (e) {
      // The decision landed server-side; only the refresh failed. Saying so is
      // better than leaving a stale table that looks like the click did nothing.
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

  /** Accept every row still waiting. `acceptDuplicates` is a SEPARATE answer
   *  because they are separate questions: "import the rows nobody has looked
   *  at" and "import rows that match something we already hold" are not the
   *  same decision, and the server takes them as two flags for that reason. */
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
      // Chunked, for the same reason Settings → Bulk Import chunks: a commit
      // costs ~12-18 ms a row, so a 3,000-row file runs well past any single
      // request's timeout. One request there reported failure while every row
      // had actually landed — the worst outcome, because the obvious next move
      // is to import the file again.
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

  /** What the commit button would actually create. Counted from the rows
   *  rather than the job, so it answers after a per-row accept without a
   *  round-trip — and so a button reading "Import 0" can never be live. */
  const acceptedCount = reviewRows.filter((r) => r.status === 'accepted').length;
  const pendingCount = reviewRows.filter((r) => r.status === 'pending_review').length;
  const duplicateCount = reviewRows.filter((r) => r.status === 'duplicate').length;

  // The rail only shows Review once the upload has proved one is owed, so a
  // lead import never advertises a step it will skip — and an account import
  // does not hide the step the user is about to land on.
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

        {/* Step rail — the user should always know how much is left. */}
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
          {/* ── 1. FILE + SOURCE ─────────────────────────────────────────── */}
          {step === 'file' && (
            <div className="space-y-4">
              {/* HOW THIS WORKS, before a file is chosen.
                  Every question below was one an operator actually has to ask
                  before uploading a real export, and previously had to answer
                  by trying it: does it read my headers or must I rename them,
                  will it overwrite what I have, what happens to a column it
                  cannot use, and can I run it twice. Answering them here is
                  cheaper than answering them with 1,019 rows of consequences. */}
              <div className="rounded-lg border border-border bg-muted/30 p-3 text-xs">
                <p className="mb-1.5 font-semibold text-foreground">
                  How importing works
                </p>
                <ul className="space-y-1.5 text-muted-foreground">
                  <li>
                    <span className="font-medium text-foreground">
                      Keep your own column names.
                    </span>{' '}
                    Export straight out of your StaffMind — the next step proposes a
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
                {/* ABOVE the drop zone: somebody with no file is about to be
                    stopped by it, and an answer offered after the obstacle is
                    an answer they have already gone looking elsewhere for.
                    Not disabled while a file is being read — it touches no
                    file of yours. */}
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

          {/* ── 2. MAPPING (+ source, which belongs with the decisions) ──── */}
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
                  {/* Two different jobs, so two different sentences. Saying
                      "applied to every row" while the server lets the row win
                      would be describing the opposite of what happens. */}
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

              {/* Where this FILE came from. Shown only when the file actually
                  carries a source id, because without one there is nothing to
                  make re-runnable and the field would be a question with no
                  consequence. `_stamp_source` writes both columns or neither,
                  so a system with no id is not a half-measure — it is nothing. */}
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
                  {/* States the CONSEQUENCE either way. "Optional" alone would
                      leave the operator guessing what they lose by skipping
                      it, and what they lose is the ability to run the file
                      twice safely — which they will do. */}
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
                    // Named separately, because they need different actions: a
                    // guess wants a glance, an unmatched column wants a
                    // decision, and an app-owned one wants neither.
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
                          {/* HOW the mapping was reached, in its own column so
                              a row can be skimmed. Not labelled AI and carrying
                              no percentage: it is a name table plus string
                              similarity (rule 3), and an uncalibrated number
                              would read as a measurement (F-15 / H-3). */}
                          <td className="px-2.5 py-1.5">
                            {sugg?.not_importable ? (
                              <span className="rounded bg-muted px-1.5 py-0.5 text-muted-foreground">
                                App-owned
                              </span>
                            ) : (() => {
                              const m = MATCH_STRENGTH[
                                chosen && chosen !== sugg?.field ? 'exact' : (sugg?.basis ?? 'none')
                              ] ?? MATCH_STRENGTH.none;
                              // A field the USER picked is their decision, not
                              // a guess — never leave "best guess" on a column
                              // someone has already corrected.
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
                              /* Recognised but app-owned. Showing a dropdown here
                                 would invite the user to map something we will
                                 refuse, so state the reason instead. */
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

          {/* ── 3. PREVIEW — the mapped result, not the raw file ─────────── */}
          {step === 'preview' && analysis && (
            <div className="space-y-3">
              <div className="rounded-lg border border-border bg-card p-3">
                <div className="flex flex-wrap items-baseline gap-x-4 gap-y-1">
                  <p className="text-sm">
                    <span className="text-lg font-bold text-success">{analysis.importable_rows}</span>{' '}
                    <span className="font-medium">of {analysis.total_rows}</span> {entityLabel} ready
                    to import
                  </p>
                  {/* Says what will actually happen, rather than hiding when
                      the file has its own column — the preview's job is to
                      leave nothing to be discovered afterwards. */}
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
              {/* ACCOUNT INTELLIGENCE. The mapping step used to state "Must
                  already exist in the StaffMind" while the import quietly created the
                  missing ones — the screen described a rule the product no
                  longer follows. Rather than soften the wording, answer the
                  question a name actually raises: does this land on the account
                  I mean, or make a new one? Names are listed, not just counted,
                  because "1 new account" is only reassuring once you can see
                  WHICH one — a typo is exactly what this catches. */}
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
                  {/* Three outcomes, because the three entities really do
                      differ — and the modal has to say WHICH, since "not
                      found" alone leaves the operator unable to tell whether
                      the rows arrive or not. */}
                  <p className="text-xs text-muted-foreground">
                    {analysis.account_plan.unmatched_effect === 'created'
                      ? 'A name we already hold is matched to that account; anything else is created as a new account (region US) and the lead is attached to it. Check the spelling of a new one — a typo makes a second account, not a match.'
                      : analysis.account_plan.unmatched_effect === 'imported_unlinked'
                        ? 'These people still import — with no company attached, which is normal here. No account is created from a contacts file: one typo would spawn a second company and quietly reparent half the file to it. Check the spelling above if you expected a match, and note an unlinked contact is not visible to region-scoped users.'
                        : 'Rows naming an account we don’t hold will be refused — a deal has to have a customer. Import those accounts first.'}
                  </p>
                </div>
              )}

              {/* REGION, stated before the import rather than discovered in a
                  group-by afterwards. The fallback is legitimate — refusing a
                  whole file for a column Dynamics does not have would be
                  worse — but region decides who can ever SEE these records, so
                  the operator gets the count and the destination up front. */}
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

              {/* THE FORECAST DECISION, and it is a decision — not a default.
                  `has_promise` is the rep's own forecast commitment (RD §G),
                  so the importer never sets it: the org imported 486 deals and
                  the Forecast page read "in pipeline 0" while Opportunities
                  showed all of them. That is correct and useless for somebody
                  migrating a live book they already forecast on.
                  So: a box, off by default, with the consequence beside it —
                  and ticking it is recorded on every deal it touches. */}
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
                      // `sample` is the first N data rows in file order, so its
                      // index is the row number the server refused by.
                      const bad = errorByRow.get(i + 1);
                      return (
                        // Fragment carries the key: it is the element in the
                        // mapped array, so keying the inner <tr> instead leaves
                        // React without one for the list.
                        <Fragment key={i}>
                          <tr className={cn('border-t border-border', bad && 'bg-destructive/5')}>
                            {Object.entries(mapping).filter(([, f]) => f).map(([h, f]) => (
                              <td
                                key={f}
                                className={cn(
                                  'max-w-[10rem] truncate px-2.5 py-1.5',
                                  // Mark the CELL, not just the row: "row 3 is
                                  // wrong" still leaves six columns to search.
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
              {/* WHAT WON'T ARRIVE, before you press Import — the org's call:
                  after the fact there is nothing useful left to do about it, and
                  a duplicate is fixed in the SHEET.

                  Two reasons, kept apart because the fix differs: a duplicate is
                  already on file (change the subject, or leave it out), while a
                  refused row has a value we cannot read (correct it). Neither
                  needs a button — importing simply leaves them out, which is
                  what "reject" would have meant anyway. */}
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
              {/* Where the entity's REAL dedup test is wider than the exact one
                  the preview can promise (accounts also match on similar
                  names). Server-supplied, so this stays entity-generic — and
                  shown even when the exact test found nothing, because that is
                  precisely the case where the count above can still fall. */}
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

          {/* ── 4. REVIEW (only when the server held rows back) ──────────── */}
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

              {/* Two buttons, because they are two questions. "Accept the rows
                  nobody has looked at" is routine; "accept rows that match
                  something we already hold" is a judgement, and merging them
                  into one Accept-all is how silent duplicates get created. */}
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

          {/* ── 5. DONE ──────────────────────────────────────────────────── */}
          {step === 'done' && (
            <div className="space-y-3 py-2">
              {/* Created, skipped and refused are three different outcomes and
                  each gets its own line. The old single block said "nothing has
                  been created yet" whenever ANY row was imperfect, which was
                  true then and would be a lie now. */}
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
              {/* THE ROWS THEMSELVES, here. Previously this said "N rows were
                  skipped — open Settings -> Bulk Import", which was a count, a
                  hunt, and (for the rep who uploaded the file) a page that
                  bounced them. */}
              {/* READ-ONLY here. The preview already showed these rows and their
                  reasons, and once the import has run there is nothing useful to
                  decide about them — the org's point exactly. It stays as a
                  record of what happened, not a queue. */}
              {heldRows && heldRows.length > 0 && (
                <div className="space-y-2 rounded-lg border border-border bg-card p-3">
                  <p className="text-sm font-medium">
                    {heldRows.length} row(s) weren&apos;t imported
                  </p>
                  <div className="max-h-56 overflow-y-auto rounded-lg border border-border">
                    <ImportRowReview rows={heldRows} entityType={entityType} dense />
                  </div>
                  <div className="flex flex-wrap items-center gap-3">
                    {/* The rows BACK, as a file. Reading reasons off a screen
                        and hand-editing the original is where people stop
                        importing — so fix this file and upload it again. The
                        CSV is built and AUDITED server-side; the browser never
                        assembles a file (rule 12 / R-12). */}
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
              {/* Only when the rows could NOT be loaded — otherwise the table
                  above already carries every reason, on its row. */}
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

        {/* Footer — one primary action per step. */}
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
            {/* Review gets Close, not Back. The rows are already staged on the
                server, so there is nothing to go back TO — and a Back that
                returned to Preview would invite a second upload of the same
                file. Closing leaves the job intact and finishable from
                Settings → Bulk Import. */}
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
            /* Nothing to import is not a ready action. When every row is
               already on file or refused, a live "Import 0 accounts" button
               invites a click that creates nothing and explains nothing —
               reported 2026-08-21 after a re-uploaded file previewed as
               "1019 of 1019 ready". */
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
            /* Same honesty rule the Preview button follows: with nothing
               accepted, this would create nothing and explain nothing, so it
               says what is missing instead of inviting the click. */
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
