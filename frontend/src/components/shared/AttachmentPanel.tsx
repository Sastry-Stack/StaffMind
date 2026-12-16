/**
 * AttachmentPanel — ONE reusable Documents surface for every StaffMind record.
 *
 * Mounted (unchanged pages) on Account, Contact, Lead and Opportunity. Direct-
 * to-blob upload: initiate → PUT bytes straight to the short-lived grant URL
 * (raw XHR, so no bearer token ever reaches storage, and we get progress) →
 * complete. Storage paths / SAS are never shown. Documents carry a fixed
 * CATEGORY (Contract / Proposal / …) + normalised free-text TAGS, editable
 * after upload and filterable in the list. Actions are role-gated to mirror the
 * backend (write = the parent entity's write roles; delete = manager+).
 */
import { forwardRef, useCallback, useEffect, useImperativeHandle, useRef, useState } from 'react';
import { toast } from 'sonner';
import {
  Archive, Download, FileText, Filter, Loader2, Pencil, RotateCw, Trash2, Undo2,
  Upload,
} from 'lucide-react';

import { Documents, type DocumentEntityType, type DocumentRecord, type UploadGrant }
  from '@/lib/api/endpoints';
import { formatApiError } from '@/lib/api/formatError';
import { MAX_UPLOAD_BYTES, uploadDocument } from '@/lib/api/uploadDocument';
import { useAuth } from '@/contexts/AuthContext';
import { canWritePipeline, canWriteLeads, canWriteContacts, isManagerPlus,
  canSelfDeleteDocument, PIPELINE_WRITE_ROLES, LEAD_WRITE_ROLES, CONTACT_WRITE_ROLES }
  from '@/lib/roles';
import { Button } from '@/components/ui/button';
import { Badge } from '@/components/ui/badge';
import {
  Dialog, DialogContent, DialogFooter, DialogHeader, DialogTitle,
} from '@/components/ui/dialog';
import { ConfirmActionDialog } from '@/components/shared/ConfirmActionDialog';

type Props = { entityType: DocumentEntityType; entityId: string };

/** Imperative handle so a page's own "Upload Documents" quick-action (e.g.
 *  Leads' What You Can Do row) can open the native file picker directly
 *  instead of just scrolling to this panel and leaving the user to find the
 *  Upload button themselves. The picker then flows into the SAME staged →
 *  UploadDialog (category + tags) → upload path as clicking Upload here —
 *  no parallel upload trigger, just a shortcut into the existing one. */
export type AttachmentPanelHandle = { openUploadPicker: () => void };

/**
 * Fired after any successful document mutation so OTHER mounted panels
 * reload. Two panels can show the same documents at once — the Promote
 * dialog's uploader over the lead record's own panel, or a converted lead
 * mirroring the deal's files — and each kept only its own state, so an
 * upload looked like it had failed until a page refresh. (Users then
 * uploaded again: that is where duplicate rows came from.)
 *
 * Listeners reload unconditionally rather than matching on entity, because
 * a write to one record legitimately changes another's list (the mirror).
 */
export const DOCUMENTS_CHANGED_EVENT = 'staffmind:documents-changed';

const announceDocumentsChanged = () =>
  window.dispatchEvent(new CustomEvent(DOCUMENTS_CHANGED_EVENT));

type Upload = { key: string; name: string; pct: number; error?: string };

// One cap, stated where the upload is performed.
const MAX_BYTES = MAX_UPLOAD_BYTES;

// Friendly labels for the keys in document_rules.DOCUMENT_CATEGORIES. The
// backend validates the SHAPE of a category, not its membership, so this is a
// suggestion list — users may add their own type (see CUSTOM_VALUE).
const CATEGORY_LABELS: Record<string, string> = {
  rfp_rfi: 'RFP / RFI',
  requirements: 'Requirements',
  proposal: 'Proposal',
  quote: 'Quote',
  budget_approval: 'Budget approval',
  email_approval: 'Email approval',
  meeting_notes: 'Meeting notes',
  case_study: 'Case study',
  nda: 'NDA',
  sow: 'SOW',
  contract: 'Contract',
  invoice: 'Invoice',
  presentation: 'Presentation',
  report: 'Report',
  other: 'Other',
};

