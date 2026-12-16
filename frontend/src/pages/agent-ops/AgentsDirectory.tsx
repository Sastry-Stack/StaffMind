/**
 * Agent Ops · Agents — the roster directory + per-agent profile.
 *
 * Absorbs the old AI-Operations cockpit: registry (real names/descriptions),
 * per-agent live telemetry over the window, and the governance controls
 * (enable/disable, beta↔GA gate, effective thresholds). No confidence shown.
 */
import { useMemo, useState } from 'react';
import { useSearchParams } from 'react-router-dom';
import { toast } from 'sonner';
import { Search, Power, ShieldCheck, ExternalLink } from 'lucide-react';
import { MetricCard } from '@/components/enterprise';
import { useRemoteData } from '@/lib/api/useRemoteData';
import { RemoteBoundary } from '@/lib/api/RemoteBoundary';
import { formatApiError } from '@/lib/api/formatError';
import {
  Agents, type AgentRegistryRow, type AgentTelemetryRow,
} from '@/lib/api/endpoints';
import {
  AgentOpsHeader, useAgentOpsWindow, agentVisual, phaseLabel,
  FLAGSHIP_BY_ID, fmtInt, fmtMs, fmtUsd, fmtPct, windowLabelFor,
} from './shared';

type Data = { registry: AgentRegistryRow[]; telemetry: AgentTelemetryRow[] };

