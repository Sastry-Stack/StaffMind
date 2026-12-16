/**
 * Platform → Organizations.
 *
 * The vendor's view of its tenants. Deliberately shows counts and membership
 * and NOT tenant content (ADM-02): how many accounts a customer has, never
 * what any of them is called. If a future request is "just show the top deals
 * for context", that is a different feature called break-glass, and it needs a
 * reason, a time box and an audit trail — not a column added here.
 *
 * Gated on `user.is_platform_admin`, which the SERVER computes from role AND
 * the org's is_platform flag. Never `role === 'super_admin'` client-side: a
 * customer's own super_admin would then see a section whose every control 403s.
 */
import { useCallback, useMemo, useState } from 'react';
import { toast } from 'sonner';

import { ConfirmActionDialog } from '@/components/shared/ConfirmActionDialog';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card';
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog';
import { Input } from '@/components/ui/input';
import { FieldError } from '@/components/shared/FieldError';
import { useFieldGuard } from '@/lib/forms/useFieldGuard';
import { formatApiError } from '@/lib/api/formatError';
import {
  PlatformOrgs,
  type PlatformOrgDomain,
  type PlatformOrgMember,
  type PlatformOrgSummary,
} from '@/lib/api/endpoints';
import { useRemoteData } from '@/lib/api/useRemoteData';
import { DIVISION_LABEL, type Division } from '@/lib/division';
import { Switch } from '@/components/ui/switch';

const STATUS_TONE: Record<PlatformOrgSummary['status'], string> = {
  active: 'bg-emerald-500/10 text-emerald-700 border-emerald-500/30',
  provisioning: 'bg-amber-500/10 text-amber-700 border-amber-500/30',
  suspended: 'bg-red-500/10 text-red-700 border-red-500/30',
  archived: 'bg-muted text-muted-foreground border-border',
};

