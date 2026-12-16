/**
 * Agent Ops · Activity — the live feed of individual agent runs.
 *
 * Real AgentDecision rows over the selected window (the sample's "Requests"
 * table, but dynamic). Filter by agent + HITL status; server-paginated.
 * Never shows confidence (H-3 / F-15).
 */
import { useState } from 'react';
import { useSearchParams } from 'react-router-dom';
import { Link } from 'react-router-dom';
import { motion } from 'framer-motion';
import { timeAgo } from '@/lib/format';
import { useRemoteData } from '@/lib/api/useRemoteData';
import { RemoteBoundary } from '@/lib/api/RemoteBoundary';
import {
  Agents, type AgentActivityPage, type AgentRegistryRow,
} from '@/lib/api/endpoints';
import {
  AgentOpsHeader, agentVisual, fmtMs, fmtUsd, HITL_META,
} from './shared';
import { ActivityFilters, type ActivityFilterState } from './ActivityFilters';

const PAGE = 25;

const Activity = () => {
  // URL-backed so the whole filtered view is shareable, and so the Overview's
  // "See all runs" / "See cost per run" links can land the reader on the right
  // measure. `focus` is read once as the initial measure; after that the toggle
  // owns it, which is what "should not show the cost unless it's selected"
  // means — arriving from Runs must not lead with cost.
  const [params, setParams] = useSearchParams();
  const [page, setPage] = useState(0);

  // Multi-value filters are carried as comma-lists so a filtered view stays
  // shareable.
  //
  // Cost is ONE toggle rather than a Duration/Cost pair. Duration answers "how
  // long did this take", which is the basic operational question and belongs on
  // every row; cost is the occasional one. Offering both as equal choices made a
  // false pair, where one of them was always going to be on.
  //
  // `focus` from the Overview link seeds it: arriving from the Runs card must not
  // lead with cost, arriving from the Cost card must.
  const showCost = params.has('cost')
    ? params.get('cost') === '1'
    : params.get('focus') === 'cost';
  const statuses = (params.get('status') ?? '').split(',').filter(Boolean);
  const agentIds = (params.get('agent') ?? '').split(',').filter(Boolean);
  const dateFrom = params.get('from') ?? '';
  const dateTo = params.get('to') ?? '';
  const urlWindow = Number(params.get('window'));
  const windowDays = [1, 7, 15, 30, 90, 365].includes(urlWindow) ? urlWindow : 30;

  const filters: ActivityFilterState = {
    showCost, statuses, agentIds, windowDays, dateFrom, dateTo,
  };

  const setFilters = (next: Partial<ActivityFilterState>) => {
    const p = new URLSearchParams(params);
    const put = (key: string, v: string) => {
      if (v) p.set(key, v); else p.delete(key);
    };
    // An explicit `cost` supersedes `focus` once the reader touches the toggle —
    // the link only ever seeds the initial view.
    if (next.showCost !== undefined) { p.set('cost', next.showCost ? '1' : '0'); p.delete('focus'); }
    if (next.statuses !== undefined) put('status', next.statuses.join(','));
    if (next.agentIds !== undefined) put('agent', next.agentIds.join(','));
    if (next.dateFrom !== undefined) put('from', next.dateFrom);
    if (next.dateTo !== undefined) put('to', next.dateTo);
    if (next.windowDays !== undefined) put('window', String(next.windowDays));
    setParams(p, { replace: true });
    setPage(0);   // a narrower filter can have fewer pages than the current one
  };

  // A custom range REPLACES the rolling window rather than narrowing it.
  const custom = Boolean(dateFrom || dateTo);
  const feedParams = {
    ...(custom
      ? { date_from: dateFrom || undefined, date_to: dateTo || undefined }
      : { window_days: windowDays }),
    status: statuses.length ? statuses.join(',') : undefined,
    agent_id: agentIds.length ? agentIds.join(',') : undefined,
  };

  const state = useRemoteData<{ feed: AgentActivityPage; registry: AgentRegistryRow[] }>(
    ['agent-ops', 'activity', windowDays, dateFrom, dateTo, statuses.join(','), agentIds.join(','), page],
    async () => {
      const [feed, registry] = await Promise.all([
        Agents.activity({
          ...feedParams,
          limit: PAGE,
          offset: page * PAGE,
        }) as Promise<AgentActivityPage>,
        Agents.registry() as Promise<AgentRegistryRow[]>,
      ]);
      return { feed, registry };
    },
    { isEmpty: () => false },
  );

  return (
    <div className="space-y-6">
      {/* The period lives in the filters card with everything else that narrows
          the feed, rather than alone in the header away from its siblings. */}
      <AgentOpsHeader
        title="Agent Activity"
        description="Every agent run: what ran, who triggered it, and whether a person approved it."
        showPicker={false}
      />

      <RemoteBoundary state={state} loadingRows={6} emptyTitle="No agent activity" emptyMessage="">
        {(d) => {
          const { feed, registry } = d;
          const nameById = new Map(registry.map((r) => [r.agent_id, r.name]));
          const totalPages = Math.max(1, Math.ceil(feed.total / PAGE));
          return (
            <>
              <ActivityFilters
                value={filters}
                onChange={setFilters}
                registry={registry}
                total={feed.total}
                isFiltered={Boolean(statuses.length || agentIds.length || custom)}
                exportParams={feedParams}
              />

              {feed.items.length === 0 ? (
                <div className="rounded-xl border border-dashed border-border bg-card px-6 py-14 text-center">
                  <p className="text-sm font-medium">No runs in this window</p>
                  <p className="mt-1 text-xs text-muted-foreground">
                    Try a longer time range or a different agent / status filter.
                  </p>
                </div>
              ) : (
                <div className="overflow-hidden rounded-xl border border-border bg-card shadow-card">
                  <div className="overflow-x-auto">
                    <table className="w-full text-sm">
                      <thead className="bg-muted/40 text-xs uppercase tracking-wide text-muted-foreground">
                        <tr>
                          <th className="px-4 py-2 text-left">Agent</th>
                          <th className="px-4 py-2 text-left">What ran</th>
                          <th className="px-4 py-2 text-left">Trigger</th>
                          <th className="px-4 py-2 text-left">Approval</th>
                          <th className="px-4 py-2 text-right">Duration</th>
                          {showCost && <th className="px-4 py-2 text-right">Cost</th>}
                          <th className="px-4 py-2 text-right">When</th>
                        </tr>
                      </thead>
                      <tbody>
                        {feed.items.map((it, i) => {
                          const v = agentVisual(it.agent_id);
                          const Icon = v.icon;
                          const hitl = HITL_META[it.hitl_status] ?? { label: it.hitl_status, cls: 'bg-muted text-muted-foreground' };
                          return (
                            <motion.tr
                              key={it.id}
                              initial={{ opacity: 0 }}
                              animate={{ opacity: 1 }}
                              transition={{ delay: Math.min(i * 0.015, 0.15) }}
                              className="border-t border-border hover:bg-accent/30"
                            >
                              <td className="px-4 py-3">
                                <div className="flex items-center gap-2.5">
                                  <span className={`flex h-7 w-7 items-center justify-center rounded-md ${v.bg} ${v.text}`}>
                                    <Icon className="h-3.5 w-3.5" />
                                  </span>
                                  <div className="min-w-0">
                                    {/* The name only. This used to print the raw
                                        `agent_id` underneath, which for most rows
                                        is a dotted skill namespace
                                        ("deal_coach.assess") that appears nowhere
                                        else in the product — the same leak that
                                        was removed from the Overview tooltip. The
                                        resolved name says which agent ran, and
                                        "What ran" already says which skill, so
                                        the id was noise the reader had to learn
                                        to ignore. */}
                                    <p className="truncate font-medium">{nameById.get(it.agent_id) ?? it.agent_name}</p>
                                  </div>
                                </div>
                              </td>
                              <td className="max-w-[26rem] px-4 py-3">
                                {/* Two lines instead of one, and the full string
                                    on hover. A single truncated line cut most of
                                    these mid-word ("...SooperVision C…") with no
                                    way to read the rest — the column has to stay
                                    bounded or it pushes the whole table wide, so
                                    the answer is more room plus a title, not an
                                    unbounded cell. */}
                                <p
                                  className="line-clamp-2 text-muted-foreground"
                                  title={it.input_summary ?? undefined}
                                >
                                  {it.input_summary ?? '—'}
                                </p>
                              </td>
                              <td className="px-4 py-3 text-xs text-muted-foreground">{it.triggered_by}</td>
                              <td className="px-4 py-3">
                                <span className={`inline-flex whitespace-nowrap rounded-full px-2 py-0.5 text-[11px] font-medium ${hitl.cls}`}>
                                  {hitl.label}
                                </span>
                              </td>
                              <td className="px-4 py-3 text-right tabular-nums text-muted-foreground">
                                {/* 0 ms means UNMEASURED, not instant — embedded
                                    services log latency_ms=0, and the telemetry
                                    median already excludes those because counting
                                    them "would fake a 0 ms median". Printing
                                    "0 ms" here dressed a missing value as a fast
                                    one. */}
                                {it.latency_ms ? fmtMs(it.latency_ms) : '—'}
                              </td>
                              {showCost && (
                                <td className="px-4 py-3 text-right tabular-nums text-muted-foreground">{fmtUsd(it.llm_cost_usd)}</td>
                              )}
                              <td className="px-4 py-3 text-right text-xs text-muted-foreground">{timeAgo(it.created_at)}</td>
                            </motion.tr>
                          );
                        })}
                      </tbody>
                    </table>
                  </div>
                </div>
              )}

              {/* Server pagination (no client-side row cap). */}
              {feed.total > PAGE && (
                <div className="flex items-center justify-between text-sm">
                  <span className="text-xs text-muted-foreground">
                    Page {page + 1} of {totalPages}
                  </span>
                  <div className="flex gap-2">
                    <button
                      disabled={page === 0}
                      onClick={() => setPage((p) => Math.max(0, p - 1))}
                      className="rounded-md border border-border bg-card px-3 py-1.5 text-xs font-medium text-muted-foreground enabled:hover:bg-accent enabled:hover:text-foreground disabled:opacity-40"
                    >
                      Previous
                    </button>
                    <button
                      disabled={page + 1 >= totalPages}
                      onClick={() => setPage((p) => p + 1)}
                      className="rounded-md border border-border bg-card px-3 py-1.5 text-xs font-medium text-muted-foreground enabled:hover:bg-accent enabled:hover:text-foreground disabled:opacity-40"
                    >
                      Next
                    </button>
                  </div>
                </div>
              )}

              <p className="text-xs text-muted-foreground">
                Every row is a real agent decision. Runs needing review flow to{' '}
                <Link to="/approvals" className="text-primary hover:underline">Approvals</Link>.
                Confidence scores are intentionally not shown — they aren't calibrated yet.
              </p>
            </>
          );
        }}
      </RemoteBoundary>
    </div>
  );
};

export default Activity;
