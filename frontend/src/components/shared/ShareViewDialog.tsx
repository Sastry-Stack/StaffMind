import { useCallback, useEffect, useState } from 'react';
import { Globe, Loader2, Users } from 'lucide-react';
import { toast } from 'sonner';

import { EntityMultiFacet, rememberLabels } from '@/components/enterprise';
import {
  Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle,
} from '@/components/ui/dialog';
import { Button } from '@/components/ui/button';
import { SavedViews, ShareTargets } from '@/lib/api/endpoints';
import { formatApiError } from '@/lib/api/formatError';
import { cn } from '@/lib/utils';

type Visibility = 'private' | 'org' | 'users';

export const ShareViewDialog = ({
  open, onClose, viewId, viewName, initialVisibility = 'private', onShared,
}: {
  open: boolean;
  onClose: () => void;
  viewId: string;
  viewName: string;
  initialVisibility?: Visibility;
  onShared?: (visibility: Visibility) => void;
}) => {
  const [mode, setMode] = useState<'org' | 'users'>(
    initialVisibility === 'org' ? 'org' : 'users',
  );
  const [selected, setSelected] = useState('');
  const [busy, setBusy] = useState(false);
  const [loading, setLoading] = useState(false);

  useEffect(() => {
    if (!open) return;
    setMode(initialVisibility === 'org' ? 'org' : 'users');
    setSelected('');
    if (initialVisibility !== 'users') return;
    setLoading(true);
    SavedViews.shares(viewId)
      .then((r) => {
        rememberLabels(r.items.map((i) => ({ value: i.user_id, label: i.name })));
        setSelected(r.items.map((i) => i.user_id).join(','));
      })
      .catch(() => { })
      .finally(() => setLoading(false));
  }, [open, viewId, initialVisibility]);

  const search = useCallback(
    (q: string) =>
      q.length < 2
        ? Promise.resolve([])
        : ShareTargets.search(q).then((rows) =>
            rows.map((r) => ({ value: r.id, label: r.name })),
          ),
    [],
  );

  const ids = selected.split(',').map((s) => s.trim()).filter(Boolean);

  const submit = async () => {
    if (mode === 'users' && !ids.length) {
      toast.error('Choose at least one person, or share with the whole organisation.');
      return;
    }
    setBusy(true);
    try {
      await SavedViews.setShares(viewId, mode, mode === 'users' ? ids : []);
      toast.success(
        mode === 'org'
          ? `“${viewName}” is now visible to everyone in your organisation.`
          : `“${viewName}” shared with ${ids.length} ${ids.length === 1 ? 'person' : 'people'}.`,
      );
      onShared?.(mode);
      onClose();
    } catch (e) {
      toast.error(formatApiError(e, 'Could not share that view.'));
    } finally {
      setBusy(false);
    }
  };

  const stopSharing = async () => {
    setBusy(true);
    try {
      await SavedViews.setShares(viewId, 'private', []);
      toast.success(`“${viewName}” is private again.`);
      onShared?.('private');
      onClose();
    } catch (e) {
      toast.error(formatApiError(e, 'Could not stop sharing that view.'));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Dialog open={open} onOpenChange={(o) => { if (!o && !busy) onClose(); }}>
      <DialogContent className="sm:max-w-lg">
        <DialogHeader>
          <DialogTitle>Share “{viewName}”</DialogTitle>
          <DialogDescription>
            A view is a set of filters, not a set of records. People you share
            it with still see only the data their own access allows.
          </DialogDescription>
        </DialogHeader>

        <div className="space-y-3">
          <div className="grid grid-cols-2 gap-2">
            <ModeButton
              active={mode === 'org'}
              icon={Globe}
              label="Everyone"
              hint="Anyone in your organisation"
              onClick={() => setMode('org')}
            />
            <ModeButton
              active={mode === 'users'}
              icon={Users}
              label="Specific people"
              hint="Choose who"
              onClick={() => setMode('users')}
            />
          </div>

          {mode === 'users' && (
            <div className="rounded-lg border border-border p-1" data-testid="share-people">
              {loading ? (
                <p className="flex items-center gap-2 px-2 py-3 text-sm text-muted-foreground">
                  <Loader2 className="h-3.5 w-3.5 animate-spin" /> Loading…
                </p>
              ) : (
                <EntityMultiFacet
                  value={selected}
                  onChange={setSelected}
                  search={search}
                  placeholder="Search people…"
                  emptyLabel="Type a name to search."
                  immediate
                />
              )}
            </div>
          )}

          <p className="text-xs text-muted-foreground">
            They can use this view, make it their default and copy it. Only you
            can rename, change or delete it.
          </p>
        </div>

        <DialogFooter className="gap-2 sm:justify-between">
          {initialVisibility !== 'private' ? (
            <Button variant="ghost" disabled={busy} onClick={() => void stopSharing()}>
              Stop sharing
            </Button>
          ) : <span />}
          <div className="flex gap-2">
            <Button variant="outline" disabled={busy} onClick={onClose}>Cancel</Button>
            <Button disabled={busy} onClick={() => void submit()}>
              {busy ? <Loader2 className="h-4 w-4 animate-spin" /> : 'Share'}
            </Button>
          </div>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
};

const ModeButton = ({ active, icon: Icon, label, hint, onClick }: {
  active: boolean;
  icon: typeof Globe;
  label: string;
  hint: string;
  onClick: () => void;
}) => (
  <button
    type="button"
    onClick={onClick}
    aria-pressed={active}
    className={cn(
      'flex flex-col items-start gap-0.5 rounded-lg border p-3 text-left transition-colors',
      active ? 'border-primary bg-primary/5' : 'border-border hover:bg-accent',
    )}
  >
    <span className="flex items-center gap-2 text-sm font-medium">
      <Icon className="h-4 w-4" /> {label}
    </span>
    <span className="text-xs text-muted-foreground">{hint}</span>
  </button>
);
