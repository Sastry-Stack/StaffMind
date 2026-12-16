/**
 * Settings › AI Models — per-org model configuration (ADR-010 Phase 2).
 *
 * Design intent: this screen changes which model runs the business, so it is
 * built to make the *consequences* legible rather than to look clever.
 *
 *  · The connection card leads, because a beautiful routing table above a
 *    gateway that cannot be reached is a lie. Status is earned by a real
 *    "Test connection" call, never assumed.
 *  · The API key is write-only. We render the mask the server returns and a
 *    field that submits only when the admin actually types a new secret —
 *    an empty box means "keep what you have", never "clear it".
 *  · Models come from a CURATED catalog, not free text: the platform has no
 *    behavioural evals yet, so an arbitrary model id could silently degrade
 *    every agent with nothing to catch it.
 *  · Routing is expressed as three jobs (extraction / narration / reasoning)
 *    with a plain-English description of each, because "AGT-05" means nothing
 *    to the person making the decision.
 */
import { useEffect, useMemo, useState } from 'react';
import {
  Bot, CheckCircle2, Cpu, Eye, EyeOff, Loader2, PlugZap, ShieldAlert,
  Sparkles, XCircle, Zap,
} from 'lucide-react';
import { toast } from 'sonner';

import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Switch } from '@/components/ui/switch';
import {
  Select, SelectContent, SelectItem, SelectTrigger, SelectValue,
} from '@/components/ui/select';
import {
  LlmConfig, type LlmCatalogModel, type LlmConfigView, type LlmRouteClass,
} from '@/lib/api/endpoints';
import { formatApiError } from '@/lib/api/formatError';
import { formatDateTime } from '@/lib/format';
import { cn } from '@/lib/utils';

const TIER_STYLE: Record<string, { label: string; cls: string }> = {
  fast: { label: 'Fast · cheap', cls: 'bg-success/10 text-success border-success/30' },
  balanced: { label: 'Balanced', cls: 'bg-info/10 text-info border-info/30' },
  strong: { label: 'Strong', cls: 'bg-primary/10 text-primary border-primary/30' },
};

const CLASS_ICON: Record<string, typeof Zap> = {
  extraction: Zap,
  narration: Sparkles,
  reasoning: Cpu,
};

/** "Inherit" is a first-class choice, not an empty string in a dropdown. */
const INHERIT = '__inherit__';

