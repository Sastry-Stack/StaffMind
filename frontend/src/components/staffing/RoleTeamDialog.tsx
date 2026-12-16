/**
 * RoleTeamDialog — who is working one ROLE (0105).
 *
 * Srikanth, 2026-11-30: "the recruiters get assigned roles, not the whole
 * requirement… one position gets assigned to multiple recruiters."
 *
 * So the team is per ROLE, and it is a SET: several recruiters work one role
 * and one recruiter carries several. The table behind it (`role_assignments`)
 * and the endpoint have existed since 0105 — this is the screen that was
 * missing, which meant an assignment could only be made by calling the API.
 *
 * Why the body is the whole set, not "add Ben": the endpoint is a PUT whose
 * body is every person on the role, so sending it twice leaves the same
 * state. That is also what the user is actually expressing — "these people
 * work this" — and it is the only shape that cannot drift from the checklist
 * they are looking at. The server computes the add/remove itself and audits
 * both lists by name.
 *
 * Reuses the ONE multi-select (`MultiSelectField`, rule 12) and the same
 * `/users/staffing-team` roster every other Staffing assignment uses, so a
 * person who can own a lead is a person who can be put on a role — one
 * answer to "who works here", not two.
 *
 * This is NOT who closed a seat. That is the position's own `decided_by`, set
 * when somebody marks it won or lost, and the two are deliberately different
 * facts: assignment says "you are on this", the decision says "you closed
 * this".
 */
import { useEffect, useState } from 'react';
import { Loader2 } from 'lucide-react';
import { toast } from 'sonner';

import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from '@/components/ui/dialog';
import { MultiSelectField } from '@/components/shared/MultiSelectField';
import type { EntityOption } from '@/components/pickers';
import { Staffing, type StaffingRole } from '@/lib/api/endpoints';
import { formatApiError } from '@/lib/api/formatError';
import { STAFFING_ROLE_LABEL } from './staffingShared';

export const RoleTeamDialog = ({
  open, onClose, requirementId, role, onSaved,
}: {
  open: boolean;
  onClose: () => void;
  requirementId: string;
  /** The role whose team is being set. Null while no dialog is open. */
  role: StaffingRole | null | undefined;
  onSaved: () => void;
}) => {
  const [chosen, setChosen] = useState<string[]>([]);
  const [people, setPeople] = useState<EntityOption[]>([]);
  const [loading, setLoading] = useState(false);
  // An empty roster and a roster we could not ASK for read identically on
  // screen and mean opposite things, so the failure is carried separately and
  // said out loud (MultiSelectField renders it in place of the list).
  const [loadError, setLoadError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  // Reopen on the role's CURRENT team, not on whatever was last edited: the
  // dialog is mounted once and reused for every role on the page.
  useEffect(() => {
    if (!open) return;
    setChosen((role?.assignees ?? []).map((a) => a.user_id));
    setBusy(false);
    setLoading(true);
    setLoadError(null);
    let live = true;
    Staffing.team()
      .then((rows) => {
        if (!live) return;
        setPeople(rows.map((u) => ({
          id: u.id, label: u.name, hint: STAFFING_ROLE_LABEL[u.role] ?? u.role,
        })));
      })
      .catch((err) => {
        // The reason comes from the server where it has one; the sentence
        // around it is ours, because `formatApiError` alone can hand back a
        // bare transport message ("Network Error") that never says what
        // failed to load.
        if (live) {
          setLoadError(`The team could not be loaded — ${formatApiError(err, 'try again in a moment')}`);
        }
      })
      .finally(() => { if (live) setLoading(false); });
    return () => { live = false; };
  }, [open, role]);

  const submit = async () => {
    if (!role) return;
    setBusy(true);
    try {
      await Staffing.assignRole(requirementId, role.id, chosen);
      toast.success(
        chosen.length === 0
          ? `Nobody is on ${role.title} now`
          : `${chosen.length} ${chosen.length === 1 ? 'person' : 'people'} on ${role.title}`,
      );
      onSaved();
      onClose();
    } catch (err) {
      // The server refuses an owner outside Staffing, and a non-owner, in its
      // own words. Surface THAT rather than paraphrasing the rule just broken.
      toast.error(formatApiError(err, 'Could not save the team'));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Dialog open={open} onOpenChange={(o) => { if (!o && !busy) onClose(); }}>
      <DialogContent className="sm:max-w-lg">
        <DialogHeader>
          <DialogTitle>Team on {role?.title ?? 'this requirement'}</DialogTitle>
          <DialogDescription>
            Several people can work one requirement. Everyone picked here sees it on their Today board;
            taking someone off does not change any position they already closed.
          </DialogDescription>
        </DialogHeader>

        <label htmlFor="role-team" className="mb-1 block text-xs font-medium text-muted-foreground">
          Working this requirement
        </label>
        <MultiSelectField
          id="role-team"
          value={chosen}
          onChange={setChosen}
          options={people}
          loading={loading}
          error={loadError}
          placeholder="Nobody assigned yet"
          emptyMessage="No Talent Solutions users yet."
          maxChips={4}
          contentClassName="min-w-[20rem]"
          testid="picker-role-team"
        />

        <div className="mt-5 flex items-center justify-end gap-3 border-t border-border pt-4">
          <button type="button" onClick={onClose} disabled={busy}
            className="rounded-lg border border-border px-4 py-2 text-sm hover:bg-accent disabled:opacity-50">
            Cancel
          </button>
          {/* Never disabled on an empty selection: taking the last person off
              is a legitimate save, and a grey button would make an assignment
              made by mistake permanent (CLAUDE.md rule 12). */}
          <button type="button" onClick={submit} disabled={busy}
            className="inline-flex items-center gap-1.5 rounded-lg gradient-primary px-4 py-2 text-sm font-medium text-primary-foreground shadow-glow disabled:opacity-50">
            {busy ? <><Loader2 className="h-3.5 w-3.5 animate-spin" /> Saving…</> : 'Save team'}
          </button>
        </div>
      </DialogContent>
    </Dialog>
  );
};
