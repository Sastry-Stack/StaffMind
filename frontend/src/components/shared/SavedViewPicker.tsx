/**
 * SavedViewPicker — the "what am I looking at" control for a list grid.
 *
 * Modelled on the Dynamics 365 personal view selector: the leftmost control on
 * the grid, showing the current view's name, with save/rename/default/delete
 * behind it. Views are PERSONAL — a user only ever sees their own (enforced
 * server-side, see src/services/saved_view_service.py).
 *
 * Three behaviours that are the whole point, and are easy to leave out:
 *
 *  - The MODIFIED marker. Once a view is applied the user changes filters
 *    freely, and without a marker there is no way to tell "my saved view" from
 *    "my saved view plus three changes I have not kept". The marker is what
 *    makes Save mean something.
 *
 *  - Save overwrites the same name, Save as makes a new one. Both hit one
 *    endpoint (the server upserts on name), so the two menu items differ only in
 *    whether the name box is pre-filled — no second code path to keep in step.
 *
 *  - Applying a view NEVER touches the URL. Drill-through params
 *    (?account_id, ?close_date_from…) reach the grid as `externalFacets` and win
 *    over its own state by design; a view that rewrote the URL would break that
 *    ordering and hijack links from Today and the dashboards.
 *
 * Refusals go through the ONE mechanism (rule 12): `useFieldGuard` +
 * `<FieldError>`, and the Save button is never disabled for an empty name — it
 * lets the click land and answers it.
 */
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
  /** Grid key — one of the server's SAVED_VIEW_ENTITIES. */
  entity: string;
  /** The grid's live state, for Save and for the modified marker. */
  currentPayload: () => SavedViewPayload;
  /** Push a saved view's state into the grid. */
  onApply: (payload: SavedViewPayload) => void;
  /** Reset the grid to its own defaults (the "All records" pseudo-view). */
  onClear: () => void;
  /** The applied view, so the grid can word its EMPTY state honestly: a
   *  shared view returning nothing usually means the reader's own access
   *  excludes it, and a blank table reads as a bug. */
  onActiveChange?: (view: SavedViewRecord | null) => void;
  /** Plural noun for the "All …" entry, e.g. "opportunities". */
  noun?: string;
  /** True while the URL carries a drill-through, which suppresses auto-applying
   *  the default view — the link the user followed must win. */
  deepLinked?: boolean;
}

