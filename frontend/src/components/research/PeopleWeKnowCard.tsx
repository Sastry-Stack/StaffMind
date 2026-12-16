/**
 * People we know there: our contacts at the company, each with the band their
 * own relationship-health score gives (the score is the contact's; this card
 * never computes a second one), then the leaders research names who are not
 * in our records yet — each with Add as a contact, which opens the ONE shared
 * contact quick-create prefilled with the name, title and this account.
 */
import { useState } from 'react';
import { Link } from 'react-router-dom';

import { ContactQuickCreateModal } from '@/components/shared/ContactQuickCreateModal';
import type { BriefPerson, BriefPersonFound } from '@/lib/api/endpoints';

import { BriefCard, cardActionClass } from './BriefCard';
import { BAND_LABELS, initials, shortDate, splitName } from './format';
import { SourceLink } from './SourceLink';

export const PeopleWeKnowCard = ({ people, found = [], accountId, accountName, onAdded }: {
  people: BriefPerson[];
  /** People research found who are not among our contacts. */
  found?: BriefPersonFound[];
  /** The account a found person is added to (Add as a contact needs it). */
  accountId?: string;
  accountName?: string;
  /** After a found person becomes a contact (the brief refetches). */
  onAdded?: () => void;
}) => {
  const [adding, setAdding] = useState<BriefPersonFound | null>(null);
  const meta = found.length > 0
    ? `${people.length} in our records, ${found.length} found`
    : `${people.length} in our records`;
  return (
    <BriefCard title="People we know there" meta={meta}>
      {people.length === 0 ? (
        <p className="text-sm text-muted-foreground">No contacts at this company in our records yet.</p>
      ) : (
        <ul className="flex flex-col divide-y divide-border">
          {people.map((p) => (
            <li key={p.contact_id} className="flex items-center gap-3 py-2">
              <span aria-hidden className="flex h-8 w-8 shrink-0 items-center justify-center rounded-full bg-muted text-xs font-semibold text-muted-foreground">
                {initials(p.name)}
              </span>
              <div className="min-w-0 flex-1">
                <Link to={`/contacts?contact_id=${p.contact_id}`} className="text-sm font-medium text-foreground underline-offset-2 hover:underline">
                  {p.name}
                </Link>
                <div className="text-xs text-muted-foreground">
                  {[p.title, p.last_contact ? `last contact ${shortDate(p.last_contact)}` : 'never met'].filter(Boolean).join(' · ')}
                </div>
              </div>
              <span className="shrink-0 text-xs text-muted-foreground">{BAND_LABELS[p.relationship] ?? p.relationship}</span>
            </li>
          ))}
        </ul>
      )}

      {found.length > 0 && (
        <div className="mt-3 border-t border-border pt-3">
          <h3 className="mb-1 text-xs font-medium text-muted-foreground">Not in our records yet</h3>
          <ul className="flex flex-col divide-y divide-border">
            {found.map((p) => (
              <li key={p.name} data-run-id={p.run_id ?? undefined} className="flex items-start gap-3 py-2">
                <span aria-hidden className="flex h-8 w-8 shrink-0 items-center justify-center rounded-full bg-muted text-xs font-semibold text-muted-foreground">
                  {initials(p.name)}
                </span>
                <div className="min-w-0 flex-1">
                  <div className="text-sm font-medium text-foreground">{p.name}</div>
                  {p.title && <div className="text-xs text-muted-foreground">{p.title}</div>}
                  <div className="flex flex-wrap items-baseline gap-x-1 text-xs text-muted-foreground">
                    <span>found by Researcher ·</span>
                    <SourceLink source={p.source} />
                  </div>
                </div>
                {accountId && (
                  <button type="button" className={`${cardActionClass} shrink-0`} onClick={() => setAdding(p)}>
                    Add as a contact
                  </button>
                )}
              </li>
            ))}
          </ul>
        </div>
      )}

      {accountId && (
        <ContactQuickCreateModal
          open={adding !== null}
          onClose={() => setAdding(null)}
          onCreated={() => onAdded?.()}
          accountId={accountId}
          accountName={accountName}
          initial={adding ? { ...splitName(adding.name), title: adding.title ?? '' } : undefined}
        />
      )}
    </BriefCard>
  );
};

export default PeopleWeKnowCard;
