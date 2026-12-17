import { AlertTriangle, ChevronRight, Clock, X } from 'lucide-react';
import type { Lead } from '@/lib/types';
import { nextStepFor, type LeadNextStep } from '@/lib/leadNextStep';

const CAP = 6;

const STALE_DAYS = 7;

const chipTone: Record<LeadNextStep['tone'], string> = {
  primary: 'bg-primary/10 text-primary',
  success: 'bg-success/10 text-success',
  muted: 'bg-muted text-muted-foreground',
};

const ageInfo = (lead: Lead): { label: string; overdue: boolean } | null => {
  const basis = lead.firstContactAt || lead.createdAt;
  if (!basis) return null;
  const ms = Date.parse(basis);
  if (!Number.isFinite(ms)) return null;
  const days = Math.max(0, Math.floor((Date.now() - ms) / 86_400_000));
  return { label: `${days}d`, overdue: days >= STALE_DAYS };
};

export const isLeadWaiting = (lead: Lead): boolean => {
  const kind = nextStepFor(lead).ctaKind;
  return kind === 'promote' || kind === 'contact';
};

export const NeedsAttentionPanel = ({
  leads,
  onAct,
  onOpen,
  onClose,
}: {
  leads: Lead[];
  onAct: (id: string, kind: 'promote' | 'contact') => void;
  onOpen: (id: string) => void;
  onClose: () => void;
}) => {
  const items = leads
    .map((lead) => ({ lead, step: nextStepFor(lead) }))
    .filter(({ step }) => step.ctaKind === 'promote' || step.ctaKind === 'contact');

  if (items.length === 0) return null;

  const shown = items.slice(0, CAP);
  const overflow = items.length - shown.length;

  return (
    <section
      className="rounded-xl border border-border bg-card p-4 shadow-card"
      data-testid="needs-you-now"
    >
      <div className="mb-3 flex flex-wrap items-center gap-2">
        <AlertTriangle className="h-4 w-4 text-warning" />
        <h2 className="text-sm font-semibold text-foreground">Needs you now</h2>
        <span className="rounded-full bg-warning/10 px-2 py-0.5 text-xs font-medium text-warning">
          {items.length} to action
        </span>
        <span className="text-xs text-muted-foreground">
          Each lead is waiting on one next step — the tag says what &amp; why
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
        {shown.map(({ lead, step }) => {
          const ctaClass =
            step.tone === 'success'
              ? 'gradient-primary text-primary-foreground shadow-glow'
              : 'border border-primary/40 bg-primary/10 text-primary hover:bg-primary/20';
          const company = lead.accountName || lead.company || '';
          const age = ageInfo(lead);
          return (
            <div
              key={lead.id}
              className="flex items-center justify-between gap-3 rounded-lg border border-border bg-background p-3"
            >
              <div className="min-w-0">
                <p className="truncate text-sm font-medium text-foreground" title={lead.name}>
                  {lead.name || '—'}
                </p>
                <div className="mt-1 flex flex-wrap items-center gap-x-2 gap-y-1">
                  <span className={`rounded-full px-2 py-0.5 text-xs font-medium ${chipTone[step.tone]}`}>
                    {step.hint}
                  </span>
                  {age && (
                    <span
                      className={`inline-flex items-center gap-1 text-xs ${age.overdue ? 'text-warning' : 'text-muted-foreground'}`}
                      title={age.overdue ? `Waiting ${age.label} — past the ${STALE_DAYS}-day mark` : `Waiting ${age.label}`}
                    >
                      <Clock className="h-3 w-3" /> {age.label}{age.overdue ? ' · overdue' : ''}
                    </span>
                  )}
                  {company && (
                    <span className="truncate text-xs text-muted-foreground">{company}</span>
                  )}
                </div>
              </div>
              <div className="flex shrink-0 items-center gap-1.5">
                <button
                  type="button"
                  onClick={() => onAct(lead.id, step.ctaKind === 'promote' ? 'promote' : 'contact')}
                  className={`inline-flex items-center gap-1 rounded-md px-3 py-1.5 text-xs font-semibold transition-colors ${ctaClass}`}
                  title={step.hint}
                >
                  {step.ctaLabel}
                  <ChevronRight className="h-3.5 w-3.5" />
                </button>
                <button
                  type="button"
                  onClick={() => onOpen(lead.id)}
                  className="inline-flex items-center rounded-md border border-border px-2.5 py-1.5 text-xs font-medium text-muted-foreground hover:bg-accent hover:text-foreground"
                >
                  Open
                </button>
              </div>
            </div>
          );
        })}
      </div>

      {overflow > 0 && (
        <p className="mt-2 text-xs text-muted-foreground">
          +{overflow} more need attention — see the list below.
        </p>
      )}
    </section>
  );
};

export default NeedsAttentionPanel;