const AgentsDirectory = () => {
  const [windowDays, setWindowDays] = useAgentOpsWindow();
  const [params, setParams] = useSearchParams();
  const [q, setQ] = useState('');
  const [busy, setBusy] = useState(false);
  const selectedId = params.get('agent') ?? '';

  const state = useRemoteData<Data>(
    ['agent-ops', 'agents', windowDays],
    async () => {
      const [registry, telemetry] = await Promise.all([
        Agents.registry() as Promise<AgentRegistryRow[]>,
        Agents.telemetry(windowDays) as Promise<AgentTelemetryRow[]>,
      ]);
      return { registry, telemetry };
    },
    { isEmpty: () => false },
  );

  const selectAgent = (id: string) => {
    const next = new URLSearchParams(params);
    if (id) next.set('agent', id); else next.delete('agent');
    setParams(next, { replace: true });
  };

  const canManage = (state.status === 'ok' || state.status === 'partial');

  const setEnabled = async (agentId: string, enabled: boolean) => {
    setBusy(true);
    try {
      await Agents.enableAgent({ agent_id: agentId, enabled });
      toast.success(enabled ? 'Agent enabled' : 'Agent paused');
      state.retry();
    } catch (e) {
      toast.error('Could not update agent', { description: formatApiError(e) });
    } finally {
      setBusy(false);
    }
  };

  const setGate = async (agentId: string, newState: 'beta' | 'ga') => {
    setBusy(true);
    try {
      await Agents.gate({ agent_id: agentId, new_state: newState });
      toast.success(`Moved to ${newState.toUpperCase()}`);
      state.retry();
    } catch (e) {
      toast.error('Could not change gate', { description: formatApiError(e) });
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="space-y-6">
      <AgentOpsHeader
        title="Agents"
        description="Every agent and capability, with its run history and approval settings."
        windowDays={windowDays}
        onWindowChange={setWindowDays}
      />
      <RemoteBoundary state={state} loadingRows={6} emptyTitle="No agents" emptyMessage="">
        {(d) => {
          const { registry, telemetry } = d;
          const telById = new Map(telemetry.map((t) => [t.agent_id, t]));
          const filtered = registry.filter((r) =>
            !q || r.name.toLowerCase().includes(q.toLowerCase()) || r.agent_id.toLowerCase().includes(q.toLowerCase()),
          );
          const selected = registry.find((r) => r.agent_id === selectedId) ?? filtered[0] ?? registry[0];
          return (
            <div className="grid grid-cols-1 gap-4 lg:grid-cols-[minmax(0,20rem)_1fr]">
              {/* Roster list */}
              <div className="space-y-2">
                <div className="relative">
                  <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-muted-foreground" />
                  <input
                    value={q}
                    onChange={(e) => setQ(e.target.value)}
                    placeholder="Search agents…"
                    className="w-full rounded-lg border border-border bg-background py-2 pl-9 pr-3 text-sm outline-none focus:ring-2 focus:ring-ring"
                  />
                </div>
                <div className="max-h-[70vh] space-y-1 overflow-y-auto pr-1">
                  {filtered.map((r) => {
                    const v = agentVisual(r.agent_id);
                    const Icon = v.icon;
                    const tel = telById.get(r.agent_id);
                    const active = selected?.agent_id === r.agent_id;
                    return (
                      <button
                        key={r.agent_id}
                        onClick={() => selectAgent(r.agent_id)}
                        className={`flex w-full items-center gap-3 rounded-lg border px-3 py-2.5 text-left transition-colors ${
                          active ? 'border-primary/40 bg-primary/5' : 'border-transparent hover:bg-accent'
                        }`}
                      >
                        <span className={`flex h-8 w-8 shrink-0 items-center justify-center rounded-lg ${v.bg} ${v.text}`}>
                          <Icon className="h-4 w-4" />
                        </span>
                        <span className="min-w-0 flex-1">
                          <span className="flex items-center gap-1.5">
                            <span className="truncate text-sm font-medium">{FLAGSHIP_BY_ID[r.agent_id]?.persona ?? r.name}</span>
                            {!r.enabled && <span className="rounded-full bg-muted px-1.5 py-0.5 text-[10px] text-muted-foreground">paused</span>}
                          </span>
                          <span className="block truncate text-[11px] text-muted-foreground">{fmtInt(tel?.invocations ?? 0)} runs · {phaseLabel(r.phase)}</span>
                        </span>
                      </button>
                    );
                  })}
                  {filtered.length === 0 && (
                    <p className="px-3 py-6 text-center text-sm text-muted-foreground">No agents match "{q}".</p>
                  )}
                </div>
              </div>

              {/* Detail */}
              {selected && (
                <AgentDetail
                  reg={selected}
                  tel={telById.get(selected.agent_id)}
                  windowDays={windowDays}
                  canManage={canManage}
                  busy={busy}
                  onToggleEnabled={setEnabled}
                  onGate={setGate}
                />
              )}
            </div>
          );
        }}
      </RemoteBoundary>
    </div>
  );
};

const AgentDetail = ({
  reg, tel, windowDays, canManage, busy, onToggleEnabled, onGate,
}: {
  reg: AgentRegistryRow;
  tel: AgentTelemetryRow | undefined;
  windowDays: number;
  canManage: boolean;
  busy: boolean;
  onToggleEnabled: (id: string, enabled: boolean) => void;
  onGate: (id: string, s: 'beta' | 'ga') => void;
}) => {
  const v = agentVisual(reg.agent_id);
  const Icon = v.icon;
  const persona = FLAGSHIP_BY_ID[reg.agent_id];
  const providers = useMemo(() => Object.entries(tel?.by_provider ?? {}), [tel]);
  const windowLabel = windowLabelFor(windowDays);

  return (
    <div className="space-y-5">
      {/* Identity header */}
      <div className="rounded-xl border border-border bg-card p-5 shadow-card">
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div className="flex items-start gap-4">
            <div className={`flex h-12 w-12 shrink-0 items-center justify-center rounded-xl ${v.bg} ${v.text}`}>
              <Icon className="h-6 w-6" />
            </div>
            <div>
              <div className="flex flex-wrap items-center gap-2">
                <h2 className="text-lg font-semibold">{persona?.persona ?? reg.name}</h2>
                <span className="rounded-full bg-muted px-2 py-0.5 font-mono text-[11px] text-muted-foreground">{reg.agent_id}</span>
                <span className={`rounded-full px-2 py-0.5 text-[11px] font-medium ${reg.gate_state === 'ga' ? 'bg-success/10 text-success' : 'bg-warning/10 text-warning'}`}>
                  {reg.gate_state === 'ga' ? 'GA' : 'Beta'}
                </span>
                <span className={`rounded-full px-2 py-0.5 text-[11px] font-medium ${reg.enabled ? 'bg-info/10 text-info' : 'bg-muted text-muted-foreground'}`}>
                  {reg.enabled ? 'Enabled' : 'Paused'}
                </span>
              </div>
              {persona && <p className="mt-1 text-sm text-muted-foreground">{persona.tagline}</p>}
              <p className="mt-1 text-sm text-muted-foreground">{reg.name} · {phaseLabel(reg.phase)}</p>
            </div>
          </div>
          {persona && (
            <a href={persona.home} className="inline-flex items-center gap-1.5 rounded-lg border border-border bg-background px-3 py-1.5 text-sm font-medium text-muted-foreground hover:bg-accent hover:text-foreground">
              <ExternalLink className="h-3.5 w-3.5" /> Where it works
            </a>
          )}
        </div>
        <p className="mt-4 text-sm text-foreground/90">{reg.description}</p>
      </div>

      {/* Live telemetry */}
      <div>
        <p className="mb-2 text-xs font-semibold uppercase tracking-wider text-muted-foreground/70">Live telemetry · {windowLabel}</p>
        <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
          <MetricCard label="Runs" value={fmtInt(tel?.invocations ?? 0)} tone="primary" />
          <MetricCard label="Acceptance" value={fmtPct(tel?.acceptance_rate)} tone="success" sublabel="of decided runs" />
          <MetricCard label="Median latency" value={fmtMs(tel?.p50_latency_ms)} tone="info" sublabel={`p95 ${fmtMs(tel?.p95_latency_ms)}`} />
          <MetricCard label="Cost" value={fmtUsd(tel?.total_cost_usd)} tone="neutral" />
        </div>
        {providers.length > 0 && (
          <div className="mt-3 flex flex-wrap gap-2">
            {providers.map(([prov, n]) => (
              <span key={prov} className="inline-flex items-center gap-1.5 rounded-full border border-border bg-card px-2.5 py-1 text-xs text-muted-foreground">
                <span className="font-medium text-foreground">{prov}</span> {fmtInt(n)} runs
              </span>
            ))}
          </div>
        )}
      </div>

      {/* Governance */}
      <div className="rounded-xl border border-border bg-card p-5 shadow-card">
        <div className="flex items-center gap-2">
          <ShieldCheck className="h-4 w-4 text-muted-foreground" />
          <h3 className="text-sm font-semibold">Governance</h3>
        </div>
        <div className="mt-4 grid grid-cols-1 gap-4 sm:grid-cols-2">
          <dl className="space-y-2 text-sm">
            <Row label="Human approval by default" value={reg.requires_hitl_by_default ? 'Required' : 'Not required'} />
            <Row label="Confidence threshold" value={`${Math.round(reg.confidence_threshold * 100)}%`} />
            <Row label="Acceptance-rate floor" value={`${Math.round(reg.acceptance_rate_threshold * 100)}%`} />
            <Row label="Override-rate ceiling" value={`${Math.round(reg.override_rate_ceiling * 100)}%`} />
            <Row label="Cost ceiling / call" value={fmtUsd(reg.cost_ceiling_per_call_usd)} />
            {/* Honest absence (rule 3 / F-15 spirit): these four threshold
                values are recorded, audited POLICY — no code path gates on
                them yet (the auto-demote watchdog is future work). What acts
                today: enable/pause, the Beta/GA approval floor, the org-wide
                AI budget, and the permanent customer-visible approval gate.
                Say so, or leadership reads the numbers as live controls. */}
            <p className="pt-1 text-xs text-muted-foreground">
              Pause and the Beta/GA gate act immediately; the org AI budget is enforced
              per call. The threshold values above are recorded, audited policy for the
              trust ramp — not auto-enforced yet (automatic gating ships with the
              autonomy watchdog).
            </p>
          </dl>
          <div className="space-y-2">
            <p className="text-xs text-muted-foreground">Controls (leadership only — every change is audited)</p>
            <div className="flex flex-wrap gap-2">
              <button
                disabled={!canManage || busy}
                onClick={() => onToggleEnabled(reg.agent_id, !reg.enabled)}
                className="inline-flex items-center gap-1.5 rounded-lg border border-border bg-background px-3 py-1.5 text-sm font-medium text-muted-foreground enabled:hover:bg-accent enabled:hover:text-foreground disabled:opacity-40"
              >
                <Power className="h-3.5 w-3.5" /> {reg.enabled ? 'Pause agent' : 'Enable agent'}
              </button>
              <button
                disabled={!canManage || busy}
                onClick={() => onGate(reg.agent_id, reg.gate_state === 'ga' ? 'beta' : 'ga')}
                className="inline-flex items-center gap-1.5 rounded-lg border border-border bg-background px-3 py-1.5 text-sm font-medium text-muted-foreground enabled:hover:bg-accent enabled:hover:text-foreground disabled:opacity-40"
              >
                <ShieldCheck className="h-3.5 w-3.5" /> Move to {reg.gate_state === 'ga' ? 'Beta' : 'GA'}
              </button>
            </div>
            <p className="pt-1 text-[11px] text-muted-foreground">
              Beta forces human review regardless of confidence. Confidence scores are captured but not
              displayed anywhere — they aren't calibrated yet.
            </p>
          </div>
        </div>
      </div>
    </div>
  );
};

const Row = ({ label, value }: { label: string; value: string }) => (
  <div className="flex items-center justify-between gap-4">
    <dt className="text-muted-foreground">{label}</dt>
    <dd className="font-medium tabular-nums">{value}</dd>
  </div>
);

export default AgentsDirectory;
