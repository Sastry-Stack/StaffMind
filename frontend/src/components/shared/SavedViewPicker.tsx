import { useEffect, useMemo, useRef, useState } from 'react';
import { toast } from 'sonner';
import {
  Check, ChevronDown, Copy, EyeOff, ListFilter, Loader2, Pencil, Pin, Plus,
  Save, Share2, Trash2,
} from 'lucide-react';

import {
  DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuLabel,
  DropdownMenuSeparator, DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu';
import {
  Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle,
} from '@/components/ui/dialog';
import { ConfirmActionDialog } from '@/components/shared/ConfirmActionDialog';
import { ShareViewDialog } from '@/components/shared/ShareViewDialog';
import { dropdownMaxHeight } from '@/components/enterprise';
import { FieldError } from '@/components/shared/FieldError';
import { useFieldGuard } from '@/lib/forms/useFieldGuard';
import { formatApiError } from '@/lib/api/formatError';
import { SavedViews, type SavedViewPayload, type SavedViewRecord } from '@/lib/api/endpoints';
import { cn } from '@/lib/utils';

export interface SavedViewPickerProps {
  entity: string;
  currentPayload: () => SavedViewPayload;
  onApply: (payload: SavedViewPayload) => void;
  onClear: () => void;
  onActiveChange?: (view: SavedViewRecord | null) => void;
  noun?: string;
  deepLinked?: boolean;
}

function samePayload(a: SavedViewPayload, b: SavedViewPayload): boolean {
  const sameList = (x: string[], y: string[]) =>
    x.length === y.length && x.every((v, i) => v === y[i]);
  const sameSet = (x: string[], y: string[]) =>
    x.length === y.length && [...x].sort().every((v, i) => v === [...y].sort()[i]);
  const keys = new Set([...Object.keys(a.facets), ...Object.keys(b.facets)]);
  for (const k of keys) {
    if ((a.facets[k] || '') !== (b.facets[k] || '')) return false;
  }
  return (
    a.q === b.q
    && a.sort === b.sort
    && a.order === b.order
    && a.date_preset === b.date_preset
    && (a.date_from ?? null) === (b.date_from ?? null)
    && (a.date_to ?? null) === (b.date_to ?? null)
    && a.attention_active === b.attention_active
    && sameSet(a.hidden_columns, b.hidden_columns)
    && sameList(a.column_order, b.column_order)
  );
}

export const SavedViewPicker = ({
  entity, currentPayload, onApply, onClear, onActiveChange,
  noun = 'records', deepLinked = false,
}: SavedViewPickerProps) => {
  const [views, setViews] = useState<SavedViewRecord[]>([]);
  const [loading, setLoading] = useState(true);
  const [activeId, setActiveId] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const submitting = useRef(false);

  const [nameDialog, setNameDialog] = useState<null | { mode: 'save-as' | 'rename'; value: string }>(null);
  const [confirmDelete, setConfirmDelete] = useState<SavedViewRecord | null>(null);
  const [sharing, setSharing] = useState<SavedViewRecord | null>(null);
  const [deleteReach, setDeleteReach] = useState<number | null>(null);
  const guard = useFieldGuard<'name'>();

  const active = views.find((v) => v.id === activeId) ?? null;
  useEffect(() => { onActiveChange?.(active); }, [active, onActiveChange]);

  useEffect(() => {
    let alive = true;
    setLoading(true);
    SavedViews.list(entity)
      .then((r) => {
        if (!alive) return;
        const items = (r as { items: SavedViewRecord[] }).items ?? [];
        setViews(items);
        const dflt = items.find((v) => v.is_default);
        if (dflt && !deepLinked) {
          setActiveId(dflt.id);
          onApply(dflt.payload);
        }
      })
      .catch(() => { })
      .finally(() => { if (alive) setLoading(false); });
    return () => { alive = false; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [entity]);

  const modified = useMemo(
    () => (active ? !samePayload(active.payload, currentPayload()) : false),
    [active, currentPayload],
  );

  const apply = (v: SavedViewRecord) => {
    setActiveId(v.id);
    onApply(v.payload);
  };

  const showAll = () => {
    setActiveId(null);
    onClear();
  };

  const refresh = async () => {
    const r = await SavedViews.list(entity);
    setViews((r as { items: SavedViewRecord[] }).items ?? []);
  };

  const saveActive = async () => {
    if (!active) return;
    setSaving(true);
    try {
      await SavedViews.update(active.id, { payload: currentPayload() });
      await refresh();
      toast.success(`Saved “${active.name}”`);
    } catch (e) {
      toast.error(formatApiError(e, 'Could not save the view'));
    } finally {
      setSaving(false);
    }
  };

  const submitName = async () => {
    if (!nameDialog) return;
    if (submitting.current) return;
    const name = nameDialog.value.trim();
    if (!name) return guard.block('name', 'Give the view a name.');
    guard.clear();
    submitting.current = true;
    setSaving(true);
    try {
      if (nameDialog.mode === 'rename' && active) {
        await SavedViews.update(active.id, { name });
        toast.success(`Renamed to “${name}”`);
      } else {
        const created = await SavedViews.save({
          entity, name, payload: currentPayload(),
        }) as SavedViewRecord;
        setActiveId(created.id);
        toast.success(`Saved “${name}”`);
      }
      await refresh();
      setNameDialog(null);
    } catch (e) {
      guard.block('name', formatApiError(e, 'Could not save the view'));
    } finally {
      submitting.current = false;
      setSaving(false);
    }
  };

  const makeDefault = async (v: SavedViewRecord) => {
    try {
      if (v.is_mine === false) {
        await SavedViews.setMyDefault(v.id, !v.is_default);
      } else {
        await SavedViews.update(v.id, { is_default: !v.is_default });
      }
      await refresh();
      toast.success(
        v.is_default ? `“${v.name}” is no longer your default` : `“${v.name}” is now your default`,
      );
    } catch (e) {
      toast.error(formatApiError(e, 'Could not change the default'));
    }
  };

  const duplicateActive = async (v: SavedViewRecord) => {
    try {
      const copy = await SavedViews.duplicate(v.id);
      await refresh();
      apply(copy);
      toast.success(`Copied to your views as “${copy.name}”`);
    } catch (e) {
      toast.error(formatApiError(e, 'Could not copy that view'));
    }
  };

  const hideActive = async (v: SavedViewRecord) => {
    try {
      await SavedViews.hide(v.id, true);
      if (activeId === v.id) showAll();
      await refresh();
      toast.success(`“${v.name}” removed from your list`);
    } catch (e) {
      toast.error(formatApiError(e, 'Could not remove that view'));
    }
  };

  const askToDelete = (v: SavedViewRecord) => {
    setDeleteReach(null);
    setConfirmDelete(v);
    if (v.visibility && v.visibility !== 'private') {
      SavedViews.shareCount(v.id)
        .then((r) => setDeleteReach(r.count))
        .catch(() => setDeleteReach(null));
    }
  };

  const doDelete = async () => {
    const v = confirmDelete;
    if (!v) return;
    try {
      await SavedViews.remove(v.id);
      if (activeId === v.id) showAll();
      await refresh();
      toast.success(`Deleted “${v.name}”`);
    } catch (e) {
      toast.error(formatApiError(e, 'Could not delete the view'));
    } finally {
      setConfirmDelete(null);
    }
  };

  const shared = views.filter((v) => v.is_mine === false);
  const label = active ? active.name : `All ${noun}`;

  return (
    <>
      <DropdownMenu>
        <DropdownMenuTrigger asChild>
          <button
            type="button"
            data-testid="saved-view-trigger"
            className={cn(
              'inline-flex h-9 max-w-[16rem] items-center gap-1.5 rounded-lg border',
              'border-border bg-background px-2.5 text-sm font-medium',
              'hover:bg-accent',
            )}
            title={modified ? `${label} — with unsaved changes` : label}
          >
            <ListFilter className="h-3.5 w-3.5 shrink-0 text-muted-foreground" />
            <span className="truncate">{label}</span>
            {modified && (
              <span data-testid="saved-view-modified" className="shrink-0 text-xs text-primary">
                · modified
              </span>
            )}
            {loading
              ? <Loader2 className="h-3.5 w-3.5 shrink-0 animate-spin text-muted-foreground" />
              : <ChevronDown className="h-3.5 w-3.5 shrink-0 text-muted-foreground" />}
          </button>
        </DropdownMenuTrigger>

        <DropdownMenuContent
          align="start"
          sideOffset={6}
          collisionPadding={12}
          className="w-64 overflow-y-auto"
          style={dropdownMaxHeight()}
        >
          <DropdownMenuLabel className="text-xs font-normal text-muted-foreground">
            My views
          </DropdownMenuLabel>
          <DropdownMenuItem onClick={showAll}>
            <span className="flex-1">All {noun}</span>
            {!active && <Check className="h-3.5 w-3.5" />}
          </DropdownMenuItem>
          {views.filter((v) => v.is_mine !== false).map((v) => (
            <DropdownMenuItem key={v.id} onClick={() => apply(v)}>
              <span className="flex-1 truncate">{v.name}</span>
              {v.visibility && v.visibility !== 'private' && (
                <Share2
                  className="mr-1 h-3 w-3 text-muted-foreground"
                  aria-label={v.visibility === 'org' ? 'Shared with everyone' : 'Shared'}
                />
              )}
              {v.is_default && (
                <Pin className="mr-1 h-3 w-3 text-muted-foreground" aria-label="Default" />
              )}
              {v.id === activeId && <Check className="h-3.5 w-3.5" />}
            </DropdownMenuItem>
          ))}
          {views.length === 0 && !loading && (
            <p className="px-2 py-1.5 text-xs text-muted-foreground">
              No saved views yet. Filter the list, then save it here.
            </p>
          )}

          {shared.length > 0 && (
            <>
              <DropdownMenuSeparator />
              <DropdownMenuLabel className="text-xs font-normal text-muted-foreground">
                Shared with me
              </DropdownMenuLabel>
              {shared.map((v) => (
                <DropdownMenuItem key={v.id} onClick={() => apply(v)}>
                  <span className="flex min-w-0 flex-1 flex-col">
                    <span className="truncate">{v.name}</span>
                    {v.owner_name && (
                      <span className="truncate text-[11px] text-muted-foreground">
                        shared by {v.owner_name}
                      </span>
                    )}
                  </span>
                  {v.is_default && (
                    <Pin className="mr-1 h-3 w-3 text-muted-foreground" aria-label="Default" />
                  )}
                  {v.id === activeId && <Check className="h-3.5 w-3.5" />}
                </DropdownMenuItem>
              ))}
            </>
          )}

          <DropdownMenuSeparator />
          {active && active.is_mine !== false && (
            <DropdownMenuItem onClick={saveActive} disabled={saving}>
              <Save className="mr-2 h-3.5 w-3.5" /> Save changes
            </DropdownMenuItem>
          )}
          <DropdownMenuItem
            onClick={() => setNameDialog({ mode: 'save-as', value: '' })}
          >
            <Plus className="mr-2 h-3.5 w-3.5" /> Save as new view…
          </DropdownMenuItem>
          {active && active.is_mine === false && (
            <>
              <DropdownMenuItem onClick={() => makeDefault(active)}>
                <Pin className="mr-2 h-3.5 w-3.5" />
                {active.is_default ? 'Remove as my default' : 'Set as my default'}
              </DropdownMenuItem>
              <DropdownMenuItem onClick={() => void duplicateActive(active)}>
                <Copy className="mr-2 h-3.5 w-3.5" /> Duplicate to my views
              </DropdownMenuItem>
              <DropdownMenuItem onClick={() => void hideActive(active)}>
                <EyeOff className="mr-2 h-3.5 w-3.5" /> Remove from my list
              </DropdownMenuItem>
            </>
          )}
          {active && active.is_mine !== false && (
            <>
              <DropdownMenuItem onClick={() => setSharing(active)}>
                <Share2 className="mr-2 h-3.5 w-3.5" />
                {active.visibility && active.visibility !== 'private'
                  ? 'Manage sharing…' : 'Share…'}
              </DropdownMenuItem>
              <DropdownMenuItem
                onClick={() => setNameDialog({ mode: 'rename', value: active.name })}
              >
                <Pencil className="mr-2 h-3.5 w-3.5" /> Rename…
              </DropdownMenuItem>
              <DropdownMenuItem onClick={() => makeDefault(active)}>
                <Pin className="mr-2 h-3.5 w-3.5" />
                {active.is_default ? 'Remove as default' : 'Set as my default'}
              </DropdownMenuItem>
              <DropdownMenuItem
                onClick={() => askToDelete(active)}
                className="text-destructive focus:text-destructive"
              >
                <Trash2 className="mr-2 h-3.5 w-3.5" /> Delete view…
              </DropdownMenuItem>
            </>
          )}
        </DropdownMenuContent>
      </DropdownMenu>

      <Dialog open={!!nameDialog} onOpenChange={(o) => { if (!o) setNameDialog(null); }}>
        <DialogContent className="sm:max-w-md">
          <DialogHeader>
            <DialogTitle>
              {nameDialog?.mode === 'rename' ? 'Rename view' : 'Save this view'}
            </DialogTitle>
            <DialogDescription>
              {nameDialog?.mode === 'rename'
                ? 'Only the name changes — the saved filters and columns stay as they are.'
                : 'Saves the current filters, sort and column layout. Only you can see your views.'}
            </DialogDescription>
          </DialogHeader>
          <div>
            <label className="mb-1 block text-xs font-medium text-muted-foreground">
              View name
            </label>
            <input
              value={nameDialog?.value ?? ''}
              onChange={(e) =>
                setNameDialog((d) => (d ? { ...d, value: e.target.value } : d))}
              onKeyDown={(e) => { if (e.key === 'Enter') void submitName(); }}
              placeholder="e.g. My commit review"
              autoFocus
              data-testid="saved-view-name"
              {...guard.mark('name')}
              className={cn(
                'w-full rounded-lg border border-border bg-background px-3 py-2 text-sm outline-none focus:border-primary',
                guard.bad('name'),
              )}
            />
            <FieldError guard={guard} field="name" />
          </div>
          <DialogFooter>
            <button
              type="button"
              onClick={() => setNameDialog(null)}
              className="rounded-lg border border-border px-4 py-2 text-sm font-medium hover:bg-accent"
            >
              Cancel
            </button>
            <button
              type="button"
              onClick={() => void submitName()}
              disabled={saving}
              data-testid="saved-view-save"
              className="inline-flex items-center gap-1.5 rounded-lg bg-primary px-4 py-2 text-sm font-medium text-primary-foreground disabled:opacity-50"
            >
              {saving && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
              {nameDialog?.mode === 'rename' ? 'Rename' : 'Save view'}
            </button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      <ConfirmActionDialog
        open={!!confirmDelete}
        onClose={() => { setConfirmDelete(null); setDeleteReach(null); }}
        title={`Delete “${confirmDelete?.name ?? ''}”?`}
        message={
          <span>
            This removes the saved view. The records themselves are untouched.
            {deleteReach === -1 && (
              <strong className="mt-2 block text-destructive">
                Everyone in your organisation can see this view. Deleting it
                removes it for all of them.
              </strong>
            )}
            {deleteReach !== null && deleteReach > 0 && (
              <strong className="mt-2 block text-destructive">
                Shared with {deleteReach}{' '}
                {deleteReach === 1 ? 'person' : 'people'} — deleting it removes
                it from their list too.
              </strong>
            )}
          </span>
        }
        confirmLabel="Delete view"
        tone="danger"
        onConfirm={doDelete}
      />

      {sharing && (
        <ShareViewDialog
          open
          viewId={sharing.id}
          viewName={sharing.name}
          initialVisibility={sharing.visibility ?? 'private'}
          onClose={() => setSharing(null)}
          onShared={() => { void refresh(); }}
        />
      )}
    </>
  );
};

export default SavedViewPicker;
