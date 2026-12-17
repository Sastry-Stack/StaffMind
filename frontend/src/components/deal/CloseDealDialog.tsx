import { useEffect, useState } from 'react';
import { toast } from 'sonner';
import { Trophy, XCircle } from 'lucide-react';
import { Dialog, DialogContent, DialogHeader, DialogTitle, DialogFooter } from '@/components/ui/dialog';
import { Opportunities as OpportunitiesApi } from '@/lib/api/endpoints';
import { toOpportunity } from '@/lib/api/adapters';
import { useAuth } from '@/contexts/AuthContext';
import type { Opportunity } from '@/lib/types';
import { SupportingDocuments } from '@/components/shared/SupportingDocuments';
import { FieldError } from '@/components/shared/FieldError';
import { CURRENCY_OPTIONS, formatCurrencyOption } from '@/lib/currencies';
import { formatCurrency } from '@/lib/format';
import { useFieldGuard } from '@/lib/forms/useFieldGuard';
import { cn } from '@/lib/utils';

const WON_EXCEPTIONS: { value: string; label: string }[] = [
  { value: 'customer_paper', label: "Customer's own paper — signed order form / PO (executed outside CLM)" },
  { value: 'clm_unavailable', label: 'CLM was unavailable — executed during an outage window' },
  { value: 'legacy_paper', label: 'Legacy paper — a pre-CLM contract surfacing now' },
  { value: 'pass_through_won', label: 'Pass-through / partner-booked win' },
];

const FINALIZE_ROLES = new Set(['sales_manager', 'exec', 'org_admin', 'super_admin']);

export const CLOSED_LOST_REASONS: { value: string; label: string }[] = [
  { value: 'price', label: 'Price Too High' },
  { value: 'budget', label: 'Budget Constraints' },
  { value: 'budget_cut', label: 'Budget Cut' },
  { value: 'competition', label: 'Lost to Competitor' },
  { value: 'lost_to_incumbent', label: 'Lost to Incumbent' },
  { value: 'internal_build', label: 'Customer Built In-House' },
  { value: 'project_cancelled', label: 'Project Cancelled' },
  { value: 'project_deferred', label: 'Project Deferred' },
  { value: 'timing_misaligned', label: 'Timing Misaligned' },
  { value: 'no_decision', label: 'No Decision / Stalled' },
  { value: 'decision_maker_change', label: 'Decision-Maker Change' },
  { value: 'champion_left', label: 'Champion Left Customer' },
  { value: 'lack_of_funding', label: 'Lack of Funding' },
  { value: 'customer_dislike', label: 'Technical Mismatch' },
  { value: 'other', label: 'Other' },
];

const WIN_REASONS = [
  'Better Technical Fit',
  'Competitive Pricing',
  'Strong Relationship',
  'Innovation / AI Capabilities',
  'Speed of Delivery',
];

export type CloseOutcome = 'won' | 'lost';

type BlockingField =
  | 'reason'
  | 'reasonCustom'
  | 'wonException'
  | 'evidenceRef'
  | 'wonAmount';

const WON_AMOUNT_MAX = 999999999999.99;

const FIELD = 'h-10 w-full rounded-lg border border-input bg-background px-3 text-sm outline-none focus:ring-2 focus:ring-ring';

