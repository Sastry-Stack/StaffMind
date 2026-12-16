/**
 * The small pill after an account's name: **Followed** (someone followed the
 * company by hand) or **Watched** (the 6-hourly news watch checks it because
 * the account has an open requirement, lead or opportunity).
 *
 * The state is the server's (`GET /research/accounts/status`, the same clauses
 * the watch itself uses) — this component never works it out. No status means
 * no pill: an account researched once but not watched is not being checked for
 * news, and saying "watched" about it would be untrue.
 *
 * Callers fetch the status only while `useResearchEnabled()` is true, so a
 * recruiter, a Services user, or an org with research off never sees one.
 * Clicking opens Following; on a list row it does not also open the row.
 */
import { Link } from 'react-router-dom';
import { Eye } from 'lucide-react';

import { Tooltip, TooltipContent, TooltipTrigger } from '@/components/ui/tooltip';
import { Research, type AccountResearchStatus, type AccountResearchStatusMap } from '@/lib/api/endpoints';
import { cn } from '@/lib/utils';

import { shortDate } from './format';

const REASON: Record<AccountResearchStatus['reason'], string> = {
  followed: 'Followed',
  open_requirement: 'It has an open opportunity',
  open_lead: 'It has an open lead',
  open_opportunity: 'It has an open opportunity',
};

/** The sentence behind the pill, in one place so the list and page agree. */
export const followPillWhy = (s: AccountResearchStatus): string => {
  if (s.state === 'followed') {
    const who = s.followed_by ? ` by ${s.followed_by}` : '';
    const when = s.followed_at ? `, ${shortDate(s.followed_at)}` : '';
    return `Followed${who}${when}. Checked for news every 6 hours.`;
  }
  return `${REASON[s.reason]}, so it is checked for news every 6 hours.`;
};

export const FollowPill = ({ status, className }: { status?: AccountResearchStatus | null; className?: string }) => {
  if (!status) return null;
  const followed = status.state === 'followed';
  return (
    <Tooltip delayDuration={150}>
      <TooltipTrigger asChild>
        <Link
          to="/following"
          onClick={(e) => e.stopPropagation()}
          data-testid="follow-pill"
          aria-label={`${followed ? 'Followed' : 'Watched'}: ${followPillWhy(status)}`}
          className={cn(
            'inline-flex shrink-0 items-center gap-1 rounded-full border px-2 py-0.5 text-xs font-medium',
            followed
              ? 'border-primary/30 bg-primary/10 text-primary hover:bg-primary/15'
              : 'border-border bg-muted text-muted-foreground hover:bg-accent',
            className,
          )}
        >
          <Eye aria-hidden className="h-3 w-3" />
          {followed ? 'Followed' : 'Watched'}
        </Link>
      </TooltipTrigger>
      <TooltipContent side="top" className="max-w-64 text-xs leading-relaxed">
        {followPillWhy(status)}
      </TooltipContent>
    </Tooltip>
  );
};

export default FollowPill;

/** The status for a page of accounts, or `{}` — never a thrown error. A pill
 *  is a hint beside a name; a failed request must not take the list with it. */
export const fetchFollowStatus = async (
  ids: string[], researchOn: boolean,
): Promise<AccountResearchStatusMap> => {
  if (!researchOn || ids.length === 0) return {};
  try {
    return await Research.accountStatus(ids);
  } catch {
    return {};
  }
};