export const AiModelsPanel = () => {
  const [cfg, setCfg] = useState<LlmConfigView | null>(null);
  const [models, setModels] = useState<LlmCatalogModel[]>([]);
  const [classes, setClasses] = useState<LlmRouteClass[]>([]);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [testing, setTesting] = useState(false);

  // Draft state — the form never mutates `cfg` directly so "unsaved changes"
  // stays honest.
  const [enabled, setEnabled] = useState(false);
  const [baseUrl, setBaseUrl] = useState('');
  const [apiKey, setApiKey] = useState('');       // '' = keep the stored key
  const [showKey, setShowKey] = useState(false);
  const [defaultModel, setDefaultModel] = useState('');
  const [routes, setRoutes] = useState<Record<string, string>>({});

  const hydrate = (v: LlmConfigView) => {
    setCfg(v);
    setEnabled(v.enabled);
    setBaseUrl(v.base_url);
    setDefaultModel(v.default_model);
    setRoutes(v.routes || {});
    setApiKey('');
  };

  useEffect(() => {
    let alive = true;
    (async () => {
      try {
        const [v, cat] = await Promise.all([LlmConfig.get(), LlmConfig.catalog()]);
        if (!alive) return;
        hydrate(v);
        setModels(cat.models);
        setClasses(cat.classes);
      } catch (err) {
        if (alive) setLoadError(formatApiError(err, 'Could not load AI settings'));
      } finally {
        if (alive) setLoading(false);
      }
    })();
    return () => { alive = false; };
  }, []);

  const dirty = useMemo(() => {
    if (!cfg) return false;
    return (
      enabled !== cfg.enabled ||
      baseUrl !== cfg.base_url ||
      defaultModel !== cfg.default_model ||
      apiKey.length > 0 ||
      JSON.stringify(routes) !== JSON.stringify(cfg.routes || {})
    );
  }, [cfg, enabled, baseUrl, defaultModel, apiKey, routes]);

  const save = async () => {
    setSaving(true);
    try {
      const next = await LlmConfig.save({
        provider_kind: enabled ? 'openai_compat' : 'default',
        base_url: baseUrl.trim(),
        // Only send the key when one was typed — an empty box must never
        // wipe a working credential.
        api_key: apiKey.length > 0 ? apiKey : undefined,
        default_model: defaultModel,
        routes,
        enabled,
      });
      hydrate(next);
      toast.success(enabled ? 'AI configuration saved' : 'Reverted to the platform default');
    } catch (err) {
      toast.error(formatApiError(err, 'Save failed'));
    } finally {
      setSaving(false);
    }
  };

  const test = async () => {
    setTesting(true);
    try {
      const res = await LlmConfig.test();
      const fresh = await LlmConfig.get();
      setCfg(fresh);
      res.ok ? toast.success(res.message) : toast.error(res.message);
    } catch (err) {
      toast.error(formatApiError(err, 'Test failed'));
    } finally {
      setTesting(false);
    }
  };

  if (loading) {
    return (
      <div className="flex items-center gap-2 rounded-xl border border-border bg-card p-6 text-sm text-muted-foreground">
        <Loader2 className="h-4 w-4 animate-spin" /> Loading AI settings…
      </div>
    );
  }
  if (loadError) {
    return (
      <div className="flex items-start gap-3 rounded-xl border border-destructive/40 bg-destructive/5 p-6">
        <ShieldAlert className="mt-0.5 h-5 w-5 shrink-0 text-destructive" />
        <div>
          <p className="text-sm font-semibold text-destructive">AI settings unavailable</p>
          <p className="mt-1 text-sm text-muted-foreground">{loadError}</p>
        </div>
      </div>
    );
  }

  const tested = cfg?.last_test_ok;
  const statusTone =
    tested === true ? 'success' : tested === false ? 'destructive' : 'muted';

  return (
    <div className="space-y-5">
      {/* ── Provider: the decision that gates everything below ───────────── */}
      <section className="overflow-hidden rounded-xl border border-border bg-card">
        <div className="flex flex-wrap items-start justify-between gap-4 border-b border-border p-5">
          <div className="flex min-w-0 items-start gap-3">
            <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-lg bg-primary/10">
              <Bot className="h-5 w-5 text-primary" />
            </div>
            <div className="min-w-0">
              <h3 className="text-base font-semibold">Model provider</h3>
              <p className="mt-0.5 max-w-prose text-sm text-muted-foreground">
                By default your agents run on the platform's own model. Point them at
                your own OpenAI-compatible endpoint — a LiteLLM proxy, Azure OpenAI,
                OpenRouter, or a self-hosted model — and your keys stay yours.
              </p>
            </div>
          </div>
          <label className="flex shrink-0 items-center gap-2.5">
            <span className="text-sm font-medium">
              {enabled ? 'Using your provider' : 'Platform default'}
            </span>
            <Switch checked={enabled} onCheckedChange={setEnabled} aria-label="Use my own provider" />
          </label>
        </div>

        {enabled && (
          <div className="space-y-4 p-5">
            <div className="grid gap-4 md:grid-cols-2">
              <div className="space-y-1.5">
                <label htmlFor="ai-base-url" className="text-sm font-medium">
                  Endpoint URL
                </label>
                <Input
                  id="ai-base-url"
                  value={baseUrl}
                  onChange={(e) => setBaseUrl(e.target.value)}
                  placeholder="https://your-gateway.internal/v1"
                  spellCheck={false}
                />
                <p className="text-xs text-muted-foreground">
                  Include the version segment (usually <code className="rounded bg-muted px-1">/v1</code>).
                </p>
              </div>

              <div className="space-y-1.5">
                <label htmlFor="ai-api-key" className="text-sm font-medium">API key</label>
                <div className="flex gap-2">
                  <Input
                    id="ai-api-key"
                    type={showKey ? 'text' : 'password'}
                    value={apiKey}
                    onChange={(e) => setApiKey(e.target.value)}
                    placeholder={cfg?.api_key_masked ? `Stored: ${cfg.api_key_masked}` : 'sk-…'}
                    spellCheck={false}
                    autoComplete="off"
                  />
                  <Button
                    type="button" variant="outline" size="icon"
                    onClick={() => setShowKey((s) => !s)}
                    aria-label={showKey ? 'Hide key' : 'Show key'}
                  >
                    {showKey ? <EyeOff className="h-4 w-4" /> : <Eye className="h-4 w-4" />}
                  </Button>
                </div>
                <p className="text-xs text-muted-foreground">
                  {cfg?.api_key_masked
                    ? 'Leave blank to keep the stored key. It is encrypted and never shown again.'
                    : 'Encrypted at rest. It is never returned to this screen after saving.'}
                </p>
              </div>
            </div>

            {/* Connection status — earned, not assumed. */}
            <div
              className={cn(
                'flex flex-wrap items-center justify-between gap-3 rounded-lg border p-3',
                statusTone === 'success' && 'border-success/30 bg-success/5',
                statusTone === 'destructive' && 'border-destructive/30 bg-destructive/5',
                statusTone === 'muted' && 'border-border bg-muted/30',
              )}
            >
              <div className="flex min-w-0 items-start gap-2.5">
                {tested === true ? (
                  <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0 text-success" />
                ) : tested === false ? (
                  <XCircle className="mt-0.5 h-4 w-4 shrink-0 text-destructive" />
                ) : (
                  <PlugZap className="mt-0.5 h-4 w-4 shrink-0 text-muted-foreground" />
                )}
                <div className="min-w-0">
                  <p className={cn(
                    'text-sm font-medium',
                    tested === true && 'text-success',
                    tested === false && 'text-destructive',
                  )}>
                    {tested === true ? 'Connection verified'
                      : tested === false ? 'Connection failed'
                      : 'Not tested yet'}
                  </p>
                  <p className="mt-0.5 break-words text-xs text-muted-foreground">
                    {cfg?.last_test_message
                      || 'Run a test to confirm the endpoint and key actually work.'}
                    {cfg?.last_test_at && ` · ${formatDateTime(cfg.last_test_at)}`}
                  </p>
                </div>
              </div>
              <Button
                type="button" variant="outline" size="sm"
                onClick={test} disabled={testing || !baseUrl}
              >
                {testing ? <Loader2 className="mr-1.5 h-3.5 w-3.5 animate-spin" />
                         : <PlugZap className="mr-1.5 h-3.5 w-3.5" />}
                {testing ? 'Testing…' : 'Test connection'}
              </Button>
            </div>
          </div>
        )}
      </section>

      {/* ── Routing: which model does which job ──────────────────────────── */}
      {enabled && (
        <section className="overflow-hidden rounded-xl border border-border bg-card">
          <div className="border-b border-border p-5">
            <h3 className="text-base font-semibold">Which model does which job</h3>
            <p className="mt-0.5 max-w-prose text-sm text-muted-foreground">
              Your agents do three kinds of work. Give the cheap, high-volume work a
              small model and save the strong one for reasoning — most of the cost
              lives in the first row.
            </p>
          </div>

          <div className="divide-y divide-border">
            {/* Default first: it is the fallback every unset row inherits. */}
            <ModelRow
              icon={Bot}
              label="Default"
              help="Used by any job you leave on “Inherit default”."
              models={models}
              value={defaultModel}
              onChange={setDefaultModel}
            />
            {classes.map((c) => (
              <ModelRow
                key={c.key}
                icon={CLASS_ICON[c.key] ?? Bot}
                label={c.label}
                help={c.help}
                models={models}
                value={routes[c.key] ?? INHERIT}
                inheritLabel={defaultModel
                  ? `Inherit default (${labelFor(models, defaultModel)})`
                  : 'Inherit default'}
                allowInherit
                onChange={(next) =>
                  setRoutes((prev) => {
                    const copy = { ...prev };
                    if (next === INHERIT) delete copy[c.key];
                    else copy[c.key] = next;
                    return copy;
                  })}
              />
            ))}
          </div>
        </section>
      )}

      {/* ── Commit bar ───────────────────────────────────────────────────── */}
      <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-border bg-muted/30 p-4">
        <p className="text-xs text-muted-foreground">
          {dirty
            ? 'Unsaved changes. Agents keep using the current setting until you save.'
            : 'Every change here is recorded in the audit log.'}
        </p>
        <div className="flex gap-2">
          {dirty && cfg && (
            <Button type="button" variant="ghost" size="sm" onClick={() => hydrate(cfg)}>
              Discard
            </Button>
          )}
          <Button type="button" size="sm" onClick={save} disabled={saving || !dirty}>
            {saving && <Loader2 className="mr-1.5 h-3.5 w-3.5 animate-spin" />}
            Save changes
          </Button>
        </div>
      </div>
    </div>
  );
};

