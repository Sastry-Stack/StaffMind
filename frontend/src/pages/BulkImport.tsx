
import { useEffect, useMemo, useState } from 'react';
import { toast } from 'sonner';
import { FieldError } from '@/components/shared/FieldError';
import { useFieldGuard } from '@/lib/forms/useFieldGuard';
import { ImportRowReview } from '@/components/shared/ImportRowReview';
import { useAuth } from '@/contexts/AuthContext';
import { cn } from '@/lib/utils';
import { formatDateTime } from '@/lib/format';
import {
  Upload, FileText, CheckCircle2, XCircle, AlertTriangle,
  ArrowRight, ChevronDown, Download, Trash2,
} from 'lucide-react';
import {
  BulkImport as BulkImportApi,
  type BulkImportJob, type BulkImportRow, type ImportEntityType,
} from '@/lib/api/endpoints';
import { ConfirmDialog } from '@/components/ui/ConfirmDialog';

type EntityType = 'account' | 'contact' | 'lead' | 'opportunity';

const ENTITY_INFO: Record<
  EntityType,
  { label: string; columns: string[]; template: string[]; note?: string }
> = {
  account: {
    label: 'Accounts',
    columns: ['name (required)', 'country', 'industry', 'domain', 'region'],
    template: ['name', 'country', 'industry', 'domain', 'region'],
  },
  contact: {
    label: 'Contacts',
    columns: ['first_name (required)', 'last_name (required)', 'email (required)', 'account_name (required)', 'phone', 'title'],
    template: ['first_name', 'last_name', 'email', 'account_name', 'phone', 'title'],
  },
  lead: {
    label: 'Leads',
    columns: [
      'subject (required)', 'source_channel (required)',
      'account_name OR company_name (required — one, not both)',
      'contact_first_name', 'contact_last_name', 'contact_email',
      'contact_phone', 'contact_title', 'source_sub_channel',
      'estimated_value', 'currency', 'region',
      'owner_email OR owner_name', 'source_system', 'source_record_id',
    ],
    template: [
      'subject', 'source_channel', 'account_name', 'company_name',
      'contact_first_name', 'contact_last_name', 'contact_email',
      'contact_phone', 'contact_title', 'source_sub_channel',
      'estimated_value', 'currency', 'region', 'owner_email', 'owner_name',
      'source_system', 'source_record_id',
    ],
    note:
      'A lead is either against an existing account (account_name) or a '
      + 'net-new company (company_name) — set one, never both. Add '
      + 'source_system + source_record_id to make re-uploading the same '
      + 'export safe.',
  },
  opportunity: {
    label: 'Opportunities',
    columns: [
      'name (required)', 'account_name (required)', 'amount', 'currency',
      'stage', 'status (won/lost)', 'probability', 'close_date',
      'service_offering', 'heat', 'region',
      'owner_email OR owner_name', 'source_system', 'source_record_id',
    ],
    template: [
      'name', 'account_name', 'amount', 'currency', 'stage', 'status',
      'probability', 'close_date', 'service_offering', 'heat', 'region',
      'owner_email', 'owner_name', 'source_system', 'source_record_id',
    ],
    note:
      'The account must already exist — import Accounts first. Dates may be '
      + 'YYYY-MM-DD or a spreadsheet format (M/D/YYYY, D/M/YYYY): the format is '
      + 'detected once for the whole file, and a file whose dates are ambiguous '
      + 'either way is refused rather than guessed. Owner can be an email or a '
      + 'full name. Historical closes are recorded as-is under import '
      + 'authority: no customer-success handoff is raised and no realized '
      + 'revenue is written (that comes from the Delivery/PMO feed). Add '
      + 'source_system + source_record_id to make a re-upload safe.',
  },
};

