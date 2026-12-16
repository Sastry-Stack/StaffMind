/**
 * TodayRail — the personalized cockpit rail: the user's pinned widgets, in
 * their order, each a REAL surface from the widget registry. The ONE shared
 * Week/Month/Quarter/Year selector + Customize sit BESIDE the "Your workspace"
 * headline (user-requested); when the rail narrows they wrap gracefully under
 * the headline, above the tiles. min-h-9 mirrors the queue's filter-chip row
 * so the columns stay level when the header is one line. Widgets render
 * full-width and their tiles auto-pack by available width. Self-hides while
 * loading.
 */
import { useState } from 'react';
import { Settings2 } from 'lucide-react';

import { Today, type KpiRange } from '@/lib/api/endpoints';
import { useRemoteData } from '@/lib/api/useRemoteData';
import { WIDGET_REGISTRY } from '@/components/today/widgets/registry';
import { CustomizeTodaySheet } from '@/components/today/CustomizeTodaySheet';
import { KpiPeriodSelect } from '@/components/kpi/KpiPeriodSelect';

export function TodayRail() {
  const state = useRemoteData(['today', 'layout'], Today.layout);
  const [customizing, setCustomizing] = useState(false);
  // The rail's ONE timeline — drives every period-aware widget below.
  const [range, setRange] = useState<KpiRange>({ period: 'quarter' });
  if (state.status !== 'ok') return null;

  const { widgets } = state.data;
  const visible = widgets.filter((w) => w.visible && WIDGET_REGISTRY[w.key]);

  /** A widget dismissing itself is the SAME act as un-ticking it in Customize —
   *  persist it there so the toggle can bring it back. Anything else leaves a
   *  card hidden by a switch the user can't find. */
  const hide = async (key: string) => {
    try {
      await Today.saveLayout(
        widgets.map((w) => ({ key: w.key, visible: w.key === key ? false : w.visible })),
      );
    } finally {
      state.retry();
    }
  };

  return (
    <div className="space-y-4" data-testid="today-rail">
      {/* Headline + controls: one row when it fits (level with the queue's
          chip row); the controls wrap UNDER the headline, above the tiles,
          when the rail narrows (user-requested behaviour). */}
      <div className="flex min-h-9 flex-wrap content-center items-center justify-between gap-x-2 gap-y-2">
        {/* Short headline ("Workspace", not "Your workspace") so the whole row
            fits one line on typical laptop widths — keeping the tiles level
            with the queue; it still wraps gracefully below that. */}
        <h2 className="shrink-0 text-xs font-semibold uppercase tracking-wide text-muted-foreground">Workspace</h2>
        {/* The controls group can wrap INTERNALLY too (Customize under the
            tabs) so it never overflows a narrow rail. */}
        <div className="flex min-w-0 flex-wrap items-center justify-end gap-x-3 gap-y-1.5">
          <KpiPeriodSelect value={range} onChange={setRange} />
          <button
            onClick={() => setCustomizing(true)}
            className="inline-flex items-center gap-1 text-xs font-medium text-muted-foreground hover:text-foreground"
          >
            <Settings2 className="h-3.5 w-3.5" /> Customize
          </button>
        </div>
      </div>

      {visible.length > 0 ? (
        // Full-width widgets stacked; tiles inside each pack by available width
        // (columns="auto"), so the rail reads as one coherent board.
        <div className="space-y-5">
          {visible.map((w) => {
            const entry = WIDGET_REGISTRY[w.key];
            return (
              // A named landmark per block, so the rail is navigable by
              // assistive tech as sections rather than one long soup of tiles.
              //
              // has-[…:empty]:hidden — several widgets self-hide honestly (the
              // KPI strips render nothing for a role with no tiles; the Day-0
              // card renders nothing once setup is complete). Without this the
              // heading would sit alone over empty space, which is worse than
              // the anonymous deck it replaced. The whole section drops when
              // the widget produced no DOM.
              <section
                key={w.key}
                aria-label={w.title}
                className="has-[>[data-widget]:empty]:hidden"
              >
                {/* Only widgets that don't already show a title get one here —
                    otherwise "My tasks" would render twice. Title + the
                    catalog's own one-liner: a deck of numbers is unreadable
                    when you can't tell WHICH numbers you're looking at. */}
                {!entry.ownsHeader && (
                  <div className="mb-2 flex flex-wrap items-baseline gap-x-2 gap-y-0.5">
                    <h3 className="shrink-0 text-sm font-semibold text-foreground">{w.title}</h3>
                    {w.description && (
                      <p className="min-w-0 flex-1 truncate text-xs text-muted-foreground" title={w.description}>
                        {w.description}
                      </p>
                    )}
                  </div>
                )}
                <div data-widget>{entry.render({ range, onHide: () => hide(w.key) })}</div>
              </section>
            );
          })}
        </div>
      ) : (
        <p className="rounded-lg border border-dashed border-border p-4 text-center text-xs text-muted-foreground">
          No widgets pinned.{' '}
          <button className="font-medium text-primary hover:underline" onClick={() => setCustomizing(true)}>
            Add some
          </button>
          .
        </p>
      )}

      <CustomizeTodaySheet
        open={customizing}
        onOpenChange={setCustomizing}
        widgets={widgets}
        onSaved={() => { setCustomizing(false); state.retry(); }}
      />
    </div>
  );
}

export default TodayRail;
