import { useMemo, useState } from 'react';
import { motion } from 'framer-motion';
import { toast } from 'sonner';
import { FieldError } from '@/components/shared/FieldError';
import { useFieldGuard } from '@/lib/forms/useFieldGuard';
import { cn } from '@/lib/utils';
import {
  Search, Plus, Pencil, Trash2, Loader2, Tag, BookOpen, User, Check,
} from 'lucide-react';
import { useRemoteData } from '@/lib/api/useRemoteData';
import { RemoteBoundary } from '@/lib/api/RemoteBoundary';
import { Dialog, DialogContent, DialogHeader, DialogTitle } from '@/components/ui/dialog';
import { ConfirmDialog } from '@/components/ui/ConfirmDialog';
import { Knowledge as KnowledgeApi, type RemoteRecord } from '@/lib/api/endpoints';
import { useAuth } from '@/contexts/AuthContext';
import { formatApiError } from '@/lib/api/formatError';

type Article = {
  id: string;
  title: string;
  category: string;
  body: string;
  tags: string[];
  isPublished: boolean;
  authorName: string | null;
  updatedAt: string;
};

const toArticle = (r: RemoteRecord): Article => ({
  id: String(r.id ?? ''),
  title: String(r.title ?? 'Untitled'),
  category: String(r.category ?? 'General'),
  body: String(r.body ?? ''),
  tags: typeof r.tags === 'string' && r.tags.trim()
    ? r.tags.split(',').map((t) => t.trim()).filter(Boolean)
    : [],
  isPublished: r.is_published !== false,
  authorName: typeof r.author_name === 'string' ? r.author_name : null,
  updatedAt: String(r.updated_at ?? ''),
});

const AUTHOR_ROLES = ['sales_manager', 'sales_ops', 'marketing_lead', 'exec', 'org_admin', 'super_admin'];

// Renders inside the Settings → Knowledge Base tab (System Settings owns the
// page-level header; this is the panel content only — no title of its own).
export const KnowledgeBasePanel = () => {
  const state = useRemoteData<Article[]>(
    ['knowledge', 'list'],
    () => KnowledgeApi.list().then((rows) => (Array.isArray(rows) ? rows : []).map(toArticle)),
    // An empty list is a valid "ok" here — the inner page renders its own
    // empty placeholder *with* the New Article button, so authors can
    // create the first article instead of dead-ending on a Refresh card.
    { isEmpty: () => false },
  );
  return (
    <RemoteBoundary
      state={state}
      emptyTitle="No articles yet"
      emptyMessage="The knowledge base is empty. Authors (managers, ops, marketing, exec, admins) can add playbooks and reference articles."
    >
      {(rows) => <KnowledgeInner remote={rows} />}
    </RemoteBoundary>
  );
};

type Draft = { id?: string; title: string; category: string; tags: string; body: string; isPublished: boolean };
const BLANK: Draft = { title: '', category: 'General', tags: '', body: '', isPublished: true };

