/**
 * Today widget registry — maps a server catalog key to a REAL surface (rule 3/
 * 12: every widget is an existing component, never a fake tile). Widgets render
 * full-width in the cockpit rail with tiles that AUTO-PACK by available width
 * (2-up on a laptop, more on wide screens), all driven by the rail's ONE shared
 * timeline selector (passed as ctx.period — no per-widget selectors).
 *
 * `ownsHeader` says whether the component already renders its own visible
 * title. MyTasksPanel and the Day-0 checklist do; the KPI strips do not (they
 * are designed to sit under a page heading), which is why the rail used to
 * stack three anonymous decks of tiles — you could see "My tasks" but nothing
 * told you the block above it was Revenue KPIs or the one below it the Lead
 * funnel. The rail supplies the heading for everything that lacks one, from
 * the server catalog's own title/description, so a widget never needs a second
 * hand-written name.
 *
 * Keys MUST match TodayLayoutService.CATALOG on the backend.
 */
import type { ReactNode } from 'react';

import type { KpiRange } from '@/lib/api/endpoints';
import { TodayKpiStrip } from '@/components/today/TodayKpiStrip';
import { EntityKpiStrip } from '@/components/kpi/EntityKpiStrip';
import { MyTasksPanel } from '@/components/tasks/MyTasksPanel';
import { Day0Checklist } from '@/components/onboarding/Day0Checklist';

export type WidgetContext = {
  range: KpiRange;
  /** Hide THIS widget for good — the host persists it to the saved layout, so
   *  the Customize toggle is the one place visibility lives. */
  onHide: () => void;
};

export type WidgetEntry = {
  render: (ctx: WidgetContext) => ReactNode;
  /** True when the component already shows its own visible title. */
  ownsHeader?: boolean;
};

export const WIDGET_REGISTRY: Record<string, WidgetEntry> = {
  revenue_kpis: {
    render: (ctx) => <TodayKpiStrip columns="auto" range={ctx.range} />,
  },
  my_tasks: {
    render: () => <MyTasksPanel />,
    ownsHeader: true,
  },
  opportunity_funnel: {
    render: (ctx) => (
      <EntityKpiStrip entity="opportunities" variant="full" columns="auto" range={ctx.range} />
    ),
  },
  lead_funnel: {
    render: (ctx) => (
      <EntityKpiStrip entity="leads" variant="full" columns="auto" range={ctx.range} />
    ),
  },
  day0_setup: {
    render: (ctx) => <Day0Checklist onDismiss={ctx.onHide} />,
    ownsHeader: true,
  },
};
