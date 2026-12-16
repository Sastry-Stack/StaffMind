/**
 * EmailIntegrationDialog — THE per-org email provider form.
 *
 * Extracted from Contacts.tsx (rule 12): it was page-embedded there while the
 * natural home for provider configuration is Settings. Both surfaces now render
 * this one component — the Contacts "connect email" banner and
 * Settings → Email Integration — so there is a single form, a single set of
 * field guards, and one place where the encrypted-password semantics live.
 */
import { useState } from 'react';
import { toast } from 'sonner';
import { Mail } from 'lucide-react';
import { Dialog, DialogContent, DialogHeader, DialogTitle } from '@/components/ui/dialog';
import { ConfirmDialog } from '@/components/ui/ConfirmDialog';
import { FieldError } from '@/components/shared/FieldError';
import { useFieldGuard } from '@/lib/forms/useFieldGuard';
import { cn } from '@/lib/utils';
import { OrgEmailIntegration } from '@/lib/api/endpoints';
import type { EmailIntegrationState } from '@/lib/api/endpoints';
import { formatDateTime } from '@/lib/format';
import { BRAND_NAME } from '@/lib/brand';

const EMAIL_PROVIDER_OPTIONS: { value: string; label: string }[] = [
  { value: 'outlook_365', label: 'Microsoft 365 / Outlook' },
  { value: 'gmail',       label: 'Google Workspace / Gmail' },
  { value: 'smtp',        label: 'Generic SMTP relay' },
  { value: 'other',       label: 'Other' },
];

