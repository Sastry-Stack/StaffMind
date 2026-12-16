import { useState } from 'react';
import { Lock, LogOut, RefreshCcw, Check } from 'lucide-react';
import { toast } from 'sonner';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { useAuth } from '@/contexts/AuthContext';
import { Auth } from '@/lib/api/endpoints';
import { formatApiError } from '@/lib/api/formatError';
import { REQUESTABLE_ROLES } from '@/lib/roles';

/**
 * The screen a signed-in person meets when no administrator has given them a
 * role yet.
 *
 * WHY THIS IS A FULL PAGE AND NOT THE `PermissionDenied` PANEL
 * -----------------------------------------------------------
 * `components/enterprise/states.tsx` already has a `PermissionDenied` state,
 * and it is the right thing when ONE area is off-limits — it sits inside the
 * normal shell, next to the navigation to everything the person CAN do.
 *
 * Here there is nothing they can do. Every business route refuses them
 * (403 `ACCOUNT_PENDING_APPROVAL`), so rendering the shell would hand them a
 * sidebar of twenty links that each fail, and a page that looks broken rather
 * than deliberate. So this replaces the shell outright.
 *
 * It is NOT a security control. The server refuses the data; this only stops
 * the UI from pretending there is something here and tells the person the one
 * thing they can act on — who to ask.
 *
 * THE ROLE REQUEST IS OPTIONAL, AND THAT IS THE POINT
 * ---------------------------------------------------
 * A required picker would be answered by everybody, including the people who
 * do not know — and a guess made to get past a form reaches the administrator
 * looking exactly like information. "Not specified" is more useful than a
 * wrong answer, because it prompts the question instead of settling it.
 *
 * It grants nothing either way: the server writes it to `requested_role`,
 * which no authorization path reads, and an administrator still chooses.
 */
export const RolePendingWall = () => {
  const { user, logout } = useAuth();
  const [role, setRole] = useState(user?.requested_role ?? '');
  const [note, setNote] = useState('');
  const [saving, setSaving] = useState(false);
  const [sent, setSent] = useState(false);

  const submit = async () => {
    setSaving(true);
    try {
      await Auth.requestRole({ requested_role: role || null, note: note || null });
      setSent(true);
      // No local state to re-sync: the request changes nothing this screen
      // renders, and "Check again" below reloads if an approval has landed.
      toast.success('Sent to your administrator.');
    } catch (err) {
      toast.error(formatApiError(err, 'Could not send your request.'));
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="flex min-h-screen w-full items-center justify-center bg-background px-4 py-12">
      <div className="w-full max-w-md text-center">
        <div className="mx-auto mb-5 flex h-12 w-12 items-center justify-center rounded-full bg-warning/10 text-warning">
          <Lock className="h-5 w-5" aria-hidden="true" />
        </div>

        <h1 className="text-xl font-semibold text-foreground">
          Your account needs a role
        </h1>

        <p className="mx-auto mt-3 max-w-sm text-sm leading-relaxed text-muted-foreground">
          You’re signed in, but an administrator hasn’t assigned you a role yet.
          Please ask your administrator to assign one — you’ll have access as
          soon as they do.
        </p>

        {user?.email && (
          // Named so the person can tell their administrator WHICH account to
          // look for, and so they can see at a glance if they signed in with
          // the wrong one — the most likely innocent cause of landing here.
          <p className="mt-5 text-xs text-muted-foreground">
            Signed in as{' '}
            <span className="font-medium text-foreground">{user.email}</span>
          </p>
        )}

        {/* The optional request. Framed as "if you know" so nobody feels they
            must answer — see the note in the component docstring. */}
        <div className="mt-7 rounded-lg border border-border bg-card p-4 text-left">
          <label
            htmlFor="requested-role"
            className="text-xs font-semibold uppercase tracking-wide text-muted-foreground"
          >
            If you know what you need (optional)
          </label>
          <select
            id="requested-role"
            value={role}
            onChange={(e) => { setRole(e.target.value); setSent(false); }}
            className="mt-2 h-9 w-full rounded-lg border border-input bg-background px-2 text-sm outline-none focus:ring-2 focus:ring-ring"
          >
            <option value="">Not sure / leave it to my administrator</option>
            {REQUESTABLE_ROLES.map((r) => (
              <option key={r.value} value={r.value}>{r.label}</option>
            ))}
          </select>
          <Input
            value={note}
            onChange={(e) => { setNote(e.target.value); setSent(false); }}
            placeholder="Anything that helps — team, manager, what you'll be doing"
            className="mt-2 h-9 text-sm"
            maxLength={1000}
          />
          <Button
            size="sm"
            className="mt-3 w-full"
            // Never disabled on an empty value: sending nothing is a valid
            // answer here ("not sure"), and it still tells the admin somebody
            // is waiting. Disabled only while a request is in flight.
            disabled={saving}
            onClick={() => void submit()}
          >
            {sent ? (
              <><Check className="mr-2 h-3.5 w-3.5" aria-hidden="true" /> Sent</>
            ) : (
              saving ? 'Sending…' : 'Send to my administrator'
            )}
          </Button>
        </div>

        <div className="mt-6 flex items-center justify-center gap-2">
          <Button variant="outline" size="sm" onClick={() => window.location.reload()}>
            <RefreshCcw className="mr-2 h-3.5 w-3.5" aria-hidden="true" />
            Check again
          </Button>
          <Button variant="ghost" size="sm" onClick={() => void logout()}>
            <LogOut className="mr-2 h-3.5 w-3.5" aria-hidden="true" />
            Sign out
          </Button>
        </div>
      </div>
    </div>
  );
};

export default RolePendingWall;
