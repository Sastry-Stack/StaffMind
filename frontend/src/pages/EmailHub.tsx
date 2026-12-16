import { useMemo, useState } from 'react';
import { motion } from 'framer-motion';
import { toast } from 'sonner';
import { FieldError } from '@/components/shared/FieldError';
import { useFieldGuard } from '@/lib/forms/useFieldGuard';
import { cn } from '@/lib/utils';
import {
  Search, Plus, Pencil, Trash2, Loader2, Copy, Mail, User, Check,
} from 'lucide-react';
import { useRemoteData } from '@/lib/api/useRemoteData';
import { RemoteBoundary } from '@/lib/api/RemoteBoundary';
import { Dialog, DialogContent, DialogHeader, DialogTitle } from '@/components/ui/dialog';
import { ConfirmDialog } from '@/components/ui/ConfirmDialog';
import { EmailTemplates as EmailApi, type RemoteRecord } from '@/lib/api/endpoints';
import { useAuth } from '@/contexts/AuthContext';
import { formatApiError } from '@/lib/api/formatError';

type Template = {
  id: string;
  name: string;
  category: string;
  subject: string;
  body: string;
  isShared: boolean;
  authorName: string | null;
};

const toTemplate = (r: RemoteRecord): Template => ({
  id: String(r.id ?? ''),
  name: String(r.name ?? 'Untitled'),
  category: String(r.category ?? 'General'),
  subject: String(r.subject ?? ''),
  body: String(r.body ?? ''),
  isShared: r.is_shared !== false,
  authorName: typeof r.author_name === 'string' ? r.author_name : null,
});

const AUTHOR_ROLES = ['sales_manager', 'sales_ops', 'marketing_lead', 'exec', 'org_admin', 'super_admin'];

// Renders inside the Settings → Email Hub tab (System Settings owns the
// page-level header; this is the panel content only — no title of its own).
export const EmailHubPanel = () => {
  const state = useRemoteData<Template[]>(
    ['email-templates', 'list'],
    () => EmailApi.list().then((rows) => (Array.isArray(rows) ? rows : []).map(toTemplate)),
    // An empty list is a valid "ok" here — the inner page renders its own
    // empty placeholder *with* the New Template button, so authors can
    // create the first template instead of dead-ending on a Refresh card.
    { isEmpty: () => false },
  );
  return (
    <RemoteBoundary
      state={state}
      emptyTitle="No email templates yet"
      emptyMessage="The email hub is empty. Authors (managers, ops, marketing, exec, admins) can add reusable email templates the team can copy or open in their mail client."
    >
      {(rows) => <EmailInner remote={rows} />}
    </RemoteBoundary>
  );
};

type Draft = { id?: string; name: string; category: string; subject: string; body: string; isShared: boolean };
const BLANK: Draft = { name: '', category: 'General', subject: '', body: '', isShared: true };

