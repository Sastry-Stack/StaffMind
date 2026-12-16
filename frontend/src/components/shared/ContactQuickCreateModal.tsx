import { useEffect, useState } from 'react';
import { toast } from 'sonner';

import { Dialog, DialogContent, DialogHeader, DialogTitle } from '@/components/ui/dialog';
import { Contacts as ContactsApi } from '@/lib/api/endpoints';
import { toContact } from '@/lib/api/adapters';
import type { Contact } from '@/lib/types';
import { formatApiError } from '@/lib/api/formatError';
import { FieldError } from '@/components/shared/FieldError';
import { useFieldGuard } from '@/lib/forms/useFieldGuard';
import { cn } from '@/lib/utils';

/**
 * ContactQuickCreateModal — the ONE inline "+ New contact" (first/last + email).
 *
 * Every "+ New contact" affordance (Opportunity create, etc.) reuses this;
 * there is no per-call-site re-implementation (CLAUDE.md rule 12), matching the
 * account/offering quick-creates. A contact always belongs to an account, so
 * the caller passes the selected `accountId`; the full contact form (roles,
 * phone, title, …) lives on the Contacts page — this is the light inline path.
 *
 * shadcn Dialog (rule 10) — later-mounted Dialogs render on top, so this stacks
 * correctly above the create modal/wizard it's opened from.
 */
const inp = 'w-full rounded-lg border border-border bg-background px-3 py-2 text-sm outline-none focus:border-primary';
const lbl = 'text-xs font-medium text-muted-foreground mb-1 block';

export const ContactQuickCreateModal = ({
  open, onClose, onCreated, accountId, accountName, initial,
}: {
  open: boolean;
  onClose: () => void;
  /** Fires with the fresh contact (already adapted) so the caller can select it. */
  onCreated: (contact: Contact) => void;
  /** The account the new contact belongs to (required — a contact has no home without it). */
  accountId: string;
  /** Optional display name for the account, shown as context. */
  accountName?: string;
  /** Values to start from (a person research found: Add as a contact). A
   *  `title` here also shows the Title field, so the prefilled value is
   *  visible and editable, never sent unseen. */
  initial?: { firstName?: string; lastName?: string; title?: string };
}) => {
  const [firstName, setFirstName] = useState('');
  const [lastName, setLastName] = useState('');
  const [email, setEmail] = useState('');
  const [title, setTitle] = useState('');
  const showTitle = initial?.title !== undefined;
  const [saving, setSaving] = useState(false);
  const guard = useFieldGuard<'firstName' | 'lastName' | 'email'>();

  useEffect(() => {
    if (open) {
      setFirstName(initial?.firstName ?? '');
      setLastName(initial?.lastName ?? '');
      setEmail('');
      setTitle(initial?.title ?? '');
    }
    // Reset on open only; `initial` is read at that moment.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open]);

  const submit = async () => {
    const fn = firstName.trim();
    const ln = lastName.trim();
    const em = email.trim();
    if (!fn) return guard.block('firstName', 'First name is required.');
    if (!ln) return guard.block('lastName', 'Last name is required.');
    if (!em) return guard.block('email', 'Email is required.');
    // No field to point at — the account is chosen by the CALLER, not here.
    if (!accountId) { toast.error('Pick an account before adding a contact.'); return; }
    guard.clear();
    setSaving(true);
    try {
      const body: Record<string, unknown> = {
        first_name: fn,
        last_name: ln,
        email: em,
        account_id: accountId,
      };
      if (showTitle && title.trim()) body.title = title.trim();
      const contact = toContact(await ContactsApi.create(body) as Record<string, unknown>);
      toast.success(`Contact "${contact.name}" created`);
      onCreated(contact);
      onClose();
    } catch (err) {
      toast.error(formatApiError(err, 'Failed to create contact'));
    } finally {
      setSaving(false);
    }
  };

  return (
    <Dialog open={open} onOpenChange={(o) => { if (!o) onClose(); }}>
      <DialogContent className="sm:max-w-sm">
        <DialogHeader>
          <DialogTitle className="text-sm font-bold">New contact</DialogTitle>
        </DialogHeader>
        <div className="space-y-3">
          {accountName && (
            <p className="text-xs text-muted-foreground">
              At <span className="font-medium text-foreground">{accountName}</span>.
            </p>
          )}
          <div className="grid grid-cols-2 gap-3">
            <div>
              <label className={lbl}>First name *</label>
              <input value={firstName} autoFocus onChange={(e) => setFirstName(e.target.value)}
                placeholder="Jane" {...guard.mark('firstName')}
                className={cn(inp, guard.bad('firstName'))} />
              <FieldError guard={guard} field="firstName" />
            </div>
            <div>
              <label className={lbl}>Last name *</label>
              <input value={lastName} onChange={(e) => setLastName(e.target.value)}
                placeholder="Doe" {...guard.mark('lastName')}
                className={cn(inp, guard.bad('lastName'))} />
              <FieldError guard={guard} field="lastName" />
            </div>
          </div>
          <div>
            <label className={lbl}>Email *</label>
            <input type="email" value={email} onChange={(e) => setEmail(e.target.value)}
              placeholder="jane@company.com" {...guard.mark('email')}
              className={cn(inp, guard.bad('email'))} />
            <FieldError guard={guard} field="email" />
          </div>
          {showTitle && (
            <div>
              <label className={lbl}>Title</label>
              <input value={title} onChange={(e) => setTitle(e.target.value)} className={inp} />
            </div>
          )}
          <p className="text-xs text-muted-foreground">
            {showTitle ? "Add phone and role from the contact's page later." : "Add title, phone, and role from the contact's page later."}
          </p>
        </div>
        <div className="mt-4 flex justify-end gap-2">
          <button onClick={onClose} disabled={saving} className="rounded-lg border border-border px-3 py-1.5 text-sm hover:bg-accent">Cancel</button>
          <button onClick={submit} disabled={saving || !firstName.trim() || !lastName.trim() || !email.trim() || !accountId}
            className="rounded-lg gradient-primary px-3 py-1.5 text-sm font-medium text-primary-foreground disabled:opacity-50">
            {saving ? 'Creating…' : 'Create contact'}
          </button>
        </div>
      </DialogContent>
    </Dialog>
  );
};

export default ContactQuickCreateModal;