const KnowledgeInner = ({ remote }: { remote: Article[] }) => {
  const { user } = useAuth();
  const canAuthor = !!user && AUTHOR_ROLES.includes(user.role);
  const [articles, setArticles] = useState<Article[]>(remote);
  const [search, setSearch] = useState('');
  const [category, setCategory] = useState<string>('all');
  const [selected, setSelected] = useState<string | null>(null);
  const [draft, setDraft] = useState<Draft | null>(null);
  const guard = useFieldGuard<'title'>();
  const [saving, setSaving] = useState(false);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [confirmDelete, setConfirmDelete] = useState<{ id: string; title: string } | null>(null);

  const categories = useMemo(
    () => Array.from(new Set(articles.map((a) => a.category))).sort(),
    [articles],
  );

  const filtered = useMemo(() => {
    const q = search.toLowerCase();
    return articles.filter((a) => {
      if (category !== 'all' && a.category !== category) return false;
      if (!q) return true;
      return a.title.toLowerCase().includes(q)
        || a.body.toLowerCase().includes(q)
        || a.tags.some((t) => t.toLowerCase().includes(q));
    });
  }, [articles, search, category]);

  const open = articles.find((a) => a.id === selected);

  const save = async () => {
    if (!draft) return;
    if (draft.title.trim().length < 2) return guard.block('title', 'Title needs at least 2 characters.');
    guard.clear();
    setSaving(true);
    const body = {
      title: draft.title.trim(),
      category: draft.category.trim() || 'General',
      body: draft.body,
      tags: draft.tags.trim() || null,
      is_published: draft.isPublished,
    };
    try {
      const saved = toArticle(
        draft.id ? await KnowledgeApi.update(draft.id, body) : await KnowledgeApi.create(body),
      );
      setArticles((prev) => draft.id ? prev.map((a) => (a.id === saved.id ? saved : a)) : [saved, ...prev]);
      toast.success(draft.id ? 'Article updated' : 'Article published');
      setDraft(null);
    } catch (err) {
      toast.error(formatApiError(err, 'Failed to save article'));
    } finally {
      setSaving(false);
    }
  };

  const remove = (id: string, title: string) => {
    setConfirmDelete({ id, title });
  };

  const confirmRemove = async () => {
    if (!confirmDelete) return;
    const { id } = confirmDelete;
    setBusyId(id);
    const prev = articles;
    setArticles((a) => a.filter((x) => x.id !== id));
    if (selected === id) setSelected(null);
    try {
      await KnowledgeApi.delete(id);
      setConfirmDelete(null);
      toast.success('Article deleted');
    } catch (err) {
      setArticles(prev);
      toast.error(formatApiError(err, 'Failed to delete'));
    } finally {
      setBusyId(null);
    }
  };

  return (
    <div className="space-y-6">
      <div className="flex items-center justify-between gap-3">
        <p className="text-sm text-muted-foreground">{articles.length} article{articles.length === 1 ? '' : 's'} · playbooks &amp; reference</p>
        {canAuthor && (
          <button
            onClick={() => setDraft({ ...BLANK })}
            className="inline-flex items-center gap-1.5 rounded-lg gradient-primary px-4 py-2 text-sm font-medium text-primary-foreground shadow-glow"
          >
            <Plus className="h-4 w-4" /> New Article
          </button>
        )}
      </div>

      {/* Search + category filter */}
      <div className="flex flex-col gap-3 sm:flex-row sm:items-center">
        <div className="relative flex-1">
          <Search className="absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-muted-foreground" />
          <input
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            placeholder="Search articles, tags, content…"
            className="h-10 w-full rounded-lg border border-input bg-background pl-9 pr-4 text-sm outline-none focus:ring-2 focus:ring-ring"
          />
        </div>
        {categories.length > 0 && (
          <div className="flex flex-wrap gap-1.5">
            <button
              onClick={() => setCategory('all')}
              className={`rounded-full px-3 py-1 text-xs font-medium transition-colors ${category === 'all' ? 'bg-primary text-primary-foreground' : 'border border-border bg-card text-muted-foreground hover:bg-accent'}`}
            >All</button>
            {categories.map((c) => (
              <button
                key={c}
                onClick={() => setCategory(c)}
                className={`rounded-full px-3 py-1 text-xs font-medium transition-colors ${category === c ? 'bg-primary text-primary-foreground' : 'border border-border bg-card text-muted-foreground hover:bg-accent'}`}
              >{c}</button>
            ))}
          </div>
        )}
      </div>

      {filtered.length === 0 ? (
        <div className="rounded-xl border border-dashed border-border bg-muted/20 p-8 text-center">
          <BookOpen className="mx-auto mb-2 h-6 w-6 text-muted-foreground" />
          {articles.length === 0 ? (
            <>
              <p className="text-sm font-medium">No articles yet</p>
              <p className="mx-auto mt-1 max-w-md text-xs text-muted-foreground">
                {canAuthor
                  ? 'Create the first playbook or reference article for the team.'
                  : 'Articles are added by managers, ops, marketing, exec, or admins. Once one is published it will appear here.'}
              </p>
              {canAuthor && (
                <button onClick={() => setDraft({ ...BLANK })} className="mt-3 inline-flex items-center gap-1.5 rounded-lg gradient-primary px-4 py-2 text-sm font-medium text-primary-foreground shadow-glow">
                  <Plus className="h-4 w-4" /> New Article
                </button>
              )}
            </>
          ) : (
            <>
              <p className="text-sm font-medium">No articles match</p>
              <p className="mt-1 text-xs text-muted-foreground">Adjust your search or category filter.</p>
            </>
          )}
        </div>
      ) : (
        <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
          {filtered.map((a) => (
            <motion.div
              key={a.id}
              initial={{ opacity: 0, y: 10 }}
              animate={{ opacity: 1, y: 0 }}
              onClick={() => setSelected(a.id)}
              className="group cursor-pointer rounded-xl border border-border bg-card p-4 shadow-card transition-all hover:-translate-y-0.5 hover:border-primary/40 hover:shadow-glow"
            >
              <div className="flex items-start justify-between gap-2">
                <span className="rounded-full bg-primary/10 px-2 py-0.5 text-xs font-semibold text-primary">{a.category}</span>
                {!a.isPublished && <span className="rounded-full bg-muted px-2 py-0.5 text-xs text-muted-foreground">Draft</span>}
              </div>
              <p className="mt-2 font-semibold leading-tight line-clamp-2">{a.title}</p>
              <p className="mt-1 text-xs text-muted-foreground line-clamp-3">{a.body || 'No content yet.'}</p>
              <div className="mt-3 flex items-center justify-between text-xs text-muted-foreground">
                <span className="inline-flex items-center gap-1 truncate"><User className="h-3 w-3" /> {a.authorName ?? 'Unknown'}</span>
                {a.tags.length > 0 && <span className="inline-flex items-center gap-1"><Tag className="h-3 w-3" /> {a.tags.length}</span>}
              </div>
            </motion.div>
          ))}
        </div>
      )}

      {/* Reader modal */}
      <Dialog open={!!open} onOpenChange={(o) => { if (!o) setSelected(null); }}>
        {open && (
          <DialogContent className="flex max-h-[88vh] w-full max-w-2xl flex-col gap-0 p-0">
            <div className="flex items-start justify-between gap-3 border-b border-border p-5">
              <DialogHeader className="block space-y-0 text-left">
                <span className="rounded-full bg-primary/10 px-2 py-0.5 text-xs font-semibold text-primary">{open.category}</span>
                <DialogTitle className="mt-2 text-xl font-bold">{open.title}</DialogTitle>
                <p className="mt-1 text-xs text-muted-foreground">By {open.authorName ?? 'Unknown'}</p>
              </DialogHeader>
              <div className="flex items-center gap-1 pr-8">
                {canAuthor && (
                  <>
                    <button onClick={() => { setDraft({ id: open.id, title: open.title, category: open.category, tags: open.tags.join(', '), body: open.body, isPublished: open.isPublished }); setSelected(null); }}
                      className="rounded-md border border-border bg-card px-2 py-1 text-xs font-medium hover:bg-accent inline-flex items-center gap-1"><Pencil className="h-3 w-3" /> Edit</button>
                    <button onClick={() => remove(open.id, open.title)} disabled={busyId === open.id}
                      className="rounded-md border border-destructive/40 bg-destructive/10 px-2 py-1 text-destructive hover:bg-destructive/20 disabled:opacity-50">
                      {busyId === open.id ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Trash2 className="h-3.5 w-3.5" />}
                    </button>
                  </>
                )}
              </div>
            </div>
            <div className="overflow-y-auto p-5">
              {open.tags.length > 0 && (
                <div className="mb-3 flex flex-wrap gap-1.5">
                  {open.tags.map((t) => <span key={t} className="rounded-full bg-muted px-2 py-0.5 text-xs text-muted-foreground">#{t}</span>)}
                </div>
              )}
              <div className="whitespace-pre-wrap text-sm leading-relaxed text-foreground/90">{open.body || 'No content yet.'}</div>
            </div>
          </DialogContent>
        )}
      </Dialog>

      {/* Create / Edit modal */}
      <Dialog open={!!draft} onOpenChange={(o) => { if (!o && !saving) setDraft(null); }}>
        {draft && (
          <DialogContent className="flex max-h-[90vh] w-full max-w-2xl flex-col gap-0 p-0">
              <DialogHeader className="border-b border-border p-5 text-left">
                <DialogTitle className="text-lg font-bold">{draft.id ? 'Edit article' : 'New article'}</DialogTitle>
              </DialogHeader>
              <div className="space-y-3 overflow-y-auto p-5">
                <div>
                  <label className="mb-1 block text-xs font-medium text-muted-foreground">Title *</label>
                  <input value={draft.title} onChange={(e) => setDraft({ ...draft, title: e.target.value })} autoFocus
                    {...guard.mark('title')}
                    className={cn('w-full rounded-lg border border-input bg-background px-3 py-2 text-sm outline-none focus:ring-2 focus:ring-ring',
                                  guard.bad('title'))} placeholder="e.g. Discovery-call playbook" />
                  <FieldError guard={guard} field="title" />
                </div>
                <div className="grid grid-cols-2 gap-3">
                  <div>
                    <label className="mb-1 block text-xs font-medium text-muted-foreground">Category</label>
                    <input value={draft.category} onChange={(e) => setDraft({ ...draft, category: e.target.value })}
                      className="w-full rounded-lg border border-input bg-background px-3 py-2 text-sm outline-none focus:ring-2 focus:ring-ring" placeholder="e.g. Playbooks" />
                  </div>
                  <div>
                    <label className="mb-1 block text-xs font-medium text-muted-foreground">Tags (comma-separated)</label>
                    <input value={draft.tags} onChange={(e) => setDraft({ ...draft, tags: e.target.value })}
                      className="w-full rounded-lg border border-input bg-background px-3 py-2 text-sm outline-none focus:ring-2 focus:ring-ring" placeholder="e.g. discovery, qualification" />
                  </div>
                </div>
                <div>
                  <label className="mb-1 block text-xs font-medium text-muted-foreground">Content</label>
                  <textarea value={draft.body} onChange={(e) => setDraft({ ...draft, body: e.target.value })} rows={10}
                    className="w-full rounded-lg border border-input bg-background p-3 text-sm outline-none focus:ring-2 focus:ring-ring resize-y" placeholder="Write the playbook / reference content…" />
                </div>
                <label className="flex cursor-pointer items-center gap-2 text-xs text-muted-foreground">
                  <button type="button" role="checkbox" aria-checked={draft.isPublished}
                    onClick={() => setDraft({ ...draft, isPublished: !draft.isPublished })}
                    className={`flex h-4 w-4 items-center justify-center rounded border transition-colors ${draft.isPublished ? 'border-primary bg-primary text-primary-foreground' : 'border-input bg-background'}`}>
                    {draft.isPublished && <Check className="h-3 w-3" />}
                  </button>
                  Published (visible to the whole org)
                </label>
              </div>
              <div className="flex justify-end gap-2 border-t border-border p-4">
                <button onClick={() => setDraft(null)} disabled={saving} className="rounded-lg border border-border px-4 py-2 text-sm hover:bg-accent disabled:opacity-50">Cancel</button>
                <button onClick={save} disabled={saving} className="inline-flex items-center gap-1.5 rounded-lg gradient-primary px-4 py-2 text-sm font-medium text-primary-foreground shadow-glow disabled:opacity-50">
                  {saving ? <><Loader2 className="h-4 w-4 animate-spin" /> Saving…</> : <><Check className="h-4 w-4" /> {draft.id ? 'Save changes' : 'Publish'}</>}
                </button>
              </div>
          </DialogContent>
        )}
      </Dialog>

      <ConfirmDialog
        open={!!confirmDelete}
        title="Delete article"
        destructive
        busy={!!confirmDelete && busyId === confirmDelete.id}
        confirmLabel="Delete article"
        icon={<Trash2 className="h-5 w-5 text-destructive" />}
        message={<p>Delete <span className="font-semibold">"{confirmDelete?.title}"</span>?</p>}
        onConfirm={confirmRemove}
        onClose={() => setConfirmDelete(null)}
      />
    </div>
  );
};

export default KnowledgeBasePanel;
