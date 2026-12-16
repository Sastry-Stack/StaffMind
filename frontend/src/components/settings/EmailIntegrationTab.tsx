/**
 * Settings → Email Integration — where outbound email is configured and PROVED.
 *
 * Two things exist here that did not before:
 *   * the provider form has a home in Settings. It was reachable only from a
 *     banner on the Contacts page, which is a strange place to configure org
 *     email — and the form itself was embedded in that page. Both surfaces now
 *     render the SAME extracted component (rule 12), not two forms.
 *   * "Send test email" exercises the real path — same channel resolution,
 *     audit row and live-data redirect a proposal uses. Until now the only way
 *     to test a provider was to send a customer a proposal, which puts a real
 *     relationship behind a configuration guess.
 *
 * The result is reported honestly: a local mail catcher or a Graph mock says
 * NOT delivered, and why. A green tick that means nothing is worse than none.
 */
import { useCallback, useEffect, useState } from 'react';
import type { ReactNode } from 'react';
import { motion } from 'framer-motion';
import { toast } from 'sonner';
import { CheckCircle2, Loader2, Mail, RefreshCw, Send, XCircle } from 'lucide-react';
import { OrgEmailIntegration } from '@/lib/api/endpoints';
import type { EmailIntegrationState, EmailTestResult } from '@/lib/api/endpoints';
import { formatApiError } from '@/lib/api/formatError';
import { EmailIntegrationDialog } from '@/components/settings/EmailIntegrationDialog';
import { useAuth } from '@/contexts/AuthContext';

const ADMIN_ROLES = new Set(['org_admin', 'super_admin']);

