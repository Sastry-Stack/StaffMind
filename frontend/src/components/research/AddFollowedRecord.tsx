/**
 * Add a followed-only subject to our records — the one action the Following
 * feed and both Following tables offer for something we follow but do not hold.
 *
 * A company opens the shared AccountQuickCreateModal with its name filled in;
 * a person opens the shared ContactQuickCreateModal with their name split into
 * first and last. A contact cannot exist without an account, and a followed
 * person carries none, so the person path first asks which account they are at
 * (the shared AccountPicker) before the contact form opens. No create form is
 * re-implemented here (rule 12). The quick-create forms carry no website or
 * LinkedIn page, so the create-time join may not recognise the subject: once the
 * record exists, this names the pair to the server (`Research.join`, R22), which
 * joins them and replaces any subject the create made for the record before its
 * run starts — one company or person, paid for once. `onAdded` lets the caller
 * read the list again.
 */
import { useState } from 'react';
import { toast } from 'sonner';

import { AccountPicker } from '@/components/pickers';
import { AccountQuickCreateModal } from '@/components/shared/AccountQuickCreateModal';
import { ContactQuickCreateModal } from '@/components/shared/ContactQuickCreateModal';
import { Button } from '@/components/ui/button';
import { Dialog, DialogContent, DialogHeader, DialogTitle } from '@/components/ui/dialog';
import { Research } from '@/lib/api/endpoints';
import { formatApiError } from '@/lib/api/formatError';
import { useFieldGuard } from '@/lib/forms/useFieldGuard';
import { FieldError } from '@/components/shared/FieldError';
import { cn } from '@/lib/utils';

import { cardActionClass } from './BriefCard';
import { splitName } from './format';

export const AddFollowedRecord = ({ subjectId, name, kind, onAdded }: {
  /** The followed subject the new record is made from. */
  subjectId: string;
  name: string;
  kind: 'company' | 'person';
  onAdded?: () => void;
}) => {
  const [step, setStep] = useState<'closed' | 'account' | 'pick' | 'contact'>('closed');
  const [account, setAccount] = useState<{ id: string; name: string } | null>(null);
  const guard = useFieldGuard<'account'>();
  const close = () => { setStep('closed'); setAccount(null); guard.clear(); };
  const added = async (recordKind: 'accounts' | 'contacts', recordId: string) => {
    close();
    try {
      const out = await Research.join(subjectId, { kind: recordKind, record_id: recordId });
      // Not joining is an answer, not a failure: say it once, plainly.
      if (!out.joined && out.reason) toast(out.reason);
    } catch (err) {
      toast.error(formatApiError(err, 'The new record could not be joined to what you follow'));
    } finally {
      onAdded?.();
    }
  };

  if (kind === 'company') {
    return (
      <>
        <button type="button" className={cardActionClass} onClick={() => setStep('account')}>
          Add as an account
        </button>
        <AccountQuickCreateModal
          open={step === 'account'}
          initialName={name}
          onClose={close}
          onCreated={(account) => { void added('accounts', account.id); }}
        />
      </>
    );
  }

  const next = () => {
    if (!account) return guard.block('account', `Pick the account ${name} is at.`);
    guard.clear();
    setStep('contact');
  };

  return (
    <>
      <button type="button" className={cardActionClass} onClick={() => setStep('pick')}>
        Add as a contact
      </button>
      <Dialog open={step === 'pick'} onOpenChange={(o) => { if (!o) close(); }}>
        <DialogContent className="sm:max-w-sm">
          <DialogHeader>
            <DialogTitle className="text-sm font-bold">Which account is {name} at?</DialogTitle>
          </DialogHeader>
          <div {...guard.markGroup('account')} className={cn(guard.badGroup('account'))}>
            <AccountPicker
              value={account?.id ?? ''}
              onChange={(id, opt) => setAccount(id ? { id, name: opt?.label ?? '' } : null)}
            />
          </div>
          <FieldError guard={guard} field="account" />
          <p className="text-xs text-muted-foreground">
            A contact belongs to an account. Add the company as an account first if it is not one yet.
          </p>
          <div className="mt-2 flex justify-end gap-2">
            <Button variant="outline" size="sm" onClick={close}>Cancel</Button>
            <Button size="sm" onClick={next}>Next</Button>
          </div>
        </DialogContent>
      </Dialog>
      <ContactQuickCreateModal
        open={step === 'contact' && account !== null}
        accountId={account?.id ?? ''}
        accountName={account?.name}
        initial={splitName(name)}
        onClose={close}
        onCreated={(contact) => { void added('contacts', contact.id); }}
      />
    </>
  );
};

export default AddFollowedRecord;
