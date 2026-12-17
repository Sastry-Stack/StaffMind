import { Link } from 'react-router-dom';

import type { BriefFact, BriefKind, BriefOut } from '@/lib/api/endpoints';

import { BriefCard, cardActionClass } from './BriefCard';
import { RECORD_NOUN, recordHref } from './format';
import { RecordResearchRow } from './RecordResearchRow';

export const AboutCompanyCard = ({ kind, recordId, about, onUseThis, busyField = null, runNote = null, accountId = null }: {
  kind: BriefKind;
  recordId: string;
  about: BriefOut['about_company'];
  onUseThis: (fact: BriefFact) => void;
  busyField?: string | null;
  runNote?: string | null;
  accountId?: string | null;
}) => {
  const [ownerKind, ownerId] = kind !== 'accounts' && accountId ? ['accounts' as const, accountId] : [kind, recordId];
  const noun = RECORD_NOUN[ownerKind];
  return (
    <BriefCard
      title="About the company"
      action={<Link to={recordHref(ownerKind, ownerId)} className={cardActionClass}>{`Open the ${noun}`}</Link>}
    >
      {about.ask_for_website && (
        <div role="status" className="mb-3 rounded-lg border border-amber-500/40 bg-amber-500/10 px-3 py-2 text-xs leading-relaxed text-foreground">
          <p>{runNote ?? `Several registered companies share this name. Add the company's website to the ${noun} to tell them apart.`}</p>
          <p className="mt-1 text-muted-foreground">
            {`Nothing was researched against a guess. Add the website on the ${noun}, then Check again now.`}
          </p>
        </div>
      )}
      <div>
        {about.rows.map((row) => (
          <RecordResearchRow key={row.field} row={row} onUseThis={onUseThis} busy={busyField === row.field} />
        ))}
      </div>
      {about.not_found.length > 0 && (
        <p className="mt-3 text-xs leading-relaxed text-muted-foreground">
          <span className="font-medium text-foreground">Looked for, not found:</span>{' '}
          <span>{about.not_found.join(' · ')}</span>
        </p>
      )}
    </BriefCard>
  );
};

export default AboutCompanyCard;