const EmailInner = ({ remote }: { remote: Template[] }) => {
  const { user } = useAuth();
  const canAuthor = !!user && AUTHOR_ROLES.includes(user.role);
  const [templates, setTemplates] = useState<Template[]>(remote);
  const [search, setSearch] = useState('');
  const [category, setCategory] = useState('all');
  const [selected, setSelected] = useState<string | null>(null);
  const [draft, setDraft] = useState<Draft | null>(null);
  const guard = useFieldGuard<'name'>();
  const [saving, setSaving] = useState(false);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [confirmDelete, setConfirmDelete] = useState<{ id: string; name: string } | null>(null);

  const categories = useMemo(() => Array.from(new Set(templates.map((t) => t.category))).sort(), [templates]);
  const filtered = useMemo(() => {
    const q = search.toLowerCase();
    return templates.filter((t) => {
      if (category !== 'all' && t.category !== category) return false;
      if (!q) return true;
      return t.name.toLowerCase().includes(q) || t.subject.toLowerCase().includes(q) || t.body.toLowerCase().includes(q);
    });
  }, [templates, search, category]);

  const open = templates.find((t) => t.id === selected);

  const copyToClipboard = async (t: Template) => {
    try {
      await navigator.clipboard.writeText(`Subject: ${t.subject}\n\n${t.body}`);
      toast.success('Copied subject + body to clipboard');
    } catch {
      toast.error('Clipboard not available in this browser');
    }
  };
  const openInMail = (t: Template) => {
    // Hand the rendered template to the user's mail client. No backend
    // send — honest given SMTP/Graph aren't wired in this environment.
    window.location.href = `mailto:?subject=${encodeURIComponent(t.subject)}&body=${encodeURIComponent(t.body)}`;
  };

  const save = async () => {
    if (!draft) return;
    if (draft.name.trim().length < 2) return guard.block('name', 'Name needs at least 2 characters.');
    guard.clear();
    setSaving(true);
    const body = { name: draft.name.trim(), category: draft.category.trim() || 'General', subject: draft.subject, body: draft.body, is_shared: draft.isShared };
    try {
      const saved = toTemplate(draft.id ? await EmailApi.update(draft.id, body) : await EmailApi.create(body));
      setTemplates((prev) => draft.id ? prev.map((t) => (t.id === saved.id ? saved : t)) : [saved, ...prev]);
      toast.success(draft.id ? 'Template updated' : 'Template created');
      setDraft(null);
    } catch (err) {
      toast.error(formatApiError(err, 'Failed to save template'));
    } finally {
      setSaving(false);
    }
  };

  const remove = (id: string, name: string) => {
    setConfirmDelete({ id, name });
  };

  const confirmRemove = async () => {
    if (!confirmDelete) return;
    const { id } = confirmDelete;
    setBusyId(id);
    const prev = templates;
    setTemplates((t) => t.filter((x) => x.id !== id));
    if (selected === id) setSelected(null);
    try {
      await EmailApi.delete(id);
      setConfirmDelete(null);
      toast.success('Template deleted');
    } catch (err) {
      setTemplates(prev);
      toast.error(formatApiError(err, 'Failed to delete'));
    } finally {
      setBusyId(null);
    }
  };

  return (
    <div className="space-y-6">
      <div className="flex items-center justify-between gap-3">
        <p className="text-sm text-muted-foreground">{templates.length} template{templates.length === 1 ? '' : 's'} · copy or open in your mail client</p>
        {canAuthor && (
          <button onClick={() => setDraft({ ...BLANK })} className="inline-flex items-center gap-1.5 rounded-lg gradient-primary px-4 py-2 text-sm font-medium text-primary-foreground shadow-glow">
            <Plus className="h-4 w-4" /> New Template
          </button>
        )}
      </div>

      <div className="flex flex-col gap-3 sm:flex-row sm:items-center">
        <div className="relative flex-1">
          <Search className="absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-muted-foreground" />
          <input value={search} onChange={(e) => setSearch(e.target.value)} placeholder="Search templates…"
            className="h-10 w-full rounded-lg border border-input bg-background pl-9 pr-4 text-sm outline-none focus:ring-2 focus:ring-ring" />
        </div>
        {categories.length > 0 && (
          <div className="flex flex-wrap gap-1.5">
            <button onClick={() => setCategory('all')} className={`rounded-full px-3 py-1 text-xs font-medium transition-colors ${category === 'all' ? 'bg-primary text-primary-foreground' : 'border border-border bg-card text-muted-foreground hover:bg-accent'}`}>All</button>
            {categories.map((c) => (
              <button key={c} onClick={() => setCategory(c)} className={`rounded-full px-3 py-1 text-xs font-medium transition-colors ${category === c ? 'bg-primary text-primary-foreground' : 'border border-border bg-card text-muted-foreground hover:bg-accent'}`}>{c}</button>
            ))}
          </div>
        )}
      </div>

      {filtered.length === 0 ? (
        <div className="rounded-xl border border-dashed border-border bg-muted/20 p-8 text-center">
          <Mail className="mx-auto mb-2 h-6 w-6 text-muted-foreground" />
          {templates.length === 0 ? (
            <>
              <p className="text-sm font-medium">No templates yet</p>
              <p className="mx-auto mt-1 max-w-md text-xs text-muted-foreground">
                {canAuthor
                  ? 'Create the first reusable email template — the team can copy it or open it in their mail client.'
                  : 'Templates are added by managers, ops, marketing, exec, or admins. Once one is authored it will appear here.'}
              </p>
              {canAuthor && (
                <button onClick={() => setDraft({ ...BLANK })} className="mt-3 inline-flex items-center gap-1.5 rounded-lg gradient-primary px-4 py-2 text-sm font-medium text-primary-foreground shadow-glow">
                  <Plus className="h-4 w-4" /> New Template
                </button>
              )}
            </>
          ) : (
            <>
              <p className="text-sm font-medium">No templates match</p>
              <p className="mt-1 text-xs text-muted-foreground">Adjust your search or category filter.</p>
            </>
          )}
        </div>
      ) : (
        <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
          {filtered.map((t) => (
            <motion.div key={t.id} initial={{ opacity: 0, y: 10 }} animate={{ opacity: 1, y: 0 }}
              onClick={() => setSelected(t.id)}
              className="group cursor-pointer rounded-xl border border-border bg-card p-4 shadow-card transition-all hover:-translate-y-0.5 hover:border-primary/40 hover:shadow-glow">
              <div className="flex items-start justify-between gap-2">
                <span className="rounded-full bg-primary/10 px-2 py-0.5 text-xs font-semibold text-primary">{t.category}</span>
                {!t.isShared && <span className="rounded-full bg-muted px-2 py-0.5 text-xs text-muted-foreground">Private</span>}
              </div>
              <p className="mt-2 font-semibold leading-tight line-clamp-1">{t.name}</p>
              <p className="mt-1 text-xs text-muted-foreground line-clamp-1">Subj: {t.subject || '—'}</p>
              <p className="mt-1 text-xs text-muted-foreground line-clamp-2">{t.body || 'No content.'}</p>
              <div className="mt-3 flex items-center justify-between">
                <span className="inline-flex items-center gap-1 text-xs text-muted-foreground truncate"><User className="h-3 w-3" /> {t.authorName ?? 'Unknown'}</span>
                <button onClick={(e) => { e.stopPropagation(); copyToClipboard(t); }} className="inline-flex items-center gap-1 rounded-md border border-border px-2 py-0.5 text-xs hover:bg-accent"><Copy className="h-3 w-3" /> Copy</button>
              </div>
            </motion.div>
          ))}
        </div>
      )}

      {/* Reader / use modal */}
      <Dialog open={!!open} onOpenChange={(o) => { if (!o) setSelected(null); }}>
        {open && (
          <DialogContent className="flex max-h-[88vh] w-full max-w-2xl flex-col gap-0 p-0">
            <div className="flex items-start justify-between gap-3 border-b border-border p-5">
              <DialogHeader className="block space-y-0 text-left">
                <span className="rounded-full bg-primary/10 px-2 py-0.5 text-xs font-semibold text-primary">{open.category}</span>
                <DialogTitle className="mt-2 text-xl font-bold">{open.name}</DialogTitle>
                <p className="mt-1 text-xs text-muted-foreground">By {open.authorName ?? 'Unknown'}</p>
              </DialogHeader>
              <div className="flex items-center gap-1 pr-8">
                {canAuthor && (
                  <>
                    <button onClick={() => { setDraft({ id: open.id, name: open.name, category: open.category, subject: open.subject, body: open.body, isShared: open.isShared }); setSelected(null); }}
                      className="rounded-md border border-border bg-card px-2 py-1 text-xs font-medium hover:bg-accent inline-flex items-center gap-1"><Pencil className="h-3 w-3" /> Edit</button>
                    <button onClick={() => remove(open.id, open.name)} disabled={busyId === open.id}
                      className="rounded-md border border-destructive/40 bg-destructive/10 px-2 py-1 text-destructive hover:bg-destructive/20 disabled:opacity-50">
                      {busyId === open.id ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Trash2 className="h-3.5 w-3.5" />}
                    </button>
                  </>
                )}
              </div>
            </div>
            <div className="overflow-y-auto p-5 space-y-3">
              <div>
                <p className="text-xs uppercase tracking-wide text-muted-foreground">Subject</p>
                <p className="text-sm font-medium">{open.subject || '—'}</p>
              </div>
              <div>
                <p className="text-xs uppercase tracking-wide text-muted-foreground">Body</p>
                <div className="mt-1 whitespace-pre-wrap rounded-lg border border-border bg-muted/20 p-3 text-sm leading-relaxed text-foreground/90">{open.body || 'No content.'}</div>
              </div>
            </div>
            <div className="flex justify-end gap-2 border-t border-border p-4">
              <button onClick={() => copyToClipboard(open)} className="inline-flex items-center gap-1.5 rounded-lg border border-border px-4 py-2 text-sm hover:bg-accent"><Copy className="h-4 w-4" /> Copy</button>
              <button onClick={() => openInMail(open)} className="inline-flex items-center gap-1.5 rounded-lg gradient-primary px-4 py-2 text-sm font-medium text-primary-foreground shadow-glow"><Mail className="h-4 w-4" /> Open in mail client</button>
            </div>
          </DialogContent>
        )}
      </Dialog>

      {/* Create / edit modal */}
      <Dialog open={!!draft} onOpenChange={(o) => { if (!o && !saving) setDraft(null); }}>
        {draft && (
          <DialogContent className="flex max-h-[90vh] w-full max-w-2xl flex-col gap-0 p-0">
              <DialogHeader className="border-b border-border p-5 text-left">
                <DialogTitle className="text-lg font-bold">{draft.id ? 'Edit template' : 'New template'}</DialogTitle>
              </DialogHeader>
              <div className="space-y-3 overflow-y-auto p-5">
                <div className="grid grid-cols-2 gap-3">
                  <div>
                    <label className="mb-1 block text-xs font-medium text-muted-foreground">Name *</label>
                    <input value={draft.name} onChange={(e) => setDraft({ ...draft, name: e.target.value })} autoFocus
                      {...guard.mark('name')}
                      className={cn('w-full rounded-lg border border-input bg-background px-3 py-2 text-sm outline-none focus:ring-2 focus:ring-ring',
                                    guard.bad('name'))} placeholder="e.g. Intro / follow-up" />
                    <FieldError guard={guard} field="name" />
                  </div>
                  <div>
                    <label className="mb-1 block text-xs font-medium text-muted-foreground">Category</label>
                    <input value={draft.category} onChange={(e) => setDraft({ ...draft, category: e.target.value })}
                      className="w-full rounded-lg border border-input bg-background px-3 py-2 text-sm outline-none focus:ring-2 focus:ring-ring" placeholder="e.g. Outreach" />
                  </div>
                </div>
                <div>
                  <label className="mb-1 block text-xs font-medium text-muted-foreground">Subject</label>
                  <input value={draft.subject} onChange={(e) => setDraft({ ...draft, subject: e.target.value })}
                    className="w-full rounded-lg border border-input bg-background px-3 py-2 text-sm outline-none focus:ring-2 focus:ring-ring" placeholder="e.g. Following up on our conversation" />
                </div>
                <div>
                  <label className="mb-1 block text-xs font-medium text-muted-foreground">Body</label>
                  <textarea value={draft.body} onChange={(e) => setDraft({ ...draft, body: e.target.value })} rows={10}
                    className="w-full rounded-lg border border-input bg-background p-3 text-sm outline-none focus:ring-2 focus:ring-ring resize-y" placeholder="e.g. Hi {{first_name}}, …" />
                </div>
                <label className="flex cursor-pointer items-center gap-2 text-xs text-muted-foreground">
                  <button type="button" role="checkbox" aria-checked={draft.isShared} onClick={() => setDraft({ ...draft, isShared: !draft.isShared })}
                    className={`flex h-4 w-4 items-center justify-center rounded border transition-colors ${draft.isShared ? 'border-primary bg-primary text-primary-foreground' : 'border-input bg-background'}`}>
                    {draft.isShared && <Check className="h-3 w-3" />}
                  </button>
                  Shared with the whole org
                </label>
              </div>
              <div className="flex justify-end gap-2 border-t border-border p-4">
                <button onClick={() => setDraft(null)} disabled={saving} className="rounded-lg border border-border px-4 py-2 text-sm hover:bg-accent disabled:opacity-50">Cancel</button>
                <button onClick={save} disabled={saving} className="inline-flex items-center gap-1.5 rounded-lg gradient-primary px-4 py-2 text-sm font-medium text-primary-foreground shadow-glow disabled:opacity-50">
                  {saving ? <><Loader2 className="h-4 w-4 animate-spin" /> Saving…</> : <><Check className="h-4 w-4" /> {draft.id ? 'Save changes' : 'Create'}</>}
                </button>
              </div>
          </DialogContent>
        )}
      </Dialog>

      <ConfirmDialog
        open={!!confirmDelete}
        title="Delete template"
        destructive
        busy={!!confirmDelete && busyId === confirmDelete.id}
        confirmLabel="Delete template"
        icon={<Trash2 className="h-5 w-5 text-destructive" />}
        message={<p>Delete <span className="font-semibold">"{confirmDelete?.name}"</span>?</p>}
        onConfirm={confirmRemove}
        onClose={() => setConfirmDelete(null)}
      />
    </div>
  );
};

export default EmailHubPanel;
