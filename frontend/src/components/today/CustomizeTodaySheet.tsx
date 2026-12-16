/**
 * CustomizeTodaySheet — reorder, resize, show and hide the blocks of a Today
 * board. Drag to reorder (framer-motion Reorder), toggle to show/hide, pick a
 * width; Save persists per-user per-division via PUT /today/layout.
 *
 * ONE sheet for BOTH boards (rule 12) — the Services cockpit rail and the
 * Talent Solutions dashboard. It knows nothing about either: the server sends
 * the blocks, their descriptions and the widths each one may take, and this
 * renders what it is given. That is what lets a new block on either side
 * appear here with no change at all.
 *
 * WIDTH IS OFFERED, NOT ASSUMED. `spans` comes from the server and is the list
 * of widths a block actually READS well at — a four-column table in a
 * one-third column is a feature doing damage. A block with one entry is not
 * resizable and renders no control, rather than a chooser with one choice.
 */
import { useEffect, useState } from 'react';
import { Reorder } from 'framer-motion';
import { GripVertical, Loader2 } from 'lucide-react';

import { Today, type TodaySpan, type TodayWidget } from '@/lib/api/endpoints';
import { formatApiError } from '@/lib/api/formatError';
import { Sheet, SheetContent, SheetHeader, SheetTitle, SheetDescription } from '@/components/ui/sheet';
import { Switch } from '@/components/ui/switch';
import { Button } from '@/components/ui/button';
import { cn } from '@/lib/utils';

/** Widths, said the way a person would describe a column, not as a fraction
 *  of a grid they cannot see. */
const SPAN_LABEL: Record<TodaySpan, string> = {
  third: 'Narrow',
  two_thirds: 'Wide',
  full: 'Full',
};

export function CustomizeTodaySheet({
  open,
  onOpenChange,
  widgets,
  onSaved,
}: {
  open: boolean;
  onOpenChange: (v: boolean) => void;
  widgets: TodayWidget[];
  onSaved: () => void;
}) {
  const [items, setItems] = useState<TodayWidget[]>(widgets);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  // Reset the working copy whenever the sheet (re)opens with fresh server data.
  useEffect(() => { if (open) { setItems(widgets); setError(null); } }, [open, widgets]);

  const toggle = (key: string, visible: boolean) =>
    setItems((prev) => prev.map((w) => (w.key === key ? { ...w, visible } : w)));

  const resize = (key: string, span: TodaySpan) =>
    setItems((prev) => prev.map((w) => (w.key === key ? { ...w, span } : w)));

  const save = async () => {
    setSaving(true);
    setError(null);
    try {
      await Today.saveLayout(items.map((w) => ({ key: w.key, visible: w.visible, span: w.span })));
      onSaved();
    } catch (e) {
      setError(formatApiError(e, 'Could not save your layout'));
    } finally {
      setSaving(false);
    }
  };

  return (
    <Sheet open={open} onOpenChange={onOpenChange}>
      <SheetContent side="right" className="flex w-full flex-col sm:max-w-md">
        <SheetHeader>
          <SheetTitle>Customize Today</SheetTitle>
          <SheetDescription>
            Drag to reorder, toggle to show or hide. Your layout is saved to your account.
          </SheetDescription>
        </SheetHeader>

        <div className="min-h-0 flex-1 overflow-y-auto py-2">
          <Reorder.Group axis="y" values={items} onReorder={setItems} className="space-y-2">
            {items.map((w) => (
              <Reorder.Item
                key={w.key}
                value={w}
                className="flex items-center gap-3 rounded-lg border border-border bg-card p-3"
              >
                <GripVertical className="h-4 w-4 shrink-0 cursor-grab text-muted-foreground active:cursor-grabbing" />
                <div className="min-w-0 flex-1">
                  <div className={`text-sm font-medium ${w.visible ? '' : 'text-muted-foreground'}`}>{w.title}</div>
                  <div className="text-xs text-muted-foreground">{w.description}</div>
                  {/* Only when there is a choice to make. A hidden block still
                      shows its width: the setting is what it will come back
                      at, and clearing it on hide would lose the arrangement
                      every time somebody tried the board without a block. */}
                  {(w.spans?.length ?? 0) > 1 && (
                    <div role="group" aria-label={`Width of ${w.title}`} className="mt-2 flex gap-1">
                      {w.spans.map((s) => (
                        <button
                          key={s}
                          type="button"
                          onClick={() => resize(w.key, s)}
                          aria-pressed={w.span === s}
                          title={`${SPAN_LABEL[s]} width`}
                          className={cn(
                            'rounded border px-2 py-0.5 text-xs font-medium transition-colors',
                            w.span === s
                              ? 'border-primary bg-primary/10 text-primary'
                              : 'border-border text-muted-foreground hover:bg-accent',
                          )}
                        >
                          {SPAN_LABEL[s]}
                        </button>
                      ))}
                    </div>
                  )}
                </div>
                <Switch checked={w.visible} onCheckedChange={(v) => toggle(w.key, v)} aria-label={`Show ${w.title}`} />
              </Reorder.Item>
            ))}
          </Reorder.Group>
        </div>

        {error && <p className="px-1 pb-1 text-xs text-destructive" role="alert">{error}</p>}
        <div className="flex justify-end gap-2 border-t border-border pt-3">
          <Button variant="outline" onClick={() => onOpenChange(false)} disabled={saving}>Cancel</Button>
          <Button onClick={() => void save()} disabled={saving}>
            {saving ? <Loader2 className="mr-1.5 h-4 w-4 animate-spin" /> : null} Save
          </Button>
        </div>
      </SheetContent>
    </Sheet>
  );
}

export default CustomizeTodaySheet;
