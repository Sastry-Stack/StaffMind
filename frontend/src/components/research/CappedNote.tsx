/**
 * The cap is reached: said on screen in the ledger's own words (org budget or
 * this company's cap), so a brief that stopped short never reads as complete.
 */
import type { BriefOut } from '@/lib/api/endpoints';

export const CappedNote = ({ capped }: { capped: NonNullable<BriefOut['capped']> }) => (
  <p
    role="status"
    data-scope={capped.scope}
    className="rounded-lg border border-amber-500/40 bg-amber-500/10 px-3 py-2 text-sm text-amber-800 dark:text-amber-300"
  >
    {capped.message}
  </p>
);

export default CappedNote;