// Which types to OFFER per record. A lead converts on evidence (an RFI, a
// requirements doc, an approval); invoices and SOWs belong to the deal. Every
// key is still accepted everywhere — this only orders the suggestions so the
// relevant ones are not buried.
const SUGGESTED_BY_ENTITY: Record<DocumentEntityType, string[]> = {
  lead: ['rfp_rfi', 'requirements', 'meeting_notes', 'budget_approval',
         'email_approval', 'proposal', 'quote', 'presentation', 'case_study',
         'nda', 'other'],
  opportunity: ['proposal', 'quote', 'sow', 'contract', 'nda', 'requirements',
                'rfp_rfi', 'presentation', 'meeting_notes', 'budget_approval',
                'invoice', 'report', 'other'],
  account: ['contract', 'sow', 'nda', 'invoice', 'report', 'presentation',
            'case_study', 'meeting_notes', 'other'],
  contact: ['meeting_notes', 'email_approval', 'presentation', 'nda', 'other'],
};

/** Sentinel for the "type your own" option in the type <select>. */
const CUSTOM_VALUE = '__custom__';

/** Mirror of document_rules.normalize_category — so the label we show after a
 *  custom entry matches the key the server will actually store. Like the
 *  server, it does NOT truncate; the input is length-capped instead, so an
 *  over-long type can't be typed rather than being silently shortened. */
export function normalizeCategory(raw: string): string {
  return raw.trim().toLowerCase().replace(/[^a-z0-9]+/g, '_').replace(/^_+|_+$/g, '');
}
const MAX_CATEGORY_LEN = 32;

/** Title-case an org-authored key that has no shipped label. */
const humanizeCategory = (v: string) =>
  v.replace(/_/g, ' ').replace(/^./, (c) => c.toUpperCase());

const categoryLabel = (v: string | null) =>
  v ? (CATEGORY_LABELS[v] ?? humanizeCategory(v)) : null;

const STATUS_LABEL: Record<string, string> = {
  pending_upload: 'Uploading…', uploaded: 'Processing…', scanning: 'Scanning…',
  ready: 'Ready', quarantined: 'Quarantined', failed: 'Failed', archived: 'Archived',
};

function humanSize(n: number | null): string {
  if (!n && n !== 0) return '—';
  const u = ['B', 'KB', 'MB', 'GB'];
  let i = 0;
  let v = n;
  while (v >= 1024 && i < u.length - 1) { v /= 1024; i += 1; }
  return `${v.toFixed(i === 0 ? 0 : 1)} ${u[i]}`;
}

function canWriteFor(entityType: DocumentEntityType, role?: string | null): boolean {
  if (entityType === 'lead') return canWriteLeads(role);
  if (entityType === 'contact') return canWriteContacts(role);
  return canWritePipeline(role); // account | opportunity
}

/** The role tuple governing writes on this record type — the same mapping the
 *  backend's `_WRITE_ROLES` uses, needed by the document self-delete rule. */
function writeRolesFor(entityType: DocumentEntityType): readonly string[] {
  if (entityType === 'lead') return LEAD_WRITE_ROLES;
  if (entityType === 'contact') return CONTACT_WRITE_ROLES;
  return PIPELINE_WRITE_ROLES; // account | opportunity
}

/**
 * ONE type picker for both dialogs (rule 12) — suggestions for this record,
 * any org-authored type already in use, plus "Add a custom type…". Emits the
 * normalized key, never the raw text, so a typed type and a picked type are
 * the same value.
 */
