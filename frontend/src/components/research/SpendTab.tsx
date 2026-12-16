/**
 * Spend: what company research cost over the last 30 days, three cuts of the
 * one ledger — by company (a person's cost counts toward their company), by
 * agent, by service. Leadership only: the page offers this tab only to
 * RESEARCH_SPEND_ROLES, and the server refuses anyone else with a reason.
 * Every cut is paged by the server; Export downloads the whole cut through the
 * one ExportMenu (audited server-side).
 */
import { useCallback, useState } from 'react';

import { EntityGrid } from '@/components/enterprise/EntityGrid';
import type { Column } from '@/components/enterprise/DataTable';
import { ExportMenu } from '@/components/shared/ExportMenu';
import { Research, type SpendCut, type SpendRow } from '@/lib/api/endpoints';
import { cn } from '@/lib/utils';

import { SERVICE_LABELS, agentLabel, money } from './format';

export const SPEND_DAYS = 30;
export const SPEND_PAGE_SIZE = 20;

const CUTS: { value: SpendCut; label: string }[] = [
  { value: 'company', label: 'By company' },
  { value: 'agent', label: 'By agent' },
  { value: 'service', label: 'By service' },
];

const serviceName = (s: string) => SERVICE_LABELS[s] ?? s;

const total: Column<SpendRow> = {
  key: 'total', header: 'Total', align: 'right',
  cell: (r) => <span className="font-medium tabular-nums">{money(r.total)}</span>,
};

const COLUMNS: Record<SpendCut, Column<SpendRow>[]> = {
  company: [
    {
      key: 'name', header: 'Company',
      cell: (r) => (
        <span className="font-medium text-foreground">
          {r.name}
          {r.in_staffmind === false && (
            <span className="block text-xs font-normal text-muted-foreground">Not in our records</span>
          )}
        </span>
      ),
    },
    {
      key: 'by_service', header: 'By service',
      cell: (r) => (
        <span className="text-sm text-muted-foreground">
          {Object.entries(r.by_service ?? {})
            .map(([s, amount]) => `${serviceName(s)} ${money(amount)}`)
            .join(' · ')}
        </span>
      ),
    },
    total,
  ],
  agent: [
    { key: 'agent', header: 'Agent', cell: (r) => <span className="font-medium">{agentLabel(r.agent ?? '')}</span> },
    total,
  ],
  service: [
    { key: 'service', header: 'Service', cell: (r) => <span className="font-medium">{serviceName(r.service ?? '')}</span> },
    total,
  ],
};

const rowKey = (cut: SpendCut) => (r: SpendRow) =>
  cut === 'company' ? (r.subject_id ?? `removed:${r.name}`) : (cut === 'agent' ? r.agent ?? '' : r.service ?? '');

export const SpendTab = () => {
  const [cut, setCut] = useState<SpendCut>('company');
  const fetchPage = useCallback(async ({ page, pageSize }: { page: number; pageSize: number }) => {
    const res = await Research.spend({ cut, days: SPEND_DAYS, page, page_size: pageSize });
    return { rows: res.rows, total: res.total };
  }, [cut]);

  return (
    <section className="flex flex-col gap-3">
      <div className="flex flex-wrap items-start gap-3">
        <div className="min-w-0 flex-1">
          <h2 className="text-sm font-semibold text-foreground">Spend, last {SPEND_DAYS} days</h2>
          <p className="text-xs text-muted-foreground">
            Every piece of research records the agent that produced it and the service it used, so
            its cost is attributed to a company, and through it to a lead or deal; a company's share
            counts toward cost of acquisition. Three cuts of the same ledger.
          </p>
        </div>
        <ExportMenu
          dataset="research-spend"
          params={{ cut, days: SPEND_DAYS }}
          formats={['csv', 'xlsx', 'pdf']}
          noun="spend rows"
        />
      </div>
      <div className="flex flex-wrap gap-1.5" role="group" aria-label="Cut">
        {CUTS.map((c) => (
          <button
            key={c.value}
            type="button"
            aria-pressed={cut === c.value}
            onClick={() => setCut(c.value)}
            className={cn(
              'rounded-full border px-2.5 py-0.5 text-xs font-medium',
              cut === c.value
                ? 'border-primary bg-primary/10 text-primary'
                : 'border-border text-muted-foreground hover:bg-accent',
            )}
          >
            {c.label}
          </button>
        ))}
      </div>
      <EntityGrid<SpendRow>
        key={cut}
        queryKey={['research-spend', cut]}
        fetchPage={fetchPage}
        columns={COLUMNS[cut]}
        rowKey={rowKey(cut)}
        defaultSort={{ key: 'total', order: 'desc' }}
        pageSize={SPEND_PAGE_SIZE}
        searchable={false}
        countLabel={cut === 'company' ? 'companies' : cut === 'agent' ? 'agents' : 'services'}
        emptyTitle="Nothing spent yet"
        emptyMessage={`No research cost anything in the last ${SPEND_DAYS} days.`}
      />
    </section>
  );
};

export default SpendTab;
