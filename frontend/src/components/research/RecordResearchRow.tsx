/**
 * One About-the-company row: what the record says first, what research found
 * beneath. The two are never merged; when they agree the row says so in one
 * line, and Use this appears only where the server says the record has a field
 * for it and the two differ (`use_this`).
 */
import { Loader2 } from 'lucide-react';

import type { BriefFact, BriefRow } from '@/lib/api/endpoints';

import { cardActionClass } from './BriefCard';
import { SourceLink } from './SourceLink';

/** Record / Research tag | value taking the rest of the width (the comp's
 *  three columns: label | tag | value). `minmax(0, 1fr)` lets the value
 *  column shrink and wrap instead of pushing the card wider than its border. */
const Line = ({ label, children }: { label: 'Record' | 'Research'; children: React.ReactNode }) => (
  <div data-line={label} className="grid grid-cols-[4.5rem_minmax(0,1fr)] items-baseline gap-x-3">
    <span className="text-xs text-muted-foreground">{label}</span>
    <div className="min-w-0 break-words text-sm text-foreground">{children}</div>
  </div>
);

export const RecordResearchRow = ({ row, onUseThis, busy = false }: {
  row: BriefRow;
  onUseThis: (fact: BriefFact) => void;
  /** This row's Use this is in flight. */
  busy?: boolean;
}) => {
  const { research } = row;
  // A row with nothing on either side still says the record is empty, so the
  // row never renders as a bare label.
  const showRecord = row.record_value !== null || row.use_this || research === null;
  return (
    <div className="grid gap-1 border-b border-border py-2.5 pr-2 last:border-b-0 sm:grid-cols-[8rem_minmax(0,1fr)] sm:gap-x-4">
      <div className="pt-0.5 text-xs font-medium text-muted-foreground">{row.label}</div>
      <div className="flex min-w-0 flex-col gap-1.5">
        {row.same ? (
          <Line label="Record">
            <span>{row.record_value}</span>{' '}
            <span className="text-xs text-muted-foreground">matches the research</span>
          </Line>
        ) : (
          <>
            {showRecord && (
              <Line label="Record">
                {row.record_value !== null ? (
                  <>
                    <span>{row.record_value}</span>
                    {row.record_by && <>{' '}<span className="text-xs text-muted-foreground">{row.record_by}</span></>}
                  </>
                ) : (
                  <span className="text-muted-foreground">Empty</span>
                )}
              </Line>
            )}
            {research && (
              <Line label="Research">
                <span>{research.value}</span>
                {row.use_this && (
                  <button
                    type="button"
                    onClick={() => onUseThis(research)}
                    disabled={busy}
                    className={`${cardActionClass} ml-2 align-baseline`}
                  >
                    {busy && <Loader2 className="h-3 w-3 animate-spin" />} Use this
                  </button>
                )}
                <div><SourceLink source={research.source} /></div>
              </Line>
            )}
          </>
        )}
      </div>
    </div>
  );
};

export default RecordResearchRow;
