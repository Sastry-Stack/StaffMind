import { Link } from 'react-router-dom';
import { motion } from 'framer-motion';
import { Cpu, Activity as ActivityIcon, UserCheck, DollarSign, ArrowRight } from 'lucide-react';
import { MetricCard, InfoList } from '@/components/enterprise';
import { useRemoteData } from '@/lib/api/useRemoteData';
import { RemoteBoundary } from '@/lib/api/RemoteBoundary';
import { Agents, type AgentRegistryRow, type AgentTelemetryRow } from '@/lib/api/endpoints';
import { UsageChartCard } from './UsageChartCard';
import {
  AgentOpsHeader, useAgentOpsWindow, useCardWindow, agentVisual, fmtInt, fmtMs,
  fmtUsd, windowLabelFor,
} from './shared';

type OverviewData = {
  registry: AgentRegistryRow[];
  telemetry: AgentTelemetryRow[];
};

const Overview = () => {
  const [windowDays, setWindowDays] = useAgentOpsWindow();
  const state = useRemoteData<OverviewData>(
    ['agent-ops', 'overview', windowDays],
    async () => {
      const [registry, telemetry] = await Promise.all([
        Agents.registry() as Promise<AgentRegistryRow[]>,
        Agents.telemetry(windowDays) as Promise<AgentTelemetryRow[]>,
      ]);
      return { registry, telemetry };
    },
    { isEmpty: () => false },
  );

  return (
    <div className="space-y-6">
      <AgentOpsHeader
        title="Agent Ops"
        description="What the agents and capabilities have run, how often, and what it cost."
        showPicker={false}
      />
      <RemoteBoundary state={state} loadingRows={4} emptyTitle="No agents yet" emptyMessage="">
        {(d) => <Inner data={d} windowDays={windowDays} />}
      </RemoteBoundary>
    </div>
  );
};