export const CloseDealDialog = ({
  open,
  outcome,
  opportunity,
  onClose,
  onClosed,
  intent = 'close',
}: {
  open: boolean;
  outcome: CloseOutcome;
  opportunity: Pick<Opportunity, 'id' | 'name' | 'value' | 'currency'> | null;
  onClose: () => void;
  onClosed: (updated: Opportunity) => void;
  intent?: 'close' | 'finalize';
}) => {
  const finalizeMode = intent === 'finalize';
  const [closeReason, setCloseReason] = useState('');
  const [wonReasons, setWonReasons] = useState<string[]>([]);
  const [closeReasonCustom, setCloseReasonCustom] = useState('');
  const [competitorInfo, setCompetitorInfo] = useState('');
  const [additionalNotes, setAdditionalNotes] = useState('');
  const [saving, setSaving] = useState(false);
  const [finalize, setFinalize] = useState(false);
  const [wonException, setWonException] = useState('');
  const [evidenceRef, setEvidenceRef] = useState('');
  const [wonAmount, setWonAmount] = useState('');
  const [wonCurrency, setWonCurrency] = useState('');
  const guard = useFieldGuard<BlockingField>();

  const { user } = useAuth();
  const canFinalize = !!user && FINALIZE_ROLES.has(user.role);

  useEffect(() => {
    if (open) setFinalize(finalizeMode);
  }, [open, finalizeMode]);

  const resetAndClose = () => {
    setCloseReason('');
    setWonReasons([]);
    setCloseReasonCustom('');
    setCompetitorInfo('');
    setAdditionalNotes('');
    setFinalize(false);
    setWonException('');
    setEvidenceRef('');
    setWonAmount('');
    setWonCurrency('');
    guard.clear();
    onClose();
  };

  const handleConfirm = async () => {
    if (!opportunity) return;
    const isWon = outcome === 'won';
    if (!finalizeMode && (isWon ? wonReasons.length === 0 : !closeReason)) {
      guard.block(
        'reason',
        isWon ? 'Pick at least one reason before confirming.'
              : 'Pick a reason before confirming.',
      );
      return;
    }
    const isOther = isWon
      ? wonReasons.includes('Other')
      : closeReason === 'Other' || closeReason === 'other';
    if (isOther && closeReasonCustom.trim().length < 2) {
      guard.block('reasonCustom', 'Please describe the reason (min 2 characters).');
      return;
    }
    const notes = [isOther ? closeReasonCustom.trim() : '', additionalNotes.trim()]
      .filter(Boolean)
      .join('\n\n') || undefined;

    const hardClose = outcome === 'won' && canFinalize && finalize;
    if (hardClose) {
      if (!wonException) {
        guard.block('wonException', 'Pick how this win is evidenced to finalize it.');
        return;
      }
      if (evidenceRef.trim().length < 2) {
        guard.block('evidenceRef', 'Add an evidence reference (a PO#, order-form link, or id).');
        return;
      }
    }

    const wonAmountRaw = wonAmount.trim();
    if (isWon && wonAmountRaw) {
      const cleaned = wonAmountRaw.replace(/[,\s]/g, '').replace(/^[^\d.-]+/, '');
      const parsed = Number(cleaned);
      if (!cleaned || !Number.isFinite(parsed)) {
        guard.block('wonAmount', 'Enter the closed amount as a number, or leave it blank.');
        return;
      }
      if (parsed < 0) {
        guard.block('wonAmount', 'A closed amount cannot be negative.');
        return;
      }
      if (parsed > WON_AMOUNT_MAX) {
        guard.block(
          'wonAmount',
          `That is above the maximum this field holds (${WON_AMOUNT_MAX.toLocaleString()}).`,
        );
        return;
      }
      if (/\.\d{3,}$/.test(cleaned)) {
        guard.block('wonAmount', 'Use at most two decimal places.');
        return;
      }
    }

    guard.clear();
    setSaving(true);
    try {
      let saved: Record<string, unknown>;
      if (outcome === 'won') {
        saved = (await OpportunitiesApi.closeWon(opportunity.id, {
          provisional: !hardClose,
          reasons: wonReasons.map(
            (r) => (r === 'Other' ? closeReasonCustom.trim() : r)).filter(Boolean),
          notes,
          ...(hardClose
            ? { won_exception_reason: wonException, evidence_ref: evidenceRef.trim() }
            : {}),
          ...(wonAmountRaw
            ? {
                won_amount: wonAmountRaw
                  .replace(/[,\s]/g, '')
                  .replace(/^[^\d.-]+/, ''),
                ...(wonCurrency && wonCurrency !== opportunity.currency
                  ? { won_currency: wonCurrency }
                  : {}),
              }
            : {}),
        })) as Record<string, unknown>;
      } else {
        saved = (await OpportunitiesApi.closeLost(
          opportunity.id,
          closeReason || 'other',
          competitorInfo || undefined,
          notes,
        )) as Record<string, unknown>;
      }
      onClosed(toOpportunity(saved));
      toast.success(
        outcome === 'won'
          ? [
              hardClose ? 'Marked as Won — finalized' : 'Marked as Won (provisional)',
              wonAmountRaw ? ` at ${wonCurrency || opportunity.currency} ${wonAmountRaw}` : '',
            ].join('')
          : 'Marked as Lost',
      );
      resetAndClose();
    } catch (err) {
      const msg = err && typeof err === 'object' && 'message' in err
        ? String((err as { message?: string }).message ?? 'Failed to close opportunity')
        : 'Failed to close opportunity';
      toast.error(msg);
    } finally {
      setSaving(false);
    }
  };

  return (
    <Dialog open={open} onOpenChange={(o) => { if (!o) resetAndClose(); }}>
      <DialogContent className="max-w-md max-h-[85vh] overflow-y-auto">
        <DialogHeader>
          <DialogTitle className="flex items-center gap-3">
            {outcome === 'won' ? (
              <div className="rounded-lg bg-primary/10 p-2"><Trophy className="h-5 w-5 text-primary" /></div>
            ) : (
              <div className="rounded-lg bg-destructive/10 p-2"><XCircle className="h-5 w-5 text-destructive" /></div>
            )}
            <div>
              <div className="text-lg font-bold">
                {finalizeMode ? 'Finalize win — book revenue' : (outcome === 'won' ? 'Mark Deal as Won' : 'Mark Deal as Lost')}
              </div>
              <p className="text-xs font-normal text-muted-foreground">{opportunity?.name}</p>
            </div>
          </DialogTitle>
        </DialogHeader>

        {outcome === 'won' && !finalize && (
          <p className="rounded-md border border-primary/30 bg-primary/5 px-3 py-2 text-xs text-muted-foreground">
            Recorded as a <span className="font-semibold text-foreground">provisional</span> win.
            {canFinalize
              ? ' Finalize below to book the revenue (needs evidence).'
              : ' Finalizing (booked revenue) is a sales-manager action.'}
          </p>
        )}

        {finalizeMode && (
          <p className="rounded-md border border-warning/30 bg-warning/5 px-3 py-2 text-xs text-muted-foreground">
            This deal is a <span className="font-semibold text-foreground">provisional</span> win.
            Booking the revenue is a governed action — pick how the win is evidenced below.
          </p>
        )}

        <div className="space-y-4">
          <div>
            <label
              htmlFor={outcome === 'won' ? undefined : 'close-reason'}
              className="mb-1 block text-xs font-medium text-muted-foreground"
            >
              {outcome === 'won' ? 'Win Reasons' : 'Loss Reason'}{finalizeMode ? '' : ' *'}
              {outcome === 'won' && (
                <span className="ml-1 font-normal normal-case">(pick all that apply)</span>
              )}
            </label>

            {outcome === 'won' ? (
              <div
                {...guard.markGroup('reason')}
                role="group"
                aria-label="Win reasons"
                className={cn('flex flex-wrap gap-2', guard.badGroup('reason'))}
              >
                {[...WIN_REASONS, 'Other'].map((r) => {
                  const on = wonReasons.includes(r);
                  return (
                    <button
                      key={r}
                      type="button"
                      role="checkbox"
                      aria-checked={on}
                      onClick={() => {
                        guard.clear();
                        setWonReasons((prev) => {
                          const next = on ? prev.filter((x) => x !== r) : [...prev, r];
                          if (r === 'Other' && on) setCloseReasonCustom('');
                          return next;
                        });
                      }}
                      className={cn(
                        'rounded-full border px-3 py-1.5 text-xs font-medium transition-colors',
                        on
                          ? 'border-primary bg-primary/10 text-primary'
                          : 'border-input bg-background hover:bg-accent',
                      )}
                    >
                      {on ? '✓ ' : ''}{r === 'Other' ? 'Other (specify below)' : r}
                    </button>
                  );
                })}
              </div>
            ) : (
              <select
                id="close-reason"
                value={closeReason}
                {...guard.mark('reason')}
                onChange={(e) => {
                  setCloseReason(e.target.value);
                  const next = e.target.value;
                  if (next !== 'Other' && next !== 'other') setCloseReasonCustom('');
                }}
                className={cn(FIELD, guard.bad('reason'))}
              >
                <option value="">Select reason...</option>
                {CLOSED_LOST_REASONS.map((r) => (
                  <option key={r.value} value={r.value}>{r.label}</option>
                ))}
              </select>
            )}
            <FieldError guard={guard} field="reason" />
            {(outcome === 'won'
              ? wonReasons.includes('Other')
              : closeReason === 'Other' || closeReason === 'other') && (
              <>
                <input
                  type="text"
                  value={closeReasonCustom}
                  aria-label="Describe the reason"
                  {...guard.mark('reasonCustom')}
                  onChange={(e) => setCloseReasonCustom(e.target.value)}
                  autoFocus
                  placeholder="Describe the reason in your own words…"
                  className={cn('mt-2', FIELD, guard.bad('reasonCustom'))}
                />
                <FieldError guard={guard} field="reasonCustom" />
              </>
            )}
          </div>

          {outcome === 'lost' && (
            <div>
              <label className="mb-1 block text-xs font-medium text-muted-foreground">Competitor (if any)</label>
              <input
                type="text"
                placeholder="Enter competitor name..."
                value={competitorInfo}
                onChange={(e) => setCompetitorInfo(e.target.value)}
                className="h-10 w-full rounded-lg border border-input bg-background px-3 text-sm outline-none focus:ring-2 focus:ring-ring"
              />
            </div>
          )}

          {outcome === 'won' && (
            <div>
              <label
                htmlFor="won-amount"
                className="mb-1 block text-xs font-medium text-muted-foreground"
              >
                Final closed amount
                <span className="ml-1 font-normal normal-case">(optional)</span>
              </label>
              <div className="flex gap-2">
                <input
                  id="won-amount"
                  type="text"
                  inputMode="decimal"
                  value={wonAmount}
                  {...guard.mark('wonAmount')}
                  onChange={(e) => setWonAmount(e.target.value)}
                  placeholder={
                    opportunity?.value
                      ? `e.g. ${opportunity.value.toLocaleString()}`
                      : 'Amount closed'
                  }
                  className={cn(FIELD, 'flex-1', guard.bad('wonAmount'))}
                />
                {wonAmount.trim() !== '' && (
                  <select
                    aria-label="Closed amount currency"
                    value={wonCurrency || opportunity?.currency || 'USD'}
                    onChange={(e) => setWonCurrency(e.target.value)}
                    className={cn(FIELD, 'w-28 shrink-0')}
                  >
                    {CURRENCY_OPTIONS.map((c) => (
                      <option key={c.code} value={c.code} title={formatCurrencyOption(c)}>
                        {c.code}
                      </option>
                    ))}
                  </select>
                )}
              </div>
              <FieldError guard={guard} field="wonAmount" />
              <p className="mt-1 text-[11px] text-muted-foreground">
                {wonAmount.trim() === ''
                  ? opportunity && opportunity.value
                    ? `Leave blank and this books the pursued amount, ${formatCurrency(opportunity.value, opportunity.currency)}, as an estimate.`
                    : 'Leave blank and this books the deal’s pursued amount as an estimate.'
                  : opportunity && opportunity.value
                    ? `Pursued at ${formatCurrency(opportunity.value, opportunity.currency)} — that estimate is kept, not overwritten.`
                    : 'The pursuit estimate is kept, not overwritten.'}
              </p>
            </div>
          )}

          <div>
            <label className="mb-1 block text-xs font-medium text-muted-foreground">Additional Notes</label>
            <textarea
              rows={3}
              placeholder="Any additional context…"
              value={additionalNotes}
              onChange={(e) => setAdditionalNotes(e.target.value)}
              className="w-full resize-none rounded-lg border border-input bg-background p-3 text-sm outline-none focus:ring-2 focus:ring-ring"
            />
          </div>

          {outcome === 'won' && canFinalize && (
            <div className="rounded-lg border border-border bg-muted/30 p-3">
              {!finalizeMode && (
                <label className="flex cursor-pointer items-start gap-2">
                  <input
                    type="checkbox"
                    checked={finalize}
                    onChange={(e) => {
                      setFinalize(e.target.checked);
                      guard.clear();
                    }}
                    className="mt-0.5 h-4 w-4 rounded border-input"
                  />
                  <span className="text-xs text-muted-foreground">
                    <span className="font-semibold text-foreground">Finalize (book the revenue)</span>
                    {' '}— records a hard win now. Requires evidence.
                  </span>
                </label>
              )}
              {finalize && (
                <div className="mt-3 space-y-2">
                  <div>
                    <label htmlFor="won-exception" className="mb-1 block text-xs font-medium text-muted-foreground">
                      How is this win evidenced? *
                    </label>
                    <select
                      id="won-exception"
                      value={wonException}
                      {...guard.mark('wonException')}
                      onChange={(e) => setWonException(e.target.value)}
                      className={cn(FIELD, guard.bad('wonException'))}
                    >
                      <option value="">Select how this win is evidenced…</option>
                      {WON_EXCEPTIONS.map((x) => (
                        <option key={x.value} value={x.value}>{x.label}</option>
                      ))}
                    </select>
                    <FieldError guard={guard} field="wonException" />
                  </div>
                  <div>
                    <label htmlFor="evidence-ref" className="mb-1 block text-xs font-medium text-muted-foreground">
                      Evidence reference *
                    </label>
                    <input
                      id="evidence-ref"
                      type="text"
                      value={evidenceRef}
                      {...guard.mark('evidenceRef')}
                      onChange={(e) => setEvidenceRef(e.target.value)}
                      placeholder="PO#, order-form link, or id"
                      className={cn(FIELD, guard.bad('evidenceRef'))}
                    />
                    <FieldError guard={guard} field="evidenceRef" />
                  </div>
                  <p className="text-[11px] text-muted-foreground">
                    A CLM-executed contract finalizes automatically — use this only
                    for wins booked outside CLM.
                  </p>
                </div>
              )}
            </div>
          )}

          {opportunity && (
            <SupportingDocuments
              entityType="opportunity"
              entityId={opportunity.id}
              label={outcome === 'won' ? 'Attach win proof' : 'Attach loss proof'}
              hint={outcome === 'won'
                ? 'Saved to this deal\'s Documents. If you are finalizing, still name the evidence reference above.'
                : "Saved to this deal's Documents."}
            />
          )}
        </div>

        <DialogFooter className="gap-2">
          <button
            onClick={resetAndClose}
            disabled={saving}
            className="flex-1 rounded-lg border border-border px-4 py-2 text-sm font-medium transition-colors hover:bg-accent disabled:opacity-50"
          >
            Cancel
          </button>
          <button
            onClick={handleConfirm}
            disabled={saving}
            data-testid="confirm-close-deal"
            className={`flex-1 rounded-lg px-4 py-2 text-sm font-medium text-primary-foreground transition-all disabled:opacity-50 ${
              outcome === 'won' ? 'bg-primary hover:bg-primary/90' : 'bg-destructive hover:bg-destructive/90'
            }`}
          >
            {saving
              ? 'Saving…'
              : outcome === 'won'
                ? (finalize ? 'Finalize Win' : 'Confirm Win')
                : 'Confirm Loss'}
          </button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
};