export const EmailIntegrationDialog = ({
  isAdmin,
  current,
  onClose,
  onSaved,
  onCleared,
}: {
  isAdmin: boolean;
  current: EmailIntegrationState | null;
  onClose: () => void;
  onSaved: (next: EmailIntegrationState) => void;
  onCleared: () => void;
}) => {
  const [provider,    setProvider]    = useState<string>(current?.provider ?? 'outlook_365');
  const [fromAddress, setFromAddress] = useState<string>(current?.from_address ?? '');
  const guard = useFieldGuard<'fromAddress'>();
  const [smtpHost,    setSmtpHost]    = useState<string>(current?.smtp_host ?? '');
  const [smtpPort,    setSmtpPort]    = useState<string>(
    current?.smtp_port != null ? String(current.smtp_port) : '',
  );
  const [smtpUsername,    setSmtpUsername]    = useState<string>(current?.smtp_username ?? '');
  const [smtpPassword,    setSmtpPassword]    = useState<string>('');
  // We never echo the stored password back from the server, so we need a
  // "touched" flag to distinguish "leave existing password alone" from
  // "user intentionally cleared the field".
  const [smtpPasswordTouched, setSmtpPasswordTouched] = useState<boolean>(false);
  const [smtpUseStarttls,     setSmtpUseStarttls]     = useState<boolean>(
    current?.smtp_use_starttls ?? true,
  );
  const [notes,       setNotes]       = useState<string>(current?.notes ?? '');
  const [saving, setSaving] = useState(false);

  const isConnected   = !!current?.is_connected;
  const authConfigured = !!current?.smtp_auth_configured;
  // SMTP credential block applies to any provider routed through an
  // authenticated SMTP relay — currently 'smtp', 'outlook_365' (when the
  // admin chooses the SMTP submission path over OAuth — see v2 §FR-EI-05)
  // and 'gmail' (Workspace SMTP relay).
  const showSmtpBlock = provider === 'smtp' || provider === 'outlook_365' || provider === 'gmail';

  const handleSave = async () => {
    if (!isAdmin) {
      toast.error('Only org admins can configure email integration.');
      return;
    }
    if (!fromAddress.trim()) {
      guard.block('fromAddress', 'From address is required.');
      return;
    }
    guard.clear();
    setSaving(true);
    try {
      const saved = await OrgEmailIntegration.save({
        provider,
        from_address: fromAddress.trim(),
        smtp_host: showSmtpBlock && smtpHost.trim() ? smtpHost.trim() : null,
        smtp_port: showSmtpBlock && smtpPort.trim() ? Number(smtpPort) : null,
        smtp_username: showSmtpBlock && smtpUsername.trim() ? smtpUsername.trim() : null,
        // Password handling matches the backend contract:
        //   - untouched (undefined) → preserve existing ciphertext
        //   - touched but empty ('') → explicitly clear
        //   - touched with value     → encrypt + store
        smtp_password: smtpPasswordTouched ? smtpPassword : undefined,
        smtp_use_starttls: showSmtpBlock ? smtpUseStarttls : true,
        notes: notes.trim() || null,
      });
      toast.success(isConnected ? 'Email integration updated' : 'Email integration connected');
      onSaved(saved);
      onClose();
    } catch (err) {
      const msg = err && typeof err === 'object' && 'message' in err
        ? String((err as { message?: string }).message ?? 'Failed to save email integration')
        : 'Failed to save email integration';
      toast.error(msg);
    } finally {
      setSaving(false);
    }
  };

  // Disconnect confirmation moved to a local in-app ConfirmDialog (no
  // native window.confirm chrome). The original handleDisconnect now just
  // opens the modal; doDisconnect does the actual API call.
  const [showDisconnectConfirm, setShowDisconnectConfirm] = useState(false);
  const handleDisconnect = () => {
    if (!isAdmin) {
      toast.error('Only org admins can disconnect email integration.');
      return;
    }
    setShowDisconnectConfirm(true);
  };
  const doDisconnect = async () => {
    setSaving(true);
    try {
      await OrgEmailIntegration.clear();
      toast.success('Email integration disconnected');
      setShowDisconnectConfirm(false);
      onCleared();
      onClose();
    } catch (err) {
      const msg = err && typeof err === 'object' && 'message' in err
        ? String((err as { message?: string }).message ?? 'Failed to disconnect')
        : 'Failed to disconnect';
      toast.error(msg);
    } finally {
      setSaving(false);
    }
  };

  return (
    <Dialog open onOpenChange={(o) => { if (!o) onClose(); }}>
      <DialogContent className="max-h-[90vh] overflow-y-auto sm:max-w-md">
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2">
            <span className="flex h-6 w-6 items-center justify-center rounded bg-[#0078D4]">
              <Mail className="h-3.5 w-3.5 text-white" />
            </span>
            {isConnected ? 'Email integration' : 'Connect email'}
          </DialogTitle>
        </DialogHeader>
        <p className="-mt-2 mb-2 text-xs text-muted-foreground">
          Records your org's email-provider configuration. Server-side OAuth handshake and message-send wiring
          are handled by your IT team — this form captures the metadata {BRAND_NAME} needs to surface the integration
          as connected to the rest of the org.
        </p>

        {isConnected && current?.connected_at && (
          <p className="mb-3 rounded-md border border-success/30 bg-success/5 px-3 py-2 text-xs text-muted-foreground">
            <span className="font-medium text-foreground">Currently connected</span> · {formatDateTime(current.connected_at)}
          </p>
        )}

        <div className="space-y-4">
          <div>
            <label className="mb-1 block text-xs font-medium text-muted-foreground">Provider *</label>
            <select
              value={provider}
              onChange={(e) => setProvider(e.target.value)}
              disabled={!isAdmin || saving}
              className="h-9 w-full rounded-md border border-input bg-background px-3 text-sm outline-none focus:ring-2 focus:ring-ring disabled:opacity-50"
            >
              {EMAIL_PROVIDER_OPTIONS.map((o) => (
                <option key={o.value} value={o.value}>{o.label}</option>
              ))}
            </select>
          </div>
          <div>
            <label className="mb-1 block text-xs font-medium text-muted-foreground">From address *</label>
            <input
              type="email"
              value={fromAddress}
              onChange={(e) => setFromAddress(e.target.value)}
              disabled={!isAdmin || saving}
              placeholder="e.g. staffmind@yourcompany.com"
              {...guard.mark('fromAddress')}
              className={cn('h-9 w-full rounded-md border border-input bg-background px-3 text-sm outline-none focus:ring-2 focus:ring-ring disabled:opacity-50',
                            guard.bad('fromAddress'))}
            />
            <FieldError guard={guard} field="fromAddress" />
          </div>
          {showSmtpBlock && (
            <div className="space-y-3 rounded-lg border border-border/60 bg-muted/20 p-3">
              <p className="inline-flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wider text-foreground">
                <Mail className="h-3 w-3 text-info" />
                Authenticated SMTP Relay
              </p>
              <div className="grid grid-cols-3 gap-3">
                <div className="col-span-2">
                  <label className="mb-1 block text-xs font-medium text-muted-foreground">SMTP host</label>
                  <input
                    value={smtpHost}
                    onChange={(e) => setSmtpHost(e.target.value)}
                    disabled={!isAdmin || saving}
                    placeholder={
                      provider === 'outlook_365' ? 'smtp.office365.com'
                      : provider === 'gmail'      ? 'smtp.gmail.com'
                      : 'smtp.yourcompany.com'
                    }
                    className="h-9 w-full rounded-md border border-input bg-background px-3 text-sm outline-none focus:ring-2 focus:ring-ring disabled:opacity-50"
                  />
                </div>
                <div>
                  <label className="mb-1 block text-xs font-medium text-muted-foreground">Port</label>
                  <input
                    value={smtpPort}
                    onChange={(e) => setSmtpPort(e.target.value.replace(/[^0-9]/g, ''))}
                    disabled={!isAdmin || saving}
                    placeholder="587"
                    className="h-9 w-full rounded-md border border-input bg-background px-3 text-sm outline-none focus:ring-2 focus:ring-ring disabled:opacity-50"
                  />
                </div>
              </div>
              <div>
                <label className="mb-1 block text-xs font-medium text-muted-foreground">Username</label>
                <input
                  value={smtpUsername}
                  onChange={(e) => setSmtpUsername(e.target.value)}
                  disabled={!isAdmin || saving}
                  placeholder={
                    provider === 'outlook_365' ? 'mailbox@yourtenant.onmicrosoft.com'
                    : 'usually the From address'
                  }
                  className="h-9 w-full rounded-md border border-input bg-background px-3 text-sm outline-none focus:ring-2 focus:ring-ring disabled:opacity-50"
                />
              </div>
              <div>
                <label className="mb-1 block flex items-center justify-between text-xs font-medium text-muted-foreground">
                  <span>Password</span>
                  {authConfigured && !smtpPasswordTouched && (
                    <span className="rounded-full bg-success/10 px-2 py-0.5 text-xs font-medium text-success">
                      stored — leave blank to keep
                    </span>
                  )}
                </label>
                <input
                  type="password"
                  value={smtpPassword}
                  onChange={(e) => { setSmtpPassword(e.target.value); setSmtpPasswordTouched(true); }}
                  disabled={!isAdmin || saving}
                  autoComplete="new-password"
                  placeholder={authConfigured ? '••••••••' : 'app password or relay credential'}
                  className="h-9 w-full rounded-md border border-input bg-background px-3 text-sm outline-none focus:ring-2 focus:ring-ring disabled:opacity-50"
                />
                <p className="mt-1 text-xs text-muted-foreground">
                  Encrypted at rest. For Microsoft 365 use an{' '}
                  <span className="font-medium">app password</span> or an{' '}
                  <span className="font-medium">SMTP-AUTH-enabled mailbox</span>; Basic Auth is
                  blocked on new tenants by default.
                </p>
              </div>
              <label className="flex items-center gap-2 text-xs text-muted-foreground">
                <input
                  type="checkbox"
                  checked={smtpUseStarttls}
                  onChange={(e) => setSmtpUseStarttls(e.target.checked)}
                  disabled={!isAdmin || saving}
                  className="h-3.5 w-3.5 rounded border-input"
                />
                Use STARTTLS (required by Microsoft 365 / most production relays)
              </label>
            </div>
          )}
          <div>
            <label className="mb-1 block text-xs font-medium text-muted-foreground">Notes</label>
            <textarea
              value={notes}
              onChange={(e) => setNotes(e.target.value)}
              disabled={!isAdmin || saving}
              rows={3}
              placeholder="Optional — admin notes, change tickets, integration owner, etc."
              className="w-full rounded-md border border-input bg-background px-3 py-2 text-sm outline-none focus:ring-2 focus:ring-ring disabled:opacity-50"
            />
          </div>
        </div>

        {!isAdmin && (
          <p className="mt-3 rounded-md border border-warning/30 bg-warning/5 px-3 py-2 text-xs text-muted-foreground">
            Read-only view — only org admins can save or disconnect.
          </p>
        )}

        <div className="mt-5 flex items-center justify-between gap-2">
          {isAdmin && isConnected ? (
            <button
              onClick={handleDisconnect}
              disabled={saving}
              className="text-xs text-destructive hover:underline disabled:opacity-40"
            >
              Disconnect
            </button>
          ) : <span />}
          <div className="flex items-center gap-2">
            <button
              onClick={onClose}
              className="rounded-md border border-input bg-background px-3 py-1.5 text-sm hover:bg-accent"
            >
              Cancel
            </button>
            {isAdmin && (
              <button
                onClick={handleSave}
                disabled={saving}
                className="rounded-md bg-primary px-4 py-1.5 text-sm font-medium text-primary-foreground hover:bg-primary/90 disabled:opacity-40"
              >
                {saving ? 'Saving…' : isConnected ? 'Update' : 'Connect'}
              </button>
            )}
          </div>
        </div>

        {/* Disconnect confirmation — in-app modal */}
        <ConfirmDialog
          open={showDisconnectConfirm}
          title="Disconnect email integration"
          message="The banner reappears for everyone in the org. You can reconnect later from the Contacts page banner."
          confirmLabel="Disconnect"
          destructive
          busy={saving}
          onConfirm={doDisconnect}
          onClose={() => { if (!saving) setShowDisconnectConfirm(false); }}
        />
      </DialogContent>
    </Dialog>
  );
};