const Inner = ({ data, windowDays }: { data: OverviewData; windowDays: number }) => {
  const { registry, telemetry } = data;
  const [runsWindow, setRunsWindow] = useCardWindow('runs_window');
  const [costWindow, setCostWindow] = useCardWindow('cost_window');
  const telById = new Map(telemetry.map((t) => [t.agent_id, t]));

  const isAgent = (r: AgentRegistryRow) => r.kind === 'operator' || r.kind === 'researcher';
  const agents = registry.filter(isAgent);
  const capabilities = registry.filter((r) => !isAgent(r));
  const totalRuns = telemetry.reduce((s, t) => s + (t.invocations ?? 0), 0);
  const totalCost = telemetry.reduce((s, t) => s + Number(t.total_cost_usd || 0), 0);

  const windowLabel = windowLabelFor(windowDays);

  return (
    <div className="space-y-8">
      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
        <MetricCard
          label="Agents"
          value={fmtInt(agents.length)}
          icon={Cpu}
          tone="primary"
          sublabel={agents.map((a) => a.name).join(', ')}
          info={<InfoList rows={[
            { label: 'What these are', info: 'The ones you can send a request to and get an answer back.' },
            { label: 'Who they are', info: <><strong>Ask StaffMind</strong> answers questions and acts on requests. <strong>Analyst</strong> runs multi-step research.</> },
            { label: 'How it is counted', info: 'Registry entries marked operator or researcher. Everything else is a capability.' },
          ]} />}
        />
        <MetricCard
          label="Capabilities"
          value={fmtInt(capabilities.length)}
          icon={UserCheck}
          tone="info"
          sublabel="invoked by agents and services"
          info={<InfoList rows={[
            { label: 'What these are', info: 'Focused skills — enrichment, meeting notes, lead scoring.' },
            { label: 'Who calls them', info: 'An agent or a background job. You do not use them directly.' },
            { label: 'How it is counted', info: 'Every registry entry that is not one of the two agents.' },
          ]} />}
        />
      </div>

      <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
        <UsageChartCard
          metric="runs"
          title="Runs"
          data-testid="usage-card-runs"
          windowDays={runsWindow}
          onWindowChange={setRunsWindow}
          moreHref={`/agent-ops/activity?window=${runsWindow}&focus=runs`}
          moreLabel="See all runs"
          info={<InfoList rows={[
            { label: 'What counts as a run', info: 'One recorded decision — an agent or capability did something.' },
            { label: 'What is included', info: 'Runs the system started on its own, as well as ones someone asked for.' },
            { label: 'Period', info: 'Set by the buttons on this card.' },
          ]} />}
        />
        <UsageChartCard
          metric="cost"
          title="Model cost"
          data-testid="usage-card-cost"
          windowDays={costWindow}
          onWindowChange={setCostWindow}
          moreHref={`/agent-ops/activity?window=${costWindow}&focus=cost`}
          moreLabel="See cost per run"
          info={<InfoList rows={[
            { label: 'What this is', info: 'What the AI provider charged for those runs, added up.' },
            { label: 'Not included', info: 'Model usage only — no other infrastructure or licence cost.' },
            { label: 'Why three decimals', info: 'One run often costs a fraction of a cent.' },
          ]} />}
        />
      </div>

      <section>
        <div className="mb-3 flex items-center justify-between">
          <h3 className="text-base font-semibold">Agents</h3>
        </div>
        <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
          {agents.map((r, i) => {
            const tel = telById.get(r.agent_id);
            const v = agentVisual(r.agent_id);
            const Icon = v.icon;
            return (
              <motion.div
                key={r.agent_id}
                initial={{ opacity: 0, y: 8 }}
                animate={{ opacity: 1, y: 0 }}
                transition={{ delay: Math.min(i * 0.05, 0.2) }}
              >
                <Link
                  to={`/agent-ops/agents?agent=${encodeURIComponent(r.agent_id)}`}
                  className="group block rounded-xl border border-border bg-card p-5 shadow-card transition-colors hover:border-primary/40"
                >
                  <div className="flex items-start gap-4">
                    <div className={`flex h-11 w-11 shrink-0 items-center justify-center rounded-xl ${v.bg} ${v.text}`}>
                      <Icon className="h-5 w-5" />
                    </div>
                    <div className="min-w-0 flex-1">
                      <div className="flex items-center gap-2">
                        <p className="truncate font-semibold">{r.name}</p>
                        <span className="rounded-full bg-primary/10 px-2 py-0.5 text-[11px] font-medium capitalize text-primary">{r.kind}</span>
                      </div>
                      <p className="mt-0.5 line-clamp-2 text-sm text-muted-foreground">{r.description}</p>
                      <div className="mt-3 flex flex-wrap gap-x-6 gap-y-1 text-xs">
                        {(tel?.invocations ?? 0) === 0 ? (
                          <span className="text-muted-foreground">No runs in the {windowLabel}</span>
                        ) : (
                          <>
                            <span><span className="font-semibold tabular-nums">{fmtInt(tel?.invocations)}</span> <span className="text-muted-foreground">{tel?.invocations === 1 ? 'run' : 'runs'}</span></span>
                            <span><span className="font-semibold tabular-nums">{fmtMs(tel?.p50_latency_ms)}</span> <span className="text-muted-foreground">median</span></span>
                          </>
                        )}
                        <span className="ml-auto font-medium text-primary opacity-0 transition-opacity group-hover:opacity-100">Open →</span>
                      </div>
                    </div>
                  </div>
                </Link>
              </motion.div>
            );
          })}
        </div>
      </section>

      <section>
        <div className="mb-3 flex items-center justify-between">
          <h3 className="text-base font-semibold">Capabilities</h3>
          <Link to="/agent-ops/agents" className="inline-flex items-center gap-1 text-sm font-medium text-primary hover:underline">
            View directory <ArrowRight className="h-3.5 w-3.5" />
          </Link>
        </div>
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-3">
          {capabilities.map((r) => {
            const tel = telById.get(r.agent_id);
            const v = agentVisual(r.agent_id);
            const Icon = v.icon;
            return (
              <Link
                key={r.agent_id}
                to={`/agent-ops/agents?agent=${encodeURIComponent(r.agent_id)}`}
                className="group flex items-start gap-3 rounded-xl border border-border bg-card p-4 transition-colors hover:border-primary/40"
              >
                <div className={`flex h-9 w-9 shrink-0 items-center justify-center rounded-lg ${v.bg} ${v.text}`}>
                  <Icon className="h-4.5 w-4.5" />
                </div>
                <div className="min-w-0 flex-1">
                  <div className="flex items-center gap-2">
                    <p className="truncate text-sm font-medium">{r.name}</p>
                    {!r.enabled && <span className="rounded-full bg-muted px-1.5 py-0.5 text-[11px] text-muted-foreground">paused</span>}
                  </div>
                  <p className="mt-0.5 line-clamp-2 text-xs text-muted-foreground">{r.description}</p>
                  <div className="mt-2 flex items-center gap-3 text-[11px] text-muted-foreground">
                    <span className="font-mono">{r.agent_id}</span>
                    {(tel?.invocations ?? 0) === 0 ? (
                      <span>Not run yet</span>
                    ) : (
                      <>
                        <span className="tabular-nums">{fmtInt(tel?.invocations)} {tel?.invocations === 1 ? 'run' : 'runs'}</span>
                        <span className="tabular-nums">{fmtMs(tel?.p50_latency_ms)}</span>
                      </>
                    )}
                  </div>
                </div>
              </Link>
            );
          })}
        </div>
      </section>
    </div>
  );
};

export default Overview;