function labelFor(models: LlmCatalogModel[], id: string): string {
  return models.find((m) => m.id === id)?.label ?? id;
}

const ModelRow = ({
  icon: Icon, label, help, models, value, onChange, allowInherit, inheritLabel,
}: {
  icon: typeof Bot;
  label: string;
  help: string;
  models: LlmCatalogModel[];
  value: string;
  onChange: (next: string) => void;
  allowInherit?: boolean;
  inheritLabel?: string;
}) => {
  const chosen = models.find((m) => m.id === value);
  return (
    <div className="flex flex-wrap items-center gap-4 p-4 sm:flex-nowrap">
      <div className="flex min-w-0 flex-1 items-start gap-3">
        <div className="flex h-8 w-8 shrink-0 items-center justify-center rounded-md bg-muted">
          <Icon className="h-4 w-4 text-muted-foreground" />
        </div>
        <div className="min-w-0">
          <p className="text-sm font-medium">{label}</p>
          <p className="mt-0.5 text-xs text-muted-foreground">{help}</p>
        </div>
      </div>

      <div className="flex w-full shrink-0 items-center gap-2 sm:w-auto">
        {chosen && (
          <span className={cn(
            'hidden shrink-0 rounded-full border px-2 py-0.5 text-[11px] font-medium sm:inline',
            TIER_STYLE[chosen.tier]?.cls,
          )}>
            {TIER_STYLE[chosen.tier]?.label}
          </span>
        )}
        <Select value={value || (allowInherit ? INHERIT : '')} onValueChange={onChange}>
          <SelectTrigger className="w-full sm:w-[260px]" aria-label={`Model for ${label}`}>
            <SelectValue placeholder="Choose a model" />
          </SelectTrigger>
          <SelectContent>
            {allowInherit && (
              <SelectItem value={INHERIT}>{inheritLabel ?? 'Inherit default'}</SelectItem>
            )}
            {models.map((m) => (
              <SelectItem key={m.id} value={m.id}>
                {m.label}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
      </div>
    </div>
  );
};

export default AiModelsPanel;