/** Field-by-field compare of what a view holds. Used only for the modified
 *  marker, so order-insensitivity matters: reordering columns back to where they
 *  were should read as unmodified. */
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
    // Hidden columns are a SET (no meaningful order); the order list is a LIST.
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
  /** Double-submit guard. `saving` drives the SPINNER, but it cannot
   *  prevent a second call: setState is async, so a held Enter key (which
   *  auto-repeats about every 30ms) re-enters `submitName` before the
   *  disabled button has re-rendered. On 2026-11-18 that put three POSTs
   *  on the wire 32ms apart and one came back a 500. A ref flips
   *  synchronously, which is the only thing fast enough. */
  const submitting = useRef(false);

  const [nameDialog, setNameDialog] = useState<null | { mode: 'save-as' | 'rename'; value: string }>(null);
  const [confirmDelete, setConfirmDelete] = useState<SavedViewRecord | null>(null);
  const [sharing, setSharing] = useState<SavedViewRecord | null>(null);
  /** How many people hold the view being deleted. -1 = the whole org,
   *  null = not asked yet. */
  const [deleteReach, setDeleteReach] = useState<number | null>(null);
  const guard = useFieldGuard<'name'>();

  const active = views.find((v) => v.id === activeId) ?? null;
  // An effect, not a call inside `apply`: the active view also changes
  // when a default auto-applies on arrival and when a refresh re-reads
  // the list, and the grid needs the truth in all three cases.
  useEffect(() => { onActiveChange?.(active); }, [active, onActiveChange]);

  // Load once per grid. A failure is NOT fatal: the grid must keep working with
  // no views, so the control simply offers "All <noun>" and says nothing.
  useEffect(() => {
    let alive = true;
    setLoading(true);
    SavedViews.list(entity)
      .then((r) => {
        if (!alive) return;
        const items = (r as { items: SavedViewRecord[] }).items ?? [];
        setViews(items);
        // Auto-apply the default ONLY on a clean arrival. A drill-through link
        // promised a specific set of rows and must not be overridden by a
        // preference the user set for a different purpose.
        const dflt = items.find((v) => v.is_default);
        if (dflt && !deepLinked) {
          setActiveId(dflt.id);
          onApply(dflt.payload);
        }
      })
      .catch(() => { /* no views is a valid state; the grid is unaffected */ })
      .finally(() => { if (alive) setLoading(false); });
    return () => { alive = false; };
    // Intentionally keyed on the grid only: re-running on every render of a new
    // `onApply` closure would re-apply the default while the user is working.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [entity]);

  const modified = useMemo(
    () => (active ? !samePayload(active.payload, currentPayload()) : false),
    // currentPayload reads live state, so this recomputes on each render by
    // design — it is a cheap field compare, not a query.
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

  /** Overwrite the active view in place. */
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

  /** Create a new view, or rename the active one — one dialog, two modes. */
  const submitName = async () => {
    if (!nameDialog) return;
    if (submitting.current) return;  // see `submitting` — set before any await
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
      // A duplicate name comes back as a named 422 — surface it ON the field,
      // which is the one thing the user can act on.
      guard.block('name', formatApiError(e, 'Could not save the view'));
    } finally {
      submitting.current = false;
      setSaving(false);
    }
  };

  const makeDefault = async (v: SavedViewRecord) => {
    try {
      // A shared view's default is MINE, and lives in my own preference row —
      // PATCHing the view would try to change the owner's flag and 404.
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

  /** Ask how far a view reaches BEFORE offering to delete it. Deleting one
   *  shared with four colleagues takes it out of four lists — right behaviour,
   *  wrong surprise. */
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
            {/* Without this a user cannot tell a saved view from a saved view
                plus changes they have not kept. */}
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

        {/* Height-capped and collision-aware. Sharing gave this menu a
            second group and two more actions, and on a short window the list
            ran off the bottom of the screen with nothing to say so. The cap
            makes it scroll INSIDE the menu instead — the same fix
            `popoverFit.ts` documents for every grid popover, now covering the
            one primitive it had not reached. */}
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
          {/* `is_mine` is undefined on any response older than the sharing
              work, which reads as mine — the safe default, since a view with
              no owner stated is one you saved. */}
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

          {/* Shared views are a SEPARATE group, not mixed in: two views called
              "Q3 Commit" - yours and one somebody sent you - have to be
              tellable apart, and the actions available on them differ. */}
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
          {/* `is_mine !== false` and not merely `active`: re-saving writes the
              CURRENT filters over the view's payload, which on somebody else's
              view the server refuses - so offering it produced a 404 the user
              could not explain. Caught by
              SavedViewPicker.sharing.test.tsx. */}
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
          {/* A view somebody else owns: use it, adopt it, copy it, hide it.
              No rename, no re-save, no delete - those stay with the owner, and
              the server refuses them regardless of what this menu offers. */}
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
            {/* In the HEADER, not loose in the body: Radix wires it to the
                dialog's aria-describedby, so a screen reader hears what this
                dialog will do before reaching the input. It warns when absent —
                the same convention ConfirmActionDialog already follows. */}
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
            {/* `disabled` only for work in flight — never for an empty name, or
                the refusal above could never fire (rule 12). */}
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
            {/* Say how far it reaches. Deleting a shared view takes it out of
                other people's lists too, which is correct behaviour and the
                wrong thing to discover afterwards. */}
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