function CreateOrgDialog({
  open,
  onOpenChange,
  onCreated,
}: {
  open: boolean;
  onOpenChange: (v: boolean) => void;
  onCreated: () => void;
}) {
  const guard = useFieldGuard();
  const [saving, setSaving] = useState(false);
  const [name, setName] = useState('');
  const [slug, setSlug] = useState('');
  const [domain, setDomain] = useState('');
  const [adminEmail, setAdminEmail] = useState('');
  const [adminFirst, setAdminFirst] = useState('');
  const [adminLast, setAdminLast] = useState('');

  const submit = async () => {
    // The button is NEVER disabled on an empty required field (rule 12): a
    // grey button refuses silently and never says WHICH of six fields is the
    // problem. Let the click land and answer it.
    if (!name.trim()) return guard.block('name', 'Give the organization a name.');
    if (!slug.trim()) return guard.block('slug', 'Choose a short identifier, e.g. appstek.');
    if (!adminEmail.trim()) {
      return guard.block('admin_email', 'Name the first administrator’s email address.');
    }

    setSaving(true);
    try {
      await PlatformOrgs.create({
        slug: slug.trim(),
        name: name.trim(),
        domain: domain.trim(),
        admin_email: adminEmail.trim(),
        admin_first_name: adminFirst.trim(),
        admin_last_name: adminLast.trim(),
      });
      toast.success(`${name.trim()} created.`);
      onOpenChange(false);
      onCreated();
    } catch (e) {
      // Slug rules (reserved names, shape) come back from the server with a
      // sentence an operator can act on — surface it against the field.
      const message = formatApiError(e);
      if (/slug/i.test(message)) guard.block('slug', message);
      else toast.error(message);
    } finally {
      setSaving(false);
    }
  };

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-lg">
        <DialogHeader>
          <DialogTitle>New organization</DialogTitle>
          <DialogDescription>
            Creates the tenant, seeds its catalogues and adds one administrator.
            They sign in through their identity provider — no password is set.
          </DialogDescription>
        </DialogHeader>

        <div className="grid gap-4 py-2">
          <div className="grid gap-1.5">
            <label htmlFor="org-name" className="text-sm font-medium">Organization name</label>
            <Input
              id="org-name"
              value={name}
              placeholder="AppsTek Corp"
              onChange={(e) => setName(e.target.value)}
              {...guard.mark('name')}
            />
            <FieldError guard={guard} field="name" />
          </div>

          <div className="grid gap-1.5">
            <label htmlFor="org-slug" className="text-sm font-medium">Identifier</label>
            <Input
              id="org-slug"
              value={slug}
              placeholder="appstek"
              onChange={(e) => setSlug(e.target.value)}
              {...guard.mark('slug')}
            />
            <p className="text-xs text-muted-foreground">
              Lowercase letters, digits and hyphens. Permanent — it appears in
              integration configuration and cannot be changed later.
            </p>
            <FieldError guard={guard} field="slug" />
          </div>

          <div className="grid gap-1.5">
            <label htmlFor="org-domain" className="text-sm font-medium">Email domain (optional)</label>
            <Input
              id="org-domain"
              value={domain}
              placeholder="appstekcorp.com"
              onChange={(e) => setDomain(e.target.value)}
            />
          </div>

          <div className="grid gap-1.5">
            <label htmlFor="org-admin-email" className="text-sm font-medium">First administrator</label>
            <Input
              id="org-admin-email"
              type="email"
              value={adminEmail}
              placeholder="admin@appstekcorp.com"
              onChange={(e) => setAdminEmail(e.target.value)}
              {...guard.mark('admin_email')}
            />
            <FieldError guard={guard} field="admin_email" />
          </div>

          <div className="grid grid-cols-2 gap-3">
            <div className="grid gap-1.5">
              <label htmlFor="org-admin-first" className="text-sm font-medium">First name</label>
              <Input
                id="org-admin-first"
                value={adminFirst}
                onChange={(e) => setAdminFirst(e.target.value)}
              />
            </div>
            <div className="grid gap-1.5">
              <label htmlFor="org-admin-last" className="text-sm font-medium">Last name</label>
              <Input
                id="org-admin-last"
                value={adminLast}
                onChange={(e) => setAdminLast(e.target.value)}
              />
            </div>
          </div>
        </div>

        <DialogFooter>
          <Button variant="ghost" onClick={() => onOpenChange(false)}>
            Cancel
          </Button>
          {/* `disabled` only for work in flight — double-submit protection. */}
          <Button onClick={submit} disabled={saving}>
            {saving ? 'Creating…' : 'Create organization'}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

/**
 * Which divisions an organisation has — Services, Talent Solutions, or both
 * (migration 0112). Platform Admin only; the server is the gate.
 *
 * Turning one ON saves straight away. Turning one OFF asks first, because it
 * changes what a whole company can reach — and the server refuses it while
 * anyone still works in that StaffMind, so nobody is locked out by a switch. The
 * last StaffMind cannot be turned off at all. Nothing is deleted: a StaffMind turned back
 * on shows its data again.
 */
export function OrgDivisionsControl({ org, onChanged }: { org: PlatformOrgSummary; onChanged: () => void }) {
  const enabled = (org.enabled_divisions ?? ['services', 'staffing']) as Division[];
  const [busy, setBusy] = useState(false);
  const [turningOff, setTurningOff] = useState<Division | null>(null);
  // The name stays put while the dialog animates closed (turningOff is
  // already null by then, which used to blank it mid-fade).
  const [offLabel, setOffLabel] = useState('');

  const save = async (next: Division[], said: string) => {
    setBusy(true);
    try {
      await PlatformOrgs.update(org.id, { enabled_divisions: next });
      toast.success(said);
      onChanged();
    } catch (err) {
      toast.error(formatApiError(err));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="mt-3 flex flex-wrap items-center gap-x-5 gap-y-2 text-sm" data-testid="org-divisions">
      <span className="text-xs text-muted-foreground">divisions</span>
      {(['services', 'staffing'] as const).map((d) => {
        const on = enabled.includes(d);
        const onlyOne = on && enabled.length === 1;
        return (
          <label key={d} className="inline-flex items-center gap-2" title={onlyOne ? 'An organisation needs at least one StaffMind.' : undefined}>
            <Switch
              checked={on}
              disabled={busy || onlyOne}
              aria-label={`${DIVISION_LABEL[d]} StaffMind for ${org.name}`}
              data-testid={`org-staffmind-${d}`}
              onCheckedChange={(next) => {
                if (next) void save([...enabled, d], `${DIVISION_LABEL[d]} turned on for ${org.name}`);
                else { setOffLabel(DIVISION_LABEL[d]); setTurningOff(d); }
              }}
            />
            <span className={on ? 'font-medium' : 'text-muted-foreground'}>{DIVISION_LABEL[d]}</span>
          </label>
        );
      })}
      <ConfirmActionDialog
        open={turningOff !== null}
        onClose={() => setTurningOff(null)}
        title={`Turn off ${offLabel} for ${org.name}?`}
        tone="danger"
        confirmLabel="Turn off"
        message={
          <span className="space-y-2">
            <span className="block">
              {`Nobody in ${org.name} will be able to reach the ${offLabel} StaffMind — administrators included.`}
            </span>
            <span className="block">
              Anyone who still works in it must be moved to the other StaffMind first; if anyone does, this is refused.
            </span>
            <span className="block text-muted-foreground">
              Its data is hidden, not deleted. Turning it back on shows it again.
            </span>
          </span>
        }
        onConfirm={async () => {
          if (turningOff) {
            await save(enabled.filter((x) => x !== turningOff),
              `${DIVISION_LABEL[turningOff]} turned off for ${org.name}`);
          }
        }}
      />
    </div>
  );
}

function MembersList({ orgId }: { orgId: string }) {
  const state = useRemoteData(
    ['platform', 'members', orgId],
    () => PlatformOrgs.members(orgId, { limit: 100 }),
  );

  if (state.status === 'loading') {
    return <p className="text-sm text-muted-foreground">Loading members…</p>;
  }
  if (state.status === 'down' || state.status === 'forbidden') {
    return <p className="text-sm text-destructive">{formatApiError(state.error)}</p>;
  }

  const members: PlatformOrgMember[] =
    state.status === 'ok' || state.status === 'partial' ? state.data.items : [];
  if (!members.length) {
    return <p className="text-sm text-muted-foreground">No users yet.</p>;
  }

  return (
    <table className="w-full text-sm">
      <thead className="text-xs uppercase text-muted-foreground">
        <tr className="border-b">
          <th className="py-2 text-left font-medium">Name</th>
          <th className="py-2 text-left font-medium">Email</th>
          <th className="py-2 text-left font-medium">Role</th>
          <th className="py-2 text-left font-medium">Status</th>
        </tr>
      </thead>
      <tbody>
        {members.map((m) => (
          <tr key={m.id} className="border-b last:border-0">
            <td className="py-2">{`${m.first_name} ${m.last_name}`.trim() || '—'}</td>
            <td className="py-2 text-muted-foreground">{m.email}</td>
            <td className="py-2">{m.role.replace(/_/g, ' ')}</td>
            <td className="py-2">
              {m.is_locked ? 'Locked' : m.is_active ? 'Active' : 'Inactive'}
            </td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

/**
 * The domains that reach an organization's sign-in.
 *
 * Distinct from the `domain` shown on the card above, which is the string
 * typed when the org was created and is display only. A local login resolves
 * its tenant from THIS list and nothing else, so this is what an operator
 * needs when somebody on a perfectly good account is told "invalid email or
 * password" — the address is right, the domain is simply not here.
 *
 * Adding one is a cross-tenant act (the domain is globally unique, and
 * whoever holds it also receives self-registrations from it), which is why
 * this lives on the platform screen and not in a customer's own settings.
 */
function DomainsList({ orgId, orgName }: { orgId: string; orgName: string }) {
  const state = useRemoteData(['platform', 'domains', orgId], () =>
    PlatformOrgs.domains(orgId),
  );
  const [adding, setAdding] = useState('');
  const [busy, setBusy] = useState(false);
  const [releasing, setReleasing] = useState<PlatformOrgDomain | null>(null);
  const guard = useFieldGuard<'domain'>();

  const items: PlatformOrgDomain[] =
    state.status === 'ok' || state.status === 'partial' ? state.data.items : [];

  const add = async () => {
    const value = adding.trim();
    // The server normalises and refuses too — this is the near half of the
    // same answer, so the user is not told by a round trip what the field
    // could have said immediately.
    if (!value) {
      guard.block('domain', 'Enter the part after the @, for example example.com.');
      return;
    }
    setBusy(true);
    try {
      await PlatformOrgs.claimDomain(orgId, value);
      toast.success(`${value.trim().toLowerCase()} now reaches ${orgName}.`);
      setAdding('');
      guard.clear();
      state.retry();
    } catch (e) {
      // A 409 (held elsewhere) and a 422 (not a domain) are both about THIS
      // field, so both land on it rather than floating above the form.
      guard.block('domain', formatApiError(e, 'Could not claim that domain.'));
    } finally {
      setBusy(false);
    }
  };

  const release = async () => {
    if (!releasing) return;
    setBusy(true);
    try {
      await PlatformOrgs.releaseDomain(orgId, releasing.id);
      toast.success(`${releasing.domain} no longer reaches ${orgName}.`);
      setReleasing(null);
      state.retry();
    } catch (e) {
      toast.error(formatApiError(e, 'Could not release that domain.'));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="space-y-3">
      <div>
        <h4 className="text-sm font-semibold">Sign-in domains</h4>
        <p className="text-xs text-muted-foreground">
          Anyone with an email address at one of these reaches {orgName}. A
          domain missing from this list cannot sign in, whatever their account
          says.
        </p>
      </div>

      {state.status === 'loading' && (
        <p className="text-sm text-muted-foreground">Loading domains…</p>
      )}
      {(state.status === 'down' || state.status === 'forbidden') && (
        <p className="text-sm text-destructive">{formatApiError(state.error)}</p>
      )}

      {state.status !== 'loading' && !items.length && (
        /* Not a tidy empty state. An org with no domain cannot be signed into
           at all, and nobody inside it can even request a password reset. */
        <p className="text-sm text-destructive">
          No domains claimed — nobody can sign in to this organization. Add one
          below.
        </p>
      )}

      {items.length > 0 && (
        <ul className="divide-y rounded-lg border">
          {items.map((d) => (
            <li key={d.id} className="flex items-center justify-between px-3 py-2">
              <span className="flex items-center gap-2 text-sm">
                <span className="font-mono">{d.domain}</span>
                {d.is_primary && <Badge variant="secondary">Primary</Badge>}
              </span>
              <Button
                variant="ghost"
                size="sm"
                disabled={busy}
                onClick={() => setReleasing(d)}
              >
                Remove
              </Button>
            </li>
          ))}
        </ul>
      )}

      <div className="flex items-start gap-2">
        <div className="flex-1">
          <Input
            value={adding}
            placeholder="example.com"
            disabled={busy}
            aria-label={`Add a sign-in domain for ${orgName}`}
            {...guard.mark('domain')}
            onChange={(e) => { setAdding(e.target.value); guard.clear(); }}
            onKeyDown={(e) => { if (e.key === 'Enter') void add(); }}
          />
          <FieldError guard={guard} field="domain" />
        </div>
        {/* Never disabled on an empty value — a grey button refuses silently
            and never says which field is the problem (CLAUDE.md rule 12).
            `busy` is double-submit protection, which is the permitted use. */}
        <Button onClick={() => void add()} disabled={busy}>
          Add domain
        </Button>
      </div>

      <ConfirmActionDialog
        open={releasing !== null}
        title={`Remove ${releasing?.domain ?? ''}?`}
        message={
          <span>
            People with an email address at{' '}
            <strong>{releasing?.domain}</strong> will no longer be able to sign
            in to {orgName}. Their accounts are not deleted — they simply stop
            resolving.
          </span>
        }
        confirmLabel="Remove domain"
        tone="danger"
        onConfirm={() => void release()}
        onClose={() => setReleasing(null)}
      />
    </div>
  );
}

export function PlatformOrgsPanel() {
  const [offset, setOffset] = useState(0);
  const [includeArchived, setIncludeArchived] = useState(false);
  const [creating, setCreating] = useState(false);
  const [expanded, setExpanded] = useState<string | null>(null);
  const [pending, setPending] = useState<{ org: PlatformOrgSummary; to: string } | null>(
    null,
  );
  const limit = 25;

  const state = useRemoteData(
    ['platform', 'orgs', offset, includeArchived],
    () => PlatformOrgs.list({ limit, offset, include_archived: includeArchived }),
    { keepPrevious: true },
  );

  const refresh = useCallback(() => state.retry(), [state]);

  const payload =
    state.status === 'ok' || state.status === 'partial' ? state.data : null;
  const orgs = useMemo(() => payload?.items ?? [], [payload]);
  const total = payload?.total ?? 0;

  const applyTransition = async (org: PlatformOrgSummary, to: string, reason: string) => {
    try {
      if (to === 'suspended') await PlatformOrgs.suspend(org.id, reason);
      else if (to === 'active') await PlatformOrgs.reinstate(org.id, reason);
      else await PlatformOrgs.archive(org.id, reason);
      toast.success(`${org.name} is now ${to}.`);
      refresh();
    } catch (e) {
      toast.error(formatApiError(e));
    } finally {
      setPending(null);
    }
  };

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2 className="text-lg font-semibold">Organizations</h2>
          <p className="text-sm text-muted-foreground">
            Every tenant on this deployment. Counts and membership only — opening
            a customer’s records is a separate, audited action.
          </p>
        </div>
        <div className="flex items-center gap-2">
          <Button
            variant="outline"
            size="sm"
            onClick={() => {
              setIncludeArchived((v) => !v);
              setOffset(0);
            }}
          >
            {includeArchived ? 'Hide archived' : 'Show archived'}
          </Button>
          <Button size="sm" onClick={() => setCreating(true)}>
            New organization
          </Button>
        </div>
      </div>

      {(state.status === 'down' || state.status === 'forbidden') && (
        <p className="text-sm text-destructive">{formatApiError(state.error)}</p>
      )}

      <div
        className={state.refreshing ? 'pointer-events-none opacity-60' : undefined}
        aria-busy={state.refreshing}
      >
        <div className="space-y-3">
          {orgs.map((org) => (
            <Card key={org.id}>
              <CardHeader className="pb-3">
                <div className="flex flex-wrap items-start justify-between gap-3">
                  <div>
                    <CardTitle className="flex items-center gap-2 text-base">
                      {org.name}
                      <span className="font-mono text-xs text-muted-foreground">
                        {org.slug}
                      </span>
                      {org.is_platform && <Badge variant="outline">Platform</Badge>}
                    </CardTitle>
                    <div className="mt-1 flex items-center gap-2">
                      <Badge variant="outline" className={STATUS_TONE[org.status]}>
                        {org.status}
                      </Badge>
                      {org.status_reason && (
                        <span className="text-xs text-muted-foreground">
                          {org.status_reason}
                        </span>
                      )}
                    </div>
                  </div>

                  <div className="flex items-center gap-2">
                    <Button
                      variant="ghost"
                      size="sm"
                      onClick={() => setExpanded(expanded === org.id ? null : org.id)}
                    >
                      {expanded === org.id ? 'Hide details' : 'Domains & users'}
                    </Button>
                    {org.status === 'active' && !org.is_platform && (
                      <Button
                        variant="outline"
                        size="sm"
                        onClick={() => setPending({ org, to: 'suspended' })}
                      >
                        Suspend
                      </Button>
                    )}
                    {org.status === 'suspended' && (
                      <Button
                        variant="outline"
                        size="sm"
                        onClick={() => setPending({ org, to: 'active' })}
                      >
                        Reinstate
                      </Button>
                    )}
                  </div>
                </div>
              </CardHeader>

              <CardContent className="pt-0">
                <dl className="grid grid-cols-2 gap-x-6 gap-y-1 text-sm sm:grid-cols-5">
                  {(
                    [
                      ['Users', org.counts.users],
                      ['Accounts', org.counts.accounts],
                      ['Contacts', org.counts.contacts],
                      ['Leads', org.counts.leads],
                      ['Opportunities', org.counts.opportunities],
                    ] as const
                  ).map(([label, value]) => (
                    <div key={label}>
                      <dt className="text-xs text-muted-foreground">{label}</dt>
                      <dd className="font-medium tabular-nums">{value}</dd>
                    </div>
                  ))}
                </dl>
                <OrgDivisionsControl org={org} onChanged={refresh} />

                {expanded === org.id && (
                  <div className="mt-4 space-y-5 border-t pt-4">
                    {/* Domains FIRST. This is the panel somebody opens when a
                        sign-in is failing, and the answer is here far more
                        often than it is in the user list. */}
                    <DomainsList orgId={org.id} orgName={org.name} />
                    <div className="border-t pt-4">
                      <h4 className="mb-2 text-sm font-semibold">Users</h4>
                      <MembersList orgId={org.id} />
                    </div>
                  </div>
                )}
              </CardContent>
            </Card>
          ))}
        </div>
      </div>

      {total > limit && (
        <div className="flex items-center justify-between text-sm">
          <span className="text-muted-foreground">
            {offset + 1}–{Math.min(offset + limit, total)} of {total}
          </span>
          <div className="flex gap-2">
            <Button
              variant="outline"
              size="sm"
              disabled={offset === 0}
              onClick={() => setOffset(Math.max(0, offset - limit))}
            >
              Previous
            </Button>
            <Button
              variant="outline"
              size="sm"
              disabled={offset + limit >= total}
              onClick={() => setOffset(offset + limit)}
            >
              Next
            </Button>
          </div>
        </div>
      )}

      <CreateOrgDialog open={creating} onOpenChange={setCreating} onCreated={refresh} />

      {pending && (
        <ConfirmActionDialog
          open
          onClose={() => setPending(null)}
          tone={pending.to === 'suspended' ? 'danger' : 'default'}
          title={
            pending.to === 'suspended'
              ? `Suspend ${pending.org.name}?`
              : `Reinstate ${pending.org.name}?`
          }
          message={
            pending.to === 'suspended'
              ? 'Their users are signed out within 10 seconds, background jobs skip them and inbound integrations are refused. No data is deleted, and this is reversible.'
              : 'Their users can sign in again and background jobs resume.'
          }
          confirmLabel={pending.to === 'suspended' ? 'Suspend' : 'Reinstate'}
          reason={{
            label: 'Reason (recorded in the audit trail)',
            placeholder: pending.to === 'suspended' ? 'Non-payment' : 'Invoice settled',
          }}
          onConfirm={(reason) => applyTransition(pending.org, pending.to, reason ?? '')}
        />
      )}
    </div>
  );
}