function CategorySelect({
  entityType, value, onChange, extra = [],
}: {
  entityType: DocumentEntityType;
  value: string;
  onChange: (v: string) => void;
  extra?: string[];
}) {
  const suggested = SUGGESTED_BY_ENTITY[entityType] ?? SUGGESTED_BY_ENTITY.account;
  // Types already on this record (or on this document) stay selectable even
  // when they are not in the suggestion list for the entity.
  const options = Array.from(new Set([...suggested, ...extra.filter(Boolean)]));
  const custom = value !== '' && !options.includes(value);

  return (
    <div className="space-y-1.5">
      <select
        aria-label="Document type"
        value={custom ? CUSTOM_VALUE : value}
        onChange={(e) => onChange(e.target.value === CUSTOM_VALUE ? ' ' : e.target.value)}
        className="w-full rounded-md border border-border bg-background px-3 py-2 text-sm"
      >
        <option value="">Uncategorised</option>
        {options.map((c) => (
          <option key={c} value={c}>{categoryLabel(c)}</option>
        ))}
        <option value={CUSTOM_VALUE}>Add a custom type…</option>
      </select>
      {custom && (
        <input
          autoFocus
          maxLength={MAX_CATEGORY_LEN}
          aria-label="Custom document type"
          placeholder="e.g. Security questionnaire"
          defaultValue={value.trim() ? categoryLabel(value) ?? '' : ''}
          onChange={(e) => onChange(normalizeCategory(e.target.value) || ' ')}
          className="w-full rounded-md border border-border bg-background px-3 py-2 text-sm"
        />
      )}
    </div>
  );
}

