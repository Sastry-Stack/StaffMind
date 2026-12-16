/**
 * At a glance: the fixed things for the brief's kind (four on an account's,
 * whose size and results sit under the name; five elsewhere), each with its
 * source.
 * An empty slot says what was looked for ("Looked for, not found: …"); before
 * anything has been looked for, the server sends no `looked_for` and the slot
 * says only that it has not been checked — never "not found".
 */
import type { BriefSlot } from '@/lib/api/endpoints';

import { BriefCard, Tag } from './BriefCard';
import { SourceLink } from './SourceLink';

const LG_COLS: Record<number, string> = { 4: 'lg:grid-cols-4', 5: 'lg:grid-cols-5' };

export const AtAGlanceStrip = ({ slots }: { slots: BriefSlot[] }) => (
  <BriefCard title="At a glance">
    <div className={`grid gap-x-6 gap-y-4 sm:grid-cols-2 ${LG_COLS[slots.length] ?? 'lg:grid-cols-5'}`}>
      {slots.map((s) => (
        <div key={s.key} data-testid="glance-slot" data-key={s.key} className="flex min-w-0 flex-col gap-1">
          <span className="text-xs font-medium uppercase tracking-wide text-muted-foreground">{s.label}</span>
          {s.value ? (
            <span className="text-sm text-foreground">
              {s.new && <><Tag tone="new">New</Tag>{' '}</>}
              {s.likely && <><Tag>Likely</Tag>{' '}</>}
              {s.value}
            </span>
          ) : (
            <span className="text-sm text-muted-foreground">{s.looked_for ?? 'Not checked yet'}</span>
          )}
          {s.source && <SourceLink source={s.source} />}
        </div>
      ))}
    </div>
  </BriefCard>
);

export default AtAGlanceStrip;
