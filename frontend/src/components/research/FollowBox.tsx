/**
 * Follow: one box for a company (name or website) or a person (their LinkedIn
 * page). The server decides what was typed and whether it matches a
 * record; a match joins the two, otherwise the subject is followed on its own
 * until someone adds it. An empty Follow is answered on the field (rule 12),
 * never by a grey button.
 */
import { useState } from 'react';
import { Loader2 } from 'lucide-react';
import { toast } from 'sonner';

import { Button } from '@/components/ui/button';
import { FieldError } from '@/components/shared/FieldError';
import { Research, type FollowedSubject } from '@/lib/api/endpoints';
import { formatApiError } from '@/lib/api/formatError';
import { useFieldGuard } from '@/lib/forms/useFieldGuard';
import { cn } from '@/lib/utils';

import { RECORD_NOUN } from './format';

/** A plain name is always read as a company; a person is followed by their LinkedIn page (R23). */
export const FOLLOW_PROMPT = "A company name or website, or a person's LinkedIn page";

const followedMessage = (s: FollowedSubject) =>
  s.record
    ? `Following ${s.display_name}; joined to the ${RECORD_NOUN[s.record.kind]} of that name.`
    : `Following ${s.display_name}.`;

export const FollowBox = ({ onFollowed }: { onFollowed: (subject: FollowedSubject) => void }) => {
  const [query, setQuery] = useState('');
  const [saving, setSaving] = useState(false);
  const guard = useFieldGuard<'query'>();

  const submit = async () => {
    const q = query.trim();
    if (!q) return guard.block('query', "Type a company name or website, or a person's LinkedIn page.");
    guard.clear();
    setSaving(true);
    try {
      const subject = await Research.follow(q);
      toast.success(followedMessage(subject));
      setQuery('');
      onFollowed(subject);
    } catch (err) {
      toast.error(formatApiError(err, 'Could not follow that'));
    } finally {
      setSaving(false);
    }
  };

  return (
    <form
      className="flex flex-col gap-1.5"
      onSubmit={(e) => { e.preventDefault(); void submit(); }}
    >
      <div className="flex flex-col gap-2 sm:flex-row">
        <input
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          placeholder={FOLLOW_PROMPT}
          aria-label={FOLLOW_PROMPT}
          maxLength={500}
          {...guard.mark('query')}
          className={cn(
            'h-9 w-full rounded-lg border border-input bg-background px-3 text-sm outline-none focus:ring-2 focus:ring-ring sm:max-w-xl',
            guard.bad('query'),
          )}
        />
        <Button type="submit" size="sm" className="h-9" disabled={saving}>
          {saving && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
          Follow
        </Button>
      </div>
      <FieldError guard={guard} field="query" />
    </form>
  );
};

export default FollowBox;
