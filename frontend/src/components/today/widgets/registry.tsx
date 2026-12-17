import type { ReactNode } from 'react';

import type { KpiRange } from '@/lib/api/endpoints';
import { TodayKpiStrip } from '@/components/today/TodayKpiStrip';
import { EntityKpiStrip } from '@/components/kpi/EntityKpiStrip';
import { MyTasksPanel } from '@/components/tasks/MyTasksPanel';
import { Day0Checklist } from '@/components/onboarding/Day0Checklist';

export type WidgetContext = {
  range: KpiRange;
  onHide: () => void;
};

export type WidgetEntry = {
  render: (ctx: WidgetContext) => ReactNode;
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