export const AttachmentPanel = forwardRef<AttachmentPanelHandle, Props>(function AttachmentPanel(
  { entityType, entityId }, ref,
) {
  const { user } = useAuth();
  const canWrite = canWriteFor(entityType, user?.role);
  const canDelete = isManagerPlus(user?.role);

  const [docs, setDocs] = useState<DocumentRecord[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [uploads, setUploads] = useState<Record<string, Upload>>({});
  const [dragging, setDragging] = useState(false);
  const [filter, setFilter] = useState<string>(''); // '' = all categories
  const [staged, setStaged] = useState<File[] | null>(null); // files awaiting labels
  const [editing, setEditing] = useState<DocumentRecord | null>(null);
  const [deleting, setDeleting] = useState<DocumentRecord | null>(null);
  const inputRef = useRef<HTMLInputElement>(null);

  useImperativeHandle(ref, () => ({
    // Mirrors the Upload button's own `canWrite` gate — a quick-action
    // trigger must not do something the click-through button wouldn't.
    openUploadPicker: () => { if (canWrite) inputRef.current?.click(); },
  }), [canWrite]);

  const load = useCallback(async () => {
    setError(null);
    try {
      setDocs(await Documents.list(entityType, entityId));
    } catch (e) {
      setError(formatApiError(e));
    }
  }, [entityType, entityId]);

  useEffect(() => { setDocs(null); void load(); }, [load]);

  // Reload when any panel anywhere reports a change (see the event's docstring).
  useEffect(() => {
    const onChanged = () => { void load(); };
    window.addEventListener(DOCUMENTS_CHANGED_EVENT, onChanged);
    return () => window.removeEventListener(DOCUMENTS_CHANGED_EVENT, onChanged);
  }, [load]);

  const setUpload = (key: string, patch: Partial<Upload>) =>
    setUploads((u) => ({ ...u, [key]: { ...u[key], ...patch } }));

  const runUpload = useCallback(async (
    file: File, key: string, category: string | null, tags: string[],
  ) => {
    try {
      setUpload(key, { pct: 0, error: undefined });
      // The sequence (initiate -> PUT -> complete, and abandoning its own
      // stub on failure) lives in lib/api/uploadDocument, because attaching
      // the MSA during account CREATE needs it too and there must not be two
      // copies of the cleanup.
      await uploadDocument({
        entityType, entityId, file,
        category: category || null, tags,
        onProgress: (p) => setUpload(key, { pct: p }),
      });
      setUploads((u) => { const n = { ...u }; delete n[key]; return n; });
      toast.success(`Uploaded ${file.name}`);
      // Clear any active filter: a file typed differently from what is being
      // filtered would land outside the visible list, which reads as a failed
      // upload — and that is how people end up uploading the same file twice.
      setFilter('');
      await load();
      announceDocumentsChanged();
    } catch (e) {
      // uploadDocument has already abandoned its own incomplete document, so
      // there is nothing to tidy here — only something to say.
      setUpload(key, { error: formatApiError(e) });
    }
  }, [entityType, entityId, load]);

  // Selecting/dropping files STAGES them — we ask for type + tags first, then
  // upload with those labels applied (classify at upload, not after).
  const addFiles = useCallback((files: FileList | File[]) => {
    const arr = Array.from(files);
    if (arr.length) setStaged(arr);
  }, []);

  const startUpload = useCallback((category: string | null, tags: string[]) => {
    (staged ?? []).forEach((file, i) => {
      const key = `${Date.now()}-${i}-${file.name}`;
      setUpload(key, { key, name: file.name, pct: 0 });
      void runUpload(file, key, category, tags);
    });
    setStaged(null);
  }, [staged, runUpload]);

  const onDrop = (e: React.DragEvent) => {
    e.preventDefault(); setDragging(false);
    if (canWrite && e.dataTransfer.files?.length) addFiles(e.dataTransfer.files);
  };

  const doDownload = async (d: DocumentRecord) => {
    try {
      const { url } = await Documents.download(d.id);
      window.open(url, '_blank', 'noopener,noreferrer');
    } catch (e) { toast.error(formatApiError(e)); }
  };
  const doArchive = async (d: DocumentRecord) => {
    try { await Documents.archive(d.id); toast.success('Archived'); await load(); announceDocumentsChanged(); }
    catch (e) { toast.error(formatApiError(e)); }
  };
  const doRestore = async (d: DocumentRecord) => {
    try { await Documents.restore(d.id); toast.success('Restored'); await load(); announceDocumentsChanged(); }
    catch (e) { toast.error(formatApiError(e)); }
  };

  const activeUploads = Object.values(uploads);
  // Persisted list shows only settled documents — transient pending/uploaded/
  // scanning states are covered by the in-flight progress cards above, so they
  // never linger here as ghost "Uploading…" rows.
  const LISTED = ['ready', 'archived', 'failed'];
  const settled = (docs ?? []).filter((d) => LISTED.includes(d.status));
  const visible = settled.filter((d) => !filter || d.category === filter);
  // Filter by what is actually HERE — listing the whole catalog offered mostly
  // dead options, and would miss org-authored types entirely.
  const presentCategories = Array.from(
    new Set(settled.map((d) => d.category).filter(Boolean) as string[]),
  ).sort((a, b) => (categoryLabel(a) ?? a).localeCompare(categoryLabel(b) ?? b));
  // A filter whose type has left the record (re-typed, archived, deleted) would
  // hide everything behind a control that is itself no longer rendered — an
  // inescapable empty list. Drop it.
  const presentKey = presentCategories.join('|');
  useEffect(() => {
    if (filter && !presentCategories.includes(filter)) setFilter('');
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [filter, presentKey]);
  // A mirrored row is the SAME document, shown from a related record (a
  // converted lead displaying the deal's files). It stays fully actionable —
  // the badge says where it lives, and the server authorizes every write
  // against its real parent anyway, so there is nothing to gain by making the
  // user navigate to the deal just to delete a file.
  const canEdit = (_d: DocumentRecord) => canWrite;
  // Mirrors the server's two-rule gate (document_rules.self_delete_refusal,
  // then the manager+ fallback). This used to grant the uploader case only for
  // `status === 'failed'` and check only one of the two ownership columns, so
  // it was already narrower than the backend it claimed to mirror.
  const canRemove = (d: DocumentRecord) =>
    canDelete || canSelfDeleteDocument(d, user, writeRolesFor(entityType));

  return (
    // min-w-0 so the panel can shrink inside a flex/grid parent (e.g. the
    // Promote dialog, whose DialogContent is a grid) instead of forcing its
    // content-width onto the container.
    <div className="min-w-0 space-y-3" data-testid="attachment-panel">
      {/* flex-wrap: in a narrow host the filter + Upload drop to their own
          line rather than overflowing off the edge. */}
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h3 className="text-sm font-semibold flex items-center gap-2">
          <FileText className="h-4 w-4 text-primary" /> Documents
        </h3>
        <div className="flex items-center gap-2">
          {/* Shown only when there is genuinely something to filter. With one
              type on the record it offered a single option and, sitting next to
              Upload, read as "choose the type of the file I'm adding" — the
              type is chosen in the upload dialog (custom types included), never
              here. The funnel icon says which of the two this is. */}
          {presentCategories.length > 1 && (
            <span className="flex items-center gap-1 text-muted-foreground">
              <Filter className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
              <select
                aria-label="Filter documents by type"
                value={filter}
                onChange={(e) => setFilter(e.target.value)}
                className="rounded-md border border-border bg-background px-2 py-1 text-xs text-foreground"
              >
                <option value="">All types</option>
                {presentCategories.map((c) => (
                  <option key={c} value={c}>{categoryLabel(c)}</option>
                ))}
              </select>
            </span>
          )}
          {canWrite && (
            <Button size="sm" variant="outline" onClick={() => inputRef.current?.click()}>
              <Upload className="h-4 w-4 mr-1" /> Upload
            </Button>
          )}
        </div>
      </div>

      {canWrite && (
        <div
          role="button"
          tabIndex={0}
          aria-label="Upload documents: drag and drop files here or press Enter to choose files"
          onClick={() => inputRef.current?.click()}
          onKeyDown={(e) => { if (e.key === 'Enter' || e.key === ' ') inputRef.current?.click(); }}
          onDragOver={(e) => { e.preventDefault(); setDragging(true); }}
          onDragLeave={() => setDragging(false)}
          onDrop={onDrop}
          className={`rounded-md border border-dashed p-4 text-center text-xs cursor-pointer transition-colors
            ${dragging ? 'border-primary bg-primary/5' : 'border-muted-foreground/25 hover:border-primary/50'}`}
        >
          Drag &amp; drop files here, or click to browse
          <input
            ref={inputRef} type="file" multiple className="hidden"
            aria-hidden="true"
            onChange={(e) => { if (e.target.files) addFiles(e.target.files); e.target.value = ''; }}
          />
        </div>
      )}

      {/* in-flight uploads */}
      {activeUploads.map((u) => (
        <div key={u.key} className="rounded-md border p-2 text-xs" data-testid="upload-row">
          <div className="flex items-center justify-between">
            <span className="truncate">{u.name}</span>
            {u.error
              ? <span className="text-destructive">{u.error}</span>
              : <span className="text-muted-foreground flex items-center gap-1">
                  <Loader2 className="h-3 w-3 animate-spin" /> {u.pct}%
                </span>}
          </div>
          {!u.error && (
            <div className="mt-1 h-1 w-full rounded bg-muted overflow-hidden">
              <div className="h-full bg-primary transition-all" style={{ width: `${u.pct}%` }} />
            </div>
          )}
          {u.error && (
            <button
              className="mt-1 text-primary hover:underline flex items-center gap-1"
              onClick={() => setUploads((s) => { const n = { ...s }; delete n[u.key]; return n; })}
            >
              <RotateCw className="h-3 w-3" /> Dismiss
            </button>
          )}
        </div>
      ))}

      {/* list */}
      {error && <p className="text-xs text-destructive" role="alert">{error}</p>}
      {!error && docs === null && (
        <p className="text-xs text-muted-foreground" data-testid="doc-loading">Loading documents…</p>
      )}
      {!error && docs !== null && settled.length === 0 && activeUploads.length === 0 && (
        <p className="text-xs text-muted-foreground" data-testid="doc-empty">No documents yet.</p>
      )}
      {!error && settled.length > 0 && visible.length === 0 && (
        <p className="text-xs text-muted-foreground" data-testid="doc-filtered-empty">
          No documents of this type.
        </p>
      )}
      <ul className="space-y-1">
        {visible.map((d) => (
          <li key={d.id} data-testid="doc-row"
              className="flex items-center gap-2 rounded-md border p-2 text-xs">
            <FileText className="h-4 w-4 shrink-0 text-muted-foreground" />
            <div className="min-w-0 flex-1">
              <div className="flex items-center gap-1.5 flex-wrap">
                {/* min-w: in a narrow host (a dialog) the badges wrap to the
                    next line instead of shaving the filename to two letters. */}
                <span className="min-w-[7rem] truncate font-medium">{d.display_name}</span>
                {categoryLabel(d.category) && (
                  <Badge variant="secondary" className="text-[10px] px-1.5 py-0">
                    {categoryLabel(d.category)}
                  </Badge>
                )}
                {d.tags?.map((t) => (
                  <span key={t} className="rounded bg-muted px-1.5 py-0 text-[10px] text-muted-foreground">
                    #{t}
                  </span>
                ))}
                {d.mirrored && (
                  <Badge variant="outline" className="text-[10px] px-1.5 py-0">
                    on the opportunity
                  </Badge>
                )}
              </div>
              <div className="text-muted-foreground">
                {humanSize(d.size_bytes)} · {STATUS_LABEL[d.status] ?? d.status}
                {d.status === 'failed' && d.failure_reason ? ` · ${d.failure_reason}` : ''}
              </div>
            </div>
            <div className="flex items-center gap-1 shrink-0">
              {(d.status === 'ready' || d.status === 'archived') && (
                <Button size="icon" variant="ghost" aria-label={`Download ${d.display_name}`}
                        onClick={() => doDownload(d)}>
                  <Download className="h-4 w-4" />
                </Button>
              )}
              {canEdit(d) && d.status === 'ready' && (
                <>
                  <Button size="icon" variant="ghost" aria-label={`Edit ${d.display_name}`}
                          onClick={() => setEditing(d)}>
                    <Pencil className="h-4 w-4" />
                  </Button>
                  <Button size="icon" variant="ghost" aria-label={`Archive ${d.display_name}`}
                          onClick={() => doArchive(d)}>
                    <Archive className="h-4 w-4" />
                  </Button>
                </>
              )}
              {canEdit(d) && d.status === 'archived' && (
                <Button size="icon" variant="ghost" aria-label={`Restore ${d.display_name}`}
                        onClick={() => doRestore(d)}>
                  <Undo2 className="h-4 w-4" />
                </Button>
              )}
              {canRemove(d) && (
                <Button size="icon" variant="ghost"
                        aria-label={`${d.status === 'failed' ? 'Remove' : 'Delete'} ${d.display_name}`}
                        onClick={() => setDeleting(d)}>
                  <Trash2 className="h-4 w-4 text-destructive" />
                </Button>
              )}
            </div>
          </li>
        ))}
      </ul>

      {staged && (
        <UploadDialog
          files={staged}
          entityType={entityType}
          onClose={() => setStaged(null)}
          onConfirm={(category, tags) => startUpload(category, tags)}
        />
      )}
      {editing && (
        <EditDocumentDialog
          doc={editing}
          entityType={entityType}
          onClose={() => setEditing(null)}
          onSaved={async () => { setEditing(null); await load(); announceDocumentsChanged(); }}
        />
      )}
      {deleting && (
        <ConfirmActionDialog
          open
          tone="destructive"
          title="Delete document?"
          message={`"${deleting.display_name}" will be removed from this record. An administrator can restore it from the recycle bin.`}
          confirmLabel="Delete"
          onClose={() => setDeleting(null)}
          onConfirm={async () => {
            try { await Documents.remove(deleting.id); toast.success('Deleted'); await load(); announceDocumentsChanged(); }
            catch (e) { toast.error(formatApiError(e)); }
            finally { setDeleting(null); }
          }}
        />
      )}
    </div>
  );
});

/** Edit a document's name + category + tags (shadcn Dialog — rule 10). */
function EditDocumentDialog({
  doc, entityType, onClose, onSaved,
}: {
  doc: DocumentRecord;
  entityType: DocumentEntityType;
  onClose: () => void;
  onSaved: () => void;
}) {
  const [name, setName] = useState(doc.display_name);
  const [category, setCategory] = useState<string>(doc.category ?? '');
  const [tagsText, setTagsText] = useState((doc.tags ?? []).join(', '));
  const [busy, setBusy] = useState(false);

  const save = async () => {
    setBusy(true);
    try {
      const tags = tagsText.split(',').map((t) => t.trim()).filter(Boolean);
      await Documents.update(doc.id, {
        display_name: name.trim() || doc.display_name,
        category: normalizeCategory(category) || null,
        tags,
      });
      toast.success('Saved');
      onSaved();
    } catch (e) {
      toast.error(formatApiError(e));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Dialog open onOpenChange={(o) => { if (!o && !busy) onClose(); }}>
      <DialogContent>
        <DialogHeader><DialogTitle>Edit document</DialogTitle></DialogHeader>
        <div className="space-y-3">
          <div>
            <label className="mb-1 block text-xs font-medium text-muted-foreground">Display name</label>
            <input
              aria-label="Display name"
              value={name} onChange={(e) => setName(e.target.value)}
              className="w-full rounded-md border border-border bg-background px-3 py-2 text-sm"
            />
          </div>
          <div>
            <label className="mb-1 block text-xs font-medium text-muted-foreground">Type</label>
            <CategorySelect
              entityType={entityType}
              value={category}
              onChange={setCategory}
              extra={doc.category ? [doc.category] : []}
            />
          </div>
          <div>
            <label className="mb-1 block text-xs font-medium text-muted-foreground">
              Tags (comma-separated)
            </label>
            <input
              value={tagsText} onChange={(e) => setTagsText(e.target.value)}
              placeholder="e.g. signed, final, q3"
              className="w-full rounded-md border border-border bg-background px-3 py-2 text-sm"
            />
          </div>
        </div>
        <DialogFooter>
          <Button variant="outline" onClick={onClose} disabled={busy}>Cancel</Button>
          <Button onClick={save} disabled={busy}>{busy ? 'Saving…' : 'Save'}</Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

/** Ask for type + tags BEFORE uploading (labels apply to all staged files). */
function UploadDialog({
  files, entityType, onClose, onConfirm,
}: {
  files: File[];
  entityType: DocumentEntityType;
  onClose: () => void;
  onConfirm: (category: string | null, tags: string[]) => void;
}) {
  const [category, setCategory] = useState<string>('');
  const [tagsText, setTagsText] = useState('');

  const confirm = () => {
    const tags = tagsText.split(',').map((t) => t.trim()).filter(Boolean);
    onConfirm(normalizeCategory(category) || null, tags);
  };

  return (
    <Dialog open onOpenChange={(o) => { if (!o) onClose(); }}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>
            Upload {files.length === 1 ? files[0].name : `${files.length} files`}
          </DialogTitle>
        </DialogHeader>
        <div className="space-y-3">
          {files.length > 1 && (
            <ul className="max-h-24 overflow-auto rounded-md border bg-muted/30 p-2 text-xs text-muted-foreground">
              {files.map((f) => <li key={f.name} className="truncate">{f.name}</li>)}
            </ul>
          )}
          <div>
            <label className="mb-1 block text-xs font-medium text-muted-foreground">Type</label>
            <CategorySelect
              entityType={entityType}
              value={category}
              onChange={setCategory}
            />
          </div>
          <div>
            <label className="mb-1 block text-xs font-medium text-muted-foreground">
              Tags (comma-separated)
            </label>
            <input
              aria-label="Tags"
              value={tagsText} onChange={(e) => setTagsText(e.target.value)}
              placeholder="e.g. signed, final, q3"
              className="w-full rounded-md border border-border bg-background px-3 py-2 text-sm"
            />
          </div>
          {files.length > 1 && (
            <p className="text-[11px] text-muted-foreground">
              Type &amp; tags apply to all {files.length} files. Edit any individually after upload.
            </p>
          )}
        </div>
        <DialogFooter>
          <Button variant="outline" onClick={onClose}>Cancel</Button>
          <Button onClick={confirm}>Upload</Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

export default AttachmentPanel;
