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
  role: StaffingRole | null | undefined;
  onSaved: () => void;
}) => {
  const [chosen, setChosen] = useState<string[]>([]);
  const [people, setPeople] = useState<EntityOption[]>([]);
  const [loading, setLoading] = useState(false);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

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
          <button type="button" onClick={submit} disabled={busy}
            className="inline-flex items-center gap-1.5 rounded-lg gradient-primary px-4 py-2 text-sm font-medium text-primary-foreground shadow-glow disabled:opacity-50">
            {busy ? <><Loader2 className="h-3.5 w-3.5 animate-spin" /> Saving…</> : 'Save team'}
          </button>
        </div>
      </DialogContent>
    </Dialog>
  );
};
