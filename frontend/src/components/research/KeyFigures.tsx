import type { BriefKeyFigure } from '@/lib/api/endpoints';

import { keyFigureText } from './format';
import { SourceLink } from './SourceLink';

export const KeyFigures = ({ figures }: { figures: BriefKeyFigure[] }) => {
  if (figures.length === 0) return null;
  return (
    <dl
      className="grid max-w-3xl grid-cols-1 gap-3 sm:grid-cols-3 sm:gap-0 sm:divide-x sm:divide-border"
      data-testid="key-figures"
    >
      {figures.map((f) => (
        <div key={f.field} data-key={f.field} className="flex min-w-0 flex-col gap-0.5 sm:px-4 sm:first:pl-0">
          <dt className="text-xs font-medium uppercase tracking-wide text-muted-foreground">{f.label}</dt>
          <dd className="text-base font-semibold text-foreground" title={f.value}>{keyFigureText(f)}</dd>
          {keyFigureText(f) !== f.value && (
            <dd className="truncate text-xs text-muted-foreground" title={f.value}>{f.value}</dd>
          )}
          <dd><SourceLink source={f.source} compact /></dd>
        </div>
      ))}
    </dl>
  );
};

export default KeyFigures;
