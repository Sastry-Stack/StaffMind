/**
 * ContactEditDrawer — self-fetching wrapper around CreateContactModal so
 * the Contacts grid's row-action "Edit details" can open it with just a
 * contactId (the grid row only carries summary columns, not every editable
 * field — same reasoning as AccountEditDrawer/LeadEditDrawer). The Contact
 * record page also renders this now instead of holding the full Contact
 * object itself (CLAUDE.md rule 12 — one edit entry point, two callers).
 *
 * CreateContactModal itself is untouched (rule: preserve the bespoke
 * account/owner pickers as-is — that debt is tracked separately).
 */
import { useEffect, useState } from 'react';
import { toast } from 'sonner';

import { useAuth } from '@/contexts/AuthContext';
import { isManagerPlus } from '@/lib/roles';
import {
  Contacts as ContactsApi,
  Users as UsersApi,
  Accounts as AccountsApi,
  type UserDirectoryItem,
  type RemoteRecord,
} from '@/lib/api/endpoints';
import { toContact } from '@/lib/api/adapters';
import { formatApiError } from '@/lib/api/formatError';
import type { Contact } from '@/lib/types';
import { CreateContactModal } from './CreateContactModal';
import { normalizeUrl, type AccountPickerItem } from './contactFormShared';

export const ContactEditDrawer = ({
  open, contactId, defaultOwnerId, onClose, onSaved,
}: {
  open: boolean;
  contactId: string | null;
  defaultOwnerId: string | null;
  onClose: () => void;
  onSaved: (updated: Contact) => void;
}) => {
  const [contact, setContact] = useState<Contact | null>(null);
  const [accounts, setAccounts] = useState<AccountPickerItem[] | null>(null);
  const [loadingAccounts, setLoadingAccounts] = useState(false);
  const { user } = useAuth();
  const [users, setUsers] = useState<UserDirectoryItem[] | null>(null);
  const [loadingUsers, setLoadingUsers] = useState(false);

  useEffect(() => {
    if (!open || !contactId) {
      setContact(null);
      return;
    }
    let cancelled = false;
    ContactsApi.get(contactId)
      .then((r) => { if (!cancelled) setContact(toContact(r as Record<string, unknown>)); })
      .catch((err) => {
        if (cancelled) return;
        toast.error(formatApiError(err, 'Failed to load contact'));
        onClose();
      });
    return () => { cancelled = true; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, contactId]);

  useEffect(() => {
    if (!open || accounts || loadingAccounts) return;
    let cancelled = false;
    setLoadingAccounts(true);
    AccountsApi.list({ page_size: 200 })
      .then((resp) => {
        if (cancelled) return;
        const items = ((resp as { items?: RemoteRecord[] })?.items ?? []).map((r) => ({
          id: String(r.id ?? ''),
          name: String(r.name ?? ''),
          domain: typeof r.domain === 'string' ? r.domain : null,
          region_name: typeof r.region_name === 'string' ? r.region_name : null,
          industry: typeof r.industry === 'string' ? r.industry : null,
        })).filter((a) => a.id && a.name);
        setAccounts(items);
      })
      .catch(() => { if (!cancelled) toast.error('Failed to load accounts'); })
      .finally(() => { if (!cancelled) setLoadingAccounts(false); });
    return () => { cancelled = true; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open]);

  // WHO MAY REASSIGN. Mirrors the server: `ContactService.update` requires
  // sales_manager+ to change `owner_user_id`, and `/users/directory` is gated
  // to the same class of role.
  //
  // DO NOT ASK FOR WHAT THIS ROLE MAY NOT READ. A rep used to get a red
  // "Failed to load user directory" every time they opened this drawer — a
  // correct 403, for a picker they could not have used anyway, reported twice
  // as a bug because an error toast reads as breakage rather than as a rule.
  // The fetch is no longer attempted and the field says plainly why it is
  // locked. The toast that remains below is for a GENUINE failure: a manager
  // who may read the directory and still did not get it.
  const canReassign = isManagerPlus(user?.role);

  useEffect(() => {
    if (!open || !canReassign || users || loadingUsers) return;
    let cancelled = false;
    setLoadingUsers(true);
    // suppressErrorToast: this component shows its own specific message, and
    // without the flag a failure would stack the generic global toast on top.
    UsersApi.directory(undefined, { suppressErrorToast: true })
      .then((list) => { if (!cancelled) setUsers(list ?? []); })
      .catch(() => { if (!cancelled) toast.error('Failed to load user directory'); })
      .finally(() => { if (!cancelled) setLoadingUsers(false); });
    return () => { cancelled = true; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, canReassign]);

  const [saving, setSaving] = useState(false);
  const handleSubmit = async (e: React.FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    if (!contact || saving) return;
    setSaving(true);
    const fd = new FormData(e.currentTarget);
    const firstName = (fd.get('first_name') as string || '').trim();
    const lastName  = (fd.get('last_name')  as string || '').trim();
    const email     = (fd.get('email')      as string || '').trim();
    const accountId = (fd.get('account_id') as string || '').trim();
    const title     = (fd.get('title')      as string || '').trim();
    const phone     = (fd.get('phone')      as string || '').trim();
    const role      = (fd.get('role')       as string || 'user') as Contact['role'];
    const ownerId          = (fd.get('owner_user_id')     as string || '').trim();
    const lifecycleStage   = (fd.get('lifecycle_stage')   as string || '').trim();
    const leadStatus        = (fd.get('lead_status')       as string || '').trim();
    const preferredChannel = (fd.get('preferred_channel') as string || '').trim();
    const lastInteractionStr = (fd.get('last_interaction_at') as string || '').trim();

    if (!firstName || !lastName || !email || !accountId) {
      toast.error('First name, last name, email, and account are required.');
      setSaving(false);
      return;
    }
    try {
      const body: Record<string, unknown> = {
        account_id: accountId, first_name: firstName, last_name: lastName, email,
        phone: phone || null,
        title: title || null,
        linkedin_url: normalizeUrl(fd.get('linkedin_url') as string),
        notes: (fd.get('notes') as string || '').trim() || null,
        is_primary: fd.getAll('is_primary').includes('true'),
      };
      // The role flags go ONLY when the select actually moved.
      //
      // `role` is one radio over two independent booleans, and the account
      // page's own "Add contact" form can set BOTH. Sending them on every
      // save meant correcting a phone number silently cleared whichever flag
      // the radio does not represent. PATCH treats an omitted key as
      // untouched, so an unchanged select now changes nothing.
      if (role !== (contact.role ?? 'user')) {
        body.is_decision_maker = role === 'decision-maker';
        body.is_influencer = role === 'influencer';
      }
      if (ownerId) body.owner_user_id = ownerId;
      if (lifecycleStage) body.lifecycle_stage = lifecycleStage;
      if (leadStatus) body.lead_status = leadStatus;
      if (preferredChannel) body.preferred_channel = preferredChannel;
      if (lastInteractionStr) {
        const d = new Date(lastInteractionStr);
        if (!Number.isNaN(d.getTime())) body.last_interaction_at = d.toISOString();
      }
      const saved = await ContactsApi.update(contact.id, body);
      onSaved(toContact(saved as Record<string, unknown>));
      toast.success('Contact updated');
      onClose();
    } catch (err) {
      toast.error(formatApiError(err, 'Failed to update contact'));
    } finally {
      setSaving(false);
    }
  };

  if (!open || !contact) return null;

  return (
    <CreateContactModal
      submitting={saving}
      source={contact}
      isEdit
      accounts={accounts}
      loadingAccounts={loadingAccounts}
      users={users}
      loadingUsers={loadingUsers}
      ownerLockedReason={
        canReassign ? null : 'Only a manager can change who owns a contact.'
      }
      defaultOwnerId={defaultOwnerId}
      onClose={onClose}
      onSubmit={handleSubmit}
    />
  );
};

export default ContactEditDrawer;