export const BulkImportPanel = () => {
  const { user } = useAuth();
  const allowedEntities = useMemo<EntityType[]>(() => {
    const all = Object.keys(ENTITY_INFO) as EntityType[];
    const role = user?.role ?? '';
    if (role === 'org_admin' || role === 'super_admin') return all;
    return all.filter((k) => k === 'lead');
  }, [user?.role]);
  const [entityType, setEntityType] = useState<EntityType>('account');

  useEffect(() => {
    if (!allowedEntities.includes(entityType) && allowedEntities.length) {
      setEntityType(allowedEntities[0]);
    }
  }, [allowedEntities, entityType]);
  const [file, setFile] = useState<File | null>(null);
  const guard = useFieldGuard<'file'>();
  const [uploading, setUploading] = useState(false);
  const [jobs, setJobs] = useState<BulkImportJob[]>([]);
  const [selectedJob, setSelectedJob] = useState<BulkImportJob | null>(null);
  const [rows, setRows] = useState<BulkImportRow[]>([]);

  const reloadJobs = async () => {
    try {
      const list = await BulkImportApi.listJobs(20);
      setJobs(list);
    } catch (err) {
      const msg = err && typeof err === 'object' && 'message' in err
        ? String((err as { message?: string }).message ?? 'Failed to load jobs')
        : 'Failed to load jobs';
      toast.error(msg);
    }
  };

  useEffect(() => { void reloadJobs(); }, []);

  const reloadRows = async (jobId: string) => {
    try {
      const list = await BulkImportApi.listRows(jobId);
      setRows(list);
    } catch {
      setRows([]);
    }
  };

  const handleUpload = async () => {
    if (!file) {
      guard.block('file', 'Pick a CSV file first.');
      return;
    }
    guard.clear();
    setUploading(true);
    try {
      const job = await BulkImportApi.upload(entityType, file);
      toast.success(`Uploaded ${job.total_rows} rows — review below`);
      setFile(null);
      await reloadJobs();
      setSelectedJob(job);
      await reloadRows(job.id);
    } catch (err) {
      const msg = err && typeof err === 'object' && 'message' in err
        ? String((err as { message?: string }).message ?? 'Upload failed')
        : 'Upload failed';
      toast.error(msg);
    } finally {
      setUploading(false);
    }
  };

  const handleReviewRow = async (rowId: string, accept: boolean) => {
    try {
      await BulkImportApi.reviewRow(rowId, accept);
      if (selectedJob) {
        await reloadRows(selectedJob.id);
        await reloadJobs();
        const refreshed = await BulkImportApi.getJob(selectedJob.id);
        setSelectedJob(refreshed);
      }
    } catch (err) {
      const msg = err && typeof err === 'object' && 'message' in err
        ? String((err as { message?: string }).message ?? 'Review failed')
        : 'Review failed';
      toast.error(msg);
    }
  };

  const handleBulkAccept = async (acceptDuplicates: boolean) => {
    if (!selectedJob) return;
    try {
      const { accepted } = await BulkImportApi.bulkReview(selectedJob.id, {
        accept_all_pending: true,
        accept_duplicates: acceptDuplicates,
      });
      toast.success(`${accepted} row${accepted === 1 ? '' : 's'} accepted`);
      await reloadRows(selectedJob.id);
      const refreshed = await BulkImportApi.getJob(selectedJob.id);
      setSelectedJob(refreshed);
      await reloadJobs();
    } catch (err) {
      const msg = err && typeof err === 'object' && 'message' in err
        ? String((err as { message?: string }).message ?? 'Bulk review failed')
        : 'Bulk review failed';
      toast.error(msg);
    }
  };

  const doDeleteJob = async () => {
    if (!jobToDelete) return;
    setDeleting(true);
    try {
      await BulkImportApi.deleteJob(jobToDelete.id);
      toast.success('Import removed from the history.');
      if (selectedJob?.id === jobToDelete.id) { setSelectedJob(null); setRows([]); }
      setJobToDelete(null);
      await reloadJobs();
    } catch (err) {
      const msg = err && typeof err === 'object' && 'message' in err
        ? String((err as { message?: string }).message ?? 'Delete failed')
        : 'Delete failed';
      toast.error(msg);
    } finally {
      setDeleting(false);
    }
  };

  const [jobToDelete, setJobToDelete] = useState<BulkImportJob | null>(null);
  const [deleting, setDeleting] = useState(false);
  const [showCommitConfirm, setShowCommitConfirm] = useState(false);
  const [committing, setCommitting] = useState(false);
  const [commitProgress, setCommitProgress] = useState<number | null>(null);
  const doCommit = async () => {
    if (!selectedJob) return;
    setCommitting(true);
    setCommitProgress(0);
    try {
      const result = await BulkImportApi.commitAll(
        selectedJob.id,
        (done) => setCommitProgress(done),
      );
      toast.success(`Committed ${result.committed} · Failed ${result.failed}`);
      await reloadJobs();
      await reloadRows(selectedJob.id);
      const refreshed = await BulkImportApi.getJob(selectedJob.id);
      setSelectedJob(refreshed);
      setShowCommitConfirm(false);
    } catch (err) {
      const msg = err && typeof err === 'object' && 'message' in err
        ? String((err as { message?: string }).message ?? 'Commit failed')
        : 'Commit failed';
      toast.error(msg);
    } finally {
      setCommitting(false);
      setCommitProgress(null);
    }
  };

  const downloadTemplate = () => {
    const cols = ENTITY_INFO[entityType].template.join(',');
    const blob = new Blob([cols + '\n'], { type: 'text/csv;charset=utf-8;' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url; a.download = `${entityType}_template.csv`; a.click();
    URL.revokeObjectURL(url);
  };

  return (
    <div className="space-y-6">
      <div className="rounded-xl border border-border bg-card p-5 shadow-card">
        <h2 className="text-base font-semibold">Upload CSV</h2>
        <div className="mt-4 grid grid-cols-1 gap-3 md:grid-cols-3">
          <div>
            <label className="mb-1 block text-xs font-medium text-muted-foreground">Entity type</label>
            <select
              value={entityType}
              onChange={(e) => setEntityType(e.target.value as EntityType)}
              className="h-9 w-full rounded-md border border-input bg-background px-3 text-sm outline-none focus:ring-2 focus:ring-ring"
            >
              {allowedEntities.map((k) => (
                <option key={k} value={k}>{ENTITY_INFO[k].label}</option>
              ))}
            </select>
          </div>
          <div className="md:col-span-2">
            <label className="mb-1 block text-xs font-medium text-muted-foreground">CSV file</label>
            <div className="flex items-center gap-2">
              <input
                type="file"
                accept=".csv,text/csv"
                onChange={(e) => setFile(e.target.files?.[0] ?? null)}
                {...guard.mark('file')}
                className={cn('block w-full rounded-md text-sm file:mr-3 file:rounded-md file:border-0 file:bg-muted file:px-3 file:py-1.5 file:text-sm file:font-medium hover:file:bg-accent',
                              guard.isBlocked('file') && 'ring-2 ring-destructive/40')}
              />
              <button
                onClick={downloadTemplate}
                className="inline-flex items-center gap-1 rounded-md border border-input bg-background px-2.5 py-1.5 text-xs whitespace-nowrap hover:bg-accent"
                title="Download a CSV template"
              >
                <Download className="h-3.5 w-3.5" /> Template
              </button>
            </div>
          </div>
        </div>

        <p className="mt-3 text-xs text-muted-foreground">
          Columns: <span className="font-mono">{ENTITY_INFO[entityType].columns.join(', ')}</span>
        </p>
        {ENTITY_INFO[entityType].note && (
          <p className="mt-2 text-xs text-muted-foreground">
            {ENTITY_INFO[entityType].note}
          </p>
        )}

        <div className="mt-4 flex items-center justify-end gap-2">
          <button
            onClick={handleUpload}
            disabled={!file || uploading}
            className="inline-flex items-center gap-1.5 rounded-md bg-primary px-4 py-2 text-sm font-semibold text-primary-foreground hover:bg-primary/90 disabled:opacity-40"
          >
            <Upload className="h-4 w-4" /> {uploading ? 'Uploading…' : 'Upload & dedup'}
          </button>
        </div>
      </div>

      <div className="rounded-xl border border-border bg-card shadow-card">
        <div className="border-b border-border px-5 py-3">
          <h2 className="text-base font-semibold">Recent jobs</h2>
        </div>
        {jobs.length === 0 ? (
          <p className="px-5 py-6 text-sm text-muted-foreground">No imports yet.</p>
        ) : (
          <div className="divide-y divide-border">
            {jobs.map((j) => {
              const open = selectedJob?.id === j.id;
              return (
                <div key={j.id}>
                  <div className={cn('flex items-center gap-3 px-5 py-3', open && 'bg-accent/40')}>
                    <button
                      type="button"
                      aria-expanded={open}
                      onClick={() => {
                        if (open) { setSelectedJob(null); setRows([]); return; }
                        setSelectedJob(j);
                        void reloadRows(j.id);
                      }}
                      className="flex min-w-0 flex-1 items-center gap-3 text-left"
                    >
                      <FileText className="h-4 w-4 shrink-0 text-muted-foreground" />
                      <div className="min-w-0 flex-1">
                        <p className="truncate text-sm font-medium">{j.file_name}</p>
                        <p className="text-xs text-muted-foreground">
                          {j.entity_type} &middot; {j.total_rows} rows &middot; {formatDateTime(j.uploaded_at)}
                        </p>
                      </div>
                      <div className="flex shrink-0 items-center gap-3 text-xs">
                        {j.rows_pending_review > 0 && (
                          <span className="rounded-full bg-warning/10 px-2 py-0.5 text-warning">
                            {j.rows_pending_review} review
                          </span>
                        )}
                        {j.rows_accepted > 0 && (
                          <span className="rounded-full bg-success/10 px-2 py-0.5 text-success">
                            {j.rows_accepted} accepted
                          </span>
                        )}
                        {j.rows_rejected > 0 && (
                          <span className="rounded-full bg-destructive/10 px-2 py-0.5 text-destructive">
                            {j.rows_rejected} rejected
                          </span>
                        )}
                        {j.rows_committed > 0 && (
                          <span className="rounded-full bg-primary/10 px-2 py-0.5 text-primary">
                            {j.rows_committed} imported
                          </span>
                        )}
                        <ChevronDown
                          className={cn('h-4 w-4 text-muted-foreground transition-transform',
                                        open && 'rotate-180')}
                        />
                      </div>
                    </button>
                    <button
                      type="button"
                      onClick={() => setJobToDelete(j)}
                      title="Remove this import from the history. The records it created are kept."
                      aria-label={`Delete the import history for ${j.file_name}`}
                      className="shrink-0 rounded-md p-1.5 text-muted-foreground hover:bg-destructive/10 hover:text-destructive"
                    >
                      <Trash2 className="h-4 w-4" />
                    </button>
                  </div>

                  {open && (
                    <div className="border-t border-border/60 bg-muted/20 px-5 py-3">
                      <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
                        <p className="text-xs text-muted-foreground">
                          {j.rows_pending_review} need review &middot; {j.rows_accepted} accepted
                          &middot; {j.rows_rejected} rejected &middot; {j.rows_committed} imported
                        </p>
                        <div className="flex items-center gap-2">
                          {j.rows_pending_review > 0 && (
                            <>
                              <button
                                onClick={() => handleBulkAccept(false)}
                                className="rounded-md border border-input bg-background px-3 py-1.5 text-xs hover:bg-accent"
                              >
                                Accept all pending
                              </button>
                              {j.entity_type !== 'lead' && (
                                <button
                                  onClick={() => handleBulkAccept(true)}
                                  title="Also accept the rows flagged as possible duplicates"
                                  className="rounded-md border border-input bg-background px-3 py-1.5 text-xs hover:bg-accent"
                                >
                                  + accept duplicates
                                </button>
                              )}
                            </>
                          )}
                          {j.rows_accepted > 0 && (
                            <button
                              onClick={() => setShowCommitConfirm(true)}
                              className="rounded-md bg-primary px-3 py-1.5 text-xs font-semibold text-primary-foreground hover:bg-primary/90"
                            >
                              Commit {j.rows_accepted}
                            </button>
                          )}
                        </div>
                      </div>
                      <div className="overflow-hidden rounded-lg border border-border bg-card">
                        <ImportRowReview
                          rows={rows}
                          entityType={j.entity_type as ImportEntityType}
                          onReview={handleReviewRow}
                        />
                      </div>
                    </div>
                  )}
                </div>
              );
            })}
          </div>
        )}
      </div>

      <ConfirmDialog
        open={!!jobToDelete}
        title="Remove this import from the history?"
        message={
          <>
            <span className="font-medium">{jobToDelete?.file_name}</span> and its
            row-by-row result will be removed from this list.
            {(jobToDelete?.rows_committed ?? 0) > 0 && (
              <>
                {' '}The <span className="font-medium">{jobToDelete?.rows_committed}</span>{' '}
                record(s) it imported are <span className="font-medium">kept</span> —
                this only clears the upload record, it does not undo the import.
              </>
            )}
          </>
        }
        confirmLabel="Remove from history"
        destructive
        busy={deleting}
        onConfirm={doDeleteJob}
        onClose={() => { if (!deleting) setJobToDelete(null); }}
      />

      <ConfirmDialog
        open={showCommitConfirm}
        title="Commit import"
        message={
          <p>
            Commit <span className="font-semibold">{selectedJob?.rows_accepted ?? 0}</span> accepted
            row{(selectedJob?.rows_accepted ?? 0) === 1 ? '' : 's'} to{' '}
            <span className="font-semibold">{selectedJob?.entity_type}s</span>? Per-row failures will be
            captured on the row; partial commits are explicit so you can retry.
            {(selectedJob?.rows_accepted ?? 0) > 500 && commitProgress === null && (
              <span className="mt-2 block text-xs text-muted-foreground">
                A file this size commits in batches and takes a while — around
                a second per 60 rows. Leave this open; the count below moves as
                rows land.
              </span>
            )}
            {commitProgress !== null && (
              <span className="mt-2 block text-xs font-medium">
                Committed {commitProgress} of {selectedJob?.rows_accepted ?? 0}…
              </span>
            )}
          </p>
        }
        confirmLabel="Commit"
        busy={committing}
        onConfirm={doCommit}
        onClose={() => { if (!committing) setShowCommitConfirm(false); }}
      />
    </div>
  );
};


export default BulkImportPanel;