export const EmailIntegrationTab = () => {
  const { user } = useAuth();
  const isAdmin = !!user && ADMIN_ROLES.has(user.role);
  const [state, setState] = useState<EmailIntegrationState | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [showDialog, setShowDialog] = useState(false);
  const [testing, setTesting] = useState(false);
  const [result, setResult] = useState<EmailTestResult | null>(null);

  const load = useCallback(async () => {
    try {
      setState(await OrgEmailIntegration.get());
      setLoadError(null);
    } catch (err) {
      setLoadError(formatApiError(err, "Couldn't load email settings"));
    }
  }, []);

  useEffect(() => { void load(); }, [load]);

  const runTest = async () => {
    setTesting(true);
    setResult(null);
    try {
      const r = await OrgEmailIntegration.test();
      setResult(r);
      if (r.delivered) toast.success(`Sent to ${r.to_address}.`);
      else toast.warning('Accepted but NOT delivered — see the detail below.');
    } catch (err) {
      toast.error(formatApiError(err, 'Test send failed'));
    } finally {
      setTesting(false);
    }
  };

  const row = (label: string, value: ReactNode) => (
    <div className="flex items-baseline justify-between gap-4 border-b border-border/60 py-2 last:border-0">
      <span className="text-xs text-muted-foreground">{label}</span>
      <span className="text-right text-sm font-medium">{value}</span>
    </div>
  );

  return (
    <motion.div initial={{ opacity: 0 }} animate={{ opacity: 1 }} className="space-y-6">
      <div className="space-y-4 rounded-xl border border-border bg-card p-6 shadow-card">
        <div className="flex items-start justify-between gap-3">
          <div>
            <h3 className="mb-1 inline-flex items-center gap-2 text-base font-semibold">
              <Mail className="h-4 w-4 text-primary" /> Outbound email
            </h3>
            <p className="text-xs text-muted-foreground">
              The relay used for proposals, follow-ups, digests, notifications and
              password resets. Set here it applies to this organization and
              overrides the deployment default; the password is encrypted at rest.
            </p>
          </div>
          <div className="flex shrink-0 gap-2">
            <button
              onClick={() => void load()}
              className="inline-flex items-center gap-1.5 rounded-md border border-border px-2.5 py-1.5 text-xs font-medium hover:bg-accent"
            >
              <RefreshCw className="h-3 w-3" /> Refresh
            </button>
            {isAdmin && (
              <button
                onClick={() => setShowDialog(true)}
                data-testid="configure-email"
                className="inline-flex items-center gap-1.5 rounded-md bg-primary px-3 py-1.5 text-xs font-medium text-primary-foreground"
              >
                {state?.is_connected ? 'Edit configuration' : 'Connect email'}
              </button>
            )}
          </div>
        </div>

        {loadError && <p className="text-xs text-destructive">{loadError}</p>}
        {state === null && !loadError && (
          <p className="text-xs text-muted-foreground">
            <Loader2 className="mr-1 inline h-3 w-3 animate-spin" /> Loading…
          </p>
        )}

        {state && !state.is_connected && (
          <div className="rounded-lg border border-warning/40 bg-warning/5 p-3 text-xs">
            <p className="font-medium text-warning">No org-level email configured.</p>
            <p className="mt-1 text-muted-foreground">
              Sends fall back to the deployment relay (the{' '}
              <code className="rounded bg-muted px-1">SMTP_*</code> environment
              values). If neither is set, a send is refused rather than silently
              dropped — nothing ever pretends to have emailed a customer.
            </p>
          </div>
        )}

        {state?.is_connected && (
          <div data-testid="email-config-summary">
            {row('Provider', state.provider ?? '—')}
            {row('From address', state.from_address ?? '—')}
            {row('SMTP host', state.smtp_host ? `${state.smtp_host}:${state.smtp_port ?? 587}` : '—')}
            {row('Username', state.smtp_username ?? '—')}
            {row('Password', state.smtp_auth_configured
              ? <span className="text-emerald-600 dark:text-emerald-400">Stored (encrypted)</span>
              : <span className="text-muted-foreground">Not set</span>)}
            {row('STARTTLS', state.smtp_use_starttls ? 'On' : 'Off')}
          </div>
        )}
      </div>

      {/* ── Prove it ── */}
      <div className="space-y-3 rounded-xl border border-border bg-card p-6 shadow-card">
        <div className="flex items-start justify-between gap-3">
          <div>
            <h3 className="mb-1 text-base font-semibold">Verify it works</h3>
            <p className="text-xs text-muted-foreground">
              Sends a test message{' '}
              <span className="font-medium text-foreground">to your own address</span>{' '}
              through the real path — the same channel, audit row and safety net a
              customer proposal uses. A pass here means proposals will send.
            </p>
          </div>
          {isAdmin && (
            <button
              onClick={() => void runTest()}
              disabled={testing}
              data-testid="send-test-email"
              className="inline-flex shrink-0 items-center gap-1.5 rounded-md bg-primary px-3 py-1.5 text-xs font-medium text-primary-foreground disabled:cursor-not-allowed disabled:opacity-50"
            >
              {testing ? <Loader2 className="h-3 w-3 animate-spin" /> : <Send className="h-3 w-3" />}
              {testing ? 'Sending…' : 'Send test email'}
            </button>
          )}
        </div>

        {result && (
          <div
            data-testid="test-result"
            className={`rounded-lg border p-3 text-xs ${
              result.delivered
                ? 'border-emerald-500/40 bg-emerald-500/5'
                : 'border-warning/40 bg-warning/5'
            }`}
          >
            <p className="font-medium">
              {result.delivered ? (
                <>
                  <CheckCircle2 className="mr-1 inline h-3.5 w-3.5 text-emerald-600" />
                  Delivered to {result.to_address}
                </>
              ) : (
                <>
                  <XCircle className="mr-1 inline h-3.5 w-3.5 text-warning" />
                  Accepted but NOT delivered
                </>
              )}
            </p>
            <p className="mt-1 text-muted-foreground">
              Channel: <code className="rounded bg-muted px-1">{result.channel}</code>
            </p>
            {result.note && <p className="mt-1 text-muted-foreground">{result.note}</p>}
          </div>
        )}
        {!isAdmin && (
          <p className="text-xs text-muted-foreground">
            Only an org admin can configure or test email.
          </p>
        )}
      </div>

      {showDialog && (
        <EmailIntegrationDialog
          isAdmin={isAdmin}
          current={state}
          onClose={() => setShowDialog(false)}
          onSaved={(next) => setState(next)}
          onCleared={() => setState({ is_connected: false })}
        />
      )}
    </motion.div>
  );
};
