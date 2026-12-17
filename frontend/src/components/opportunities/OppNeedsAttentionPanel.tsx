import { AlertTriangle, ChevronRight, Clock, X } from 'lucide-react';
import { stageLabel } from '@/lib/opportunityStages';
import type { Opportunity } from '@/lib/types';

const CAP = 6;

const DUE_SOON_DAYS = 7;
const STALE_DAYS = 14;


const chipTone = {
  destructive: 'bg-destructive/10 text-destructive',
  warning: 'bg-warning/10 text-warning',
  info: 'bg-info/10 text-info',
} as const;

type Reason = { label: string; tone: keyof typeof chipTone };

const isOpenOpp = (o: Opportunity): boolean =>
  o.stage !== 'closed_won' && o.stage !== 'closed_lost';

const daysUntil = (iso: string | null | undefined): number | null => {
  if (!iso) return null;
  const ms = Date.parse(iso);
  if (!Number.isFinite(ms)) return null;
  return Math.round((ms - Date.now()) / 86_400_000);
};

const staleDays = (o: Opportunity): number | null => {
  const basis = o.lastActivity || o.createdAt;
  if (!basis) return null;
  const ms = Date.parse(basis);
  if (!Number.isFinite(ms)) return null;
  return Math.max(0, Math.floor((Date.now() - ms) / 86_400_000));
};

const attentionReason = (o: Opportunity): Reason | null => {
  if (!isOpenOpp(o)) return null;
  const dUntilClose = daysUntil(o.expectedClose);
  if (dUntilClose !== null && dUntilClose < 0) {
    return { label: `Closing overdue ${Math.abs(dUntilClose)}d`, tone: 'destructive' };
  }
  if (dUntilClose !== null && dUntilClose <= DUE_SOON_DAYS) {
    return { label: dUntilClose === 0 ? 'Closes today' : `Closes in ${dUntilClose}d`, tone: 'warning' };
  }
  const age = staleDays(o);
  if (age !== null && age >= STALE_DAYS) {
    return { label: `Stale ${age}d`, tone: 'warning' };
  }
  if (o.heat === 'cold') return { label: 'Cold', tone: 'info' };
  if (o.heat === 'comatose') return { label: 'Comatose', tone: 'info' };
  return null;
};

export const isOppWaiting = (o: Opportunity): boolean => attentionReason(o) !== null;

export const OppNeedsAttentionPanel = ({
  opps,
  onOpen,
  onClose,
}: {
  opps: Opportunity[];
  onOpen: (id: string) => void;
  onClose: () => void;
}) => {
  const items = opps
    .map((opp) => ({ opp, reason: attentionReason(opp) }))
    .filter((x): x is { opp: Opportunity; reason: Reason } => x.reason !== null);

  if (items.length === 0) return null;

  const shown = items.slice(0, CAP);
  const overflow = items.length - shown.length;

  return (
    <section
      className="rounded-xl border border-border bg-card p-4 shadow-card"
      data-testid="opp-needs-you-now"
    >
      <div className="mb-3 flex flex-wrap items-center gap-2">
        <AlertTriangle className="h-4 w-4 text-warning" />
        <h2 className="text-sm font-semibold text-foreground">Needs you now</h2>
        <span className="rounded-full bg-warning/10 px-2 py-0.5 text-xs font-medium text-warning">
          {items.length} to action
        </span>
        <span className="text-xs text-muted-foreground">
          Each open deal is at risk on time or momentum — the tag says why
        </span>
        <button
          type="button"
          onClick={onClose}
          aria-label="Hide Needs you now"
          className="ml-auto inline-flex h-7 w-7 items-center justify-center rounded-md border border-border text-muted-foreground hover:bg-accent hover:text-foreground"
        >
          <X className="h-4 w-4" />
        </button>
      </div>

      <div className="grid gap-2 sm:grid-cols-2">
        {shown.map(({ opp, reason }) => (
          <div
            key={opp.id}
            className="flex items-center justify-between gap-3 rounded-lg border border-border bg-background p-3"
          >
            <div className="min-w-0">
              <p className="truncate text-sm font-medium text-foreground" title={opp.name}>
                {opp.name || '—'}
              </p>
              <div className="mt-1 flex flex-wrap items-center gap-x-2 gap-y-1">
                <span className={`rounded-full px-2 py-0.5 text-xs font-medium ${chipTone[reason.tone]}`}>
                  {reason.label}
                </span>
                <span className="rounded-full bg-muted px-2 py-0.5 text-xs font-medium text-muted-foreground">
                  {stageLabel(opp.stage)}
                </span>
                {(() => {
                  const age = staleDays(opp);
                  if (age === null) return null;
                  const overdue = age >= STALE_DAYS;
                  return (
                    <span
                      className={`inline-flex items-center gap-1 text-xs ${overdue ? 'text-warning' : 'text-muted-foreground'}`}
                      title={overdue ? `No activity for ${age}d — past the ${STALE_DAYS}-day mark` : `No activity for ${age}d`}
                    >
                      <Clock className="h-3 w-3" /> {age}d{overdue ? ' · overdue' : ''}
                    </span>
                  );
                })()}
                {opp.company && opp.company !== '—' && (
                  <span className="truncate text-xs text-muted-foreground">{opp.company}</span>
                )}
              </div>
            </div>
            <div className="flex shrink-0 items-center gap-1.5">
              <button
                type="button"
                onClick={() => onOpen(opp.id)}
                className="inline-flex items-center gap-1 rounded-md px-3 py-1.5 text-xs font-semibold text-primary-foreground shadow-glow transition-colors gradient-primary"
                title={`Open deal — ${reason.label}`}
              >
                Open deal
                <ChevronRight className="h-3.5 w-3.5" />
              </button>
            </div>
          </div>
        ))}
      </div>

      {overflow > 0 && (
        <p className="mt-2 text-xs text-muted-foreground">
          +{overflow} more need attention — see the list below.
        </p>
      )}
    </section>
  );
};

export default OppNeedsAttentionPanel;
