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
  const [range, setRange] = useState<KpiRange>({ period: 'quarter' });
  if (state.status !== 'ok') return null;

  const { widgets } = state.data;
  const visible = widgets.filter((w) => w.visible && WIDGET_REGISTRY[w.key]);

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
      <div className="flex min-h-9 flex-wrap content-center items-center justify-between gap-x-2 gap-y-2">
        <h2 className="shrink-0 text-xs font-semibold uppercase tracking-wide text-muted-foreground">Workspace</h2>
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
        <div className="space-y-5">
          {visible.map((w) => {
            const entry = WIDGET_REGISTRY[w.key];
            return (
              <section
                key={w.key}
                aria-label={w.title}
                className="has-[>[data-widget]:empty]:hidden"
              >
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
