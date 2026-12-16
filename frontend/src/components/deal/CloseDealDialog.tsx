/**
 * CloseDealDialog — THE Mark Won / Mark Lost dialog (CTO-REVIEW-V1 C-7).
 *
 * Extracted from the legacy Opportunities.tsx side-panel close modal so the
 * canonical Deal Workspace (DealDetail.tsx) and the Opportunities peek panel
 * share ONE implementation — never two divergent close flows (005 §5).
 *
 * Governance semantics preserved exactly:
 *  - The UI only ever performs a PROVISIONAL win (`provisional: true`).
 *    Hard close-won is manager-gated server-side (F-02 interim gate) and is
 *    not offered here.
 *  - Reason is mandatory; picking "Other" requires the free-text explanation
 *    (min 2 chars) so the audit log never reads just "Other".
 *  - Loss reasons come from the analytics-stable ClosedLostReason enum
 *    (src/models/opportunity.py); labels are user-facing only.
 *  - This dialog renders for ACTIVE deals only — callers must not offer it
 *    on closed deals (Lost deals render no Won affordance at all, 005 §5).
 *
 * Overlay uses the shadcn Dialog primitive (005 §10 — no hand-rolled
 * fixed-inset-0 overlays on new/modified surfaces).
 */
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

// RD §C.2 — the governed won-exceptions a manager can invoke from the UI to
// FINALIZE (hard-close) a win without a CLM-executed contract. Each needs an
// evidence reference. Values MUST match src/services/stage_transitions.py.
const WON_EXCEPTIONS: { value: string; label: string }[] = [
  { value: 'customer_paper', label: "Customer's own paper — signed order form / PO (executed outside CLM)" },
  { value: 'clm_unavailable', label: 'CLM was unavailable — executed during an outage window' },
  { value: 'legacy_paper', label: 'Legacy paper — a pre-CLM contract surfacing now' },
  { value: 'pass_through_won', label: 'Pass-through / partner-booked win' },
];

// Only these roles may finalize (hard-close) a win server-side.
const FINALIZE_ROLES = new Set(['sales_manager', 'exec', 'org_admin', 'super_admin']);

// V&R §3.2 SC #8 — expanded ClosedLostReason taxonomy. Values MUST match
// the backend enum (src/models/opportunity.py::ClosedLostReason) exactly;
// migration alembic/versions/0006_closed_lost_expansion.py extends the
// Postgres ENUM. Labels are user-facing; values are analytics-stable.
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

/** The fields this dialog can refuse on — see useFieldGuard for the mechanics. */
type BlockingField =
  | 'reason'
  | 'reasonCustom'
  | 'wonException'
  | 'evidenceRef'
  | 'wonAmount';

// Mirrors NUMERIC(14, 2) on `opportunities.won_amount` and the
// `max_digits=14` on CloseWonRequest. Checked here so an over-large figure is
// refused AT the field, with the ceiling named, instead of coming back as a
// 422 that points at nothing.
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
  /** The deal being closed. Null tolerated so callers can keep the dialog mounted.
   *
   *  `value` + `currency` are the PURSUIT ESTIMATE. They are read-only here —
   *  the dialog never writes them back (destroying the estimate to record the
   *  outcome is the exact bug the separate `won_amount` column exists to fix)
   *  — but the closer needs to SEE what the deal was pursued at in order to
   *  state what it actually closed at, and the currency is what the captured
   *  amount defaults to. */
  opportunity: Pick<Opportunity, 'id' | 'name' | 'value' | 'currency'> | null;
  onClose: () => void;
  /** Receives the fresh backend record after a successful close. */
  onClosed: (updated: Opportunity) => void;
  /** 'close' = mark an open deal won/lost (provisional by default). 'finalize'
   *  = book the revenue on an ALREADY provisionally-won deal (manager-only,
   *  finalize forced on, evidence required). RD §C.2. */
  intent?: 'close' | 'finalize';
}) => {
  const finalizeMode = intent === 'finalize';
  // LOSS keeps a single value — `closed_lost_reason` is an enum, one cause.
  const [closeReason, setCloseReason] = useState('');
  // WIN is MULTI (2026-08-13): a deal is rarely won for one reason, and the old
  // single select forced the seller to pick one and discard the rest.
  const [wonReasons, setWonReasons] = useState<string[]>([]);
  // Free-text reason used when the dropdown's "Other" option is selected.
  // For Win it rides in `notes`; for Loss it's forwarded as the `notes`
  // field so the audit log has the user's actual reason, while the enum
  // slot still gets "other".
  const [closeReasonCustom, setCloseReasonCustom] = useState('');
  const [competitorInfo, setCompetitorInfo] = useState('');
  const [additionalNotes, setAdditionalNotes] = useState('');
  const [saving, setSaving] = useState(false);
  // RD §C.2 — manager-only hard-close (finalize) with a governed exception +
  // evidence. Default off: a plain confirm stays a provisional win.
  const [finalize, setFinalize] = useState(false);
  const [wonException, setWonException] = useState('');
  const [evidenceRef, setEvidenceRef] = useState('');
  // RD §H — the final amount. Starts EMPTY, deliberately: pre-filling it with
  // the pursuit estimate would let a closer accept the system's guess with one
  // click and have it recorded as a stated OUTCOME, which is the assumption
  // this intake exists to remove. Blank is honest and says so inline.
  const [wonAmount, setWonAmount] = useState('');
  const [wonCurrency, setWonCurrency] = useState('');
  // Refusals point at the field that caused them (shared mechanics).
  const guard = useFieldGuard<BlockingField>();

  const { user } = useAuth();
  const canFinalize = !!user && FINALIZE_ROLES.has(user.role);

  // Finalize intent (booking an existing provisional win) opens with finalize
  // forced on — that IS the action. Sync whenever the dialog opens.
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
    // Finalizing an already-won deal doesn't need a fresh win reason (it was
    // captured at the provisional win); a normal close still requires one.
    const isWon = outcome === 'won';
    if (!finalizeMode && (isWon ? wonReasons.length === 0 : !closeReason)) {
      guard.block(
        'reason',
        isWon ? 'Pick at least one reason before confirming.'
              : 'Pick a reason before confirming.',
      );
      return;
    }
    // When "Other" is chosen the custom text becomes the canonical reason —
    // required so the audit log isn't just the word "Other".
    const isOther = isWon
      ? wonReasons.includes('Other')
      : closeReason === 'Other' || closeReason === 'other';
    if (isOther && closeReasonCustom.trim().length < 2) {
      guard.block('reasonCustom', 'Please describe the reason (min 2 characters).');
      return;
    }
    // Notes carried to the backend: the "Other" explanation (canonical
    // reason text) plus any additional context the user typed.
    const notes = [isOther ? closeReasonCustom.trim() : '', additionalNotes.trim()]
      .filter(Boolean)
      .join('\n\n') || undefined;

    // RD §C.2 — finalizing (hard win) needs a governed exception + evidence.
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

    // RD §H — validate the captured amount if one was typed. BLANK IS VALID
    // and is not a refusal: a closer who does not yet know the final figure
    // books the estimate, which the field says out loud. What is refused is a
    // figure that cannot be true.
    const wonAmountRaw = wonAmount.trim();
    if (isWon && wonAmountRaw) {
      // Commas and currency symbols are what people actually type when
      // transcribing an amount off a PO. Stripping them is not leniency about
      // the value — the parsed number is still validated — it is refusing to
      // fail on formatting the user had no reason to think mattered.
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
      // Two decimal places is the column, not a preference — a third would be
      // silently rounded by Postgres, so the value stored would not be the
      // value typed.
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
        // Default: a provisional win. A manager may FINALIZE (hard close) —
        // which the backend gates on a governed exception + evidence (RD §C.2).
        saved = (await OpportunitiesApi.closeWon(opportunity.id, {
          provisional: !hardClose,
          // "Other" is replaced by what the user actually typed, so the stored
          // reason is the cause and not the literal word "Other".
          reasons: wonReasons.map(
            (r) => (r === 'Other' ? closeReasonCustom.trim() : r)).filter(Boolean),
          notes,
          ...(hardClose
            ? { won_exception_reason: wonException, evidence_ref: evidenceRef.trim() }
            : {}),
          // OMITTED when blank — the server reads absence as "not stated" and
          // leaves the deal alone. Sending `null` or `0` instead would either
          // be rejected or, worse, book a real win at nothing.
          ...(wonAmountRaw
            ? {
                won_amount: wonAmountRaw
                  .replace(/[,\s]/g, '')
                  .replace(/^[^\d.-]+/, ''),
                // Only sent when it DIFFERS from the deal's own currency:
                // otherwise the server inherits it, and one fewer field on the
                // wire is one fewer way for the pair to disagree.
                ...(wonCurrency && wonCurrency !== opportunity.currency
                  ? { won_currency: wonCurrency }
                  : {}),
              }
            : {}),
        })) as Record<string, unknown>;
      } else {
        // CloseLostRequest needs reason ∈ ClosedLostReason enum.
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
              // Confirms WHICH number went on the book. Without this the
              // closer cannot tell a captured figure from the estimate the
              // system fell back to, which is the ambiguity the whole field
              // exists to remove.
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
      {/* Scroll-capped — the win/loss form plus attached proof outgrows a
          laptop viewport, and the confirm button must stay reachable. */}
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

            {/* WIN = multi-select toggles. Deliberately NOT a <select multiple>:
                that control hides its multi-ness behind ctrl-click, and users
                reasonably report it as single-select. Checkboxes state the
                affordance. LOSS stays a single <select> because
                `closed_lost_reason` is an enum — one cause, one value. */}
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
                          // Dropping "Other" clears its text so a stale
                          // explanation can't ride along on the next confirm.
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
                  // Clear any prior custom-reason text when the user
                  // switches away from "Other".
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
            {/* The "Other" text box follows whichever control is showing:
                the win chips or the loss select. */}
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

          {/* Competitor only applies to losses — the close-won endpoint has
              no competitor field, so offering it on wins would be a fake
              control (the legacy modal collected + silently dropped it). */}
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

          {/* RD §H — WHAT DID WE ACTUALLY WIN.
              Until this existed, `close_won` took no amount and never touched
              `tcv_amount`, so every won-revenue number in the product reused
              the rep's PURSUIT ESTIMATE as though it were the outcome — a deal
              pursued at 250k that closed at 220k booked 250k in the BoB
              cockpit, forecast attainment, the goal rollup and the Delivery
              hand-off.

              The field is OPTIONAL and starts BLANK on purpose. Pre-filling it
              with the estimate would put the system's guess one click from
              being recorded as a stated outcome, which is the assumption this
              intake removes. Blank means "not stated", the deal books its
              estimate, and the helper text below says exactly that — an honest
              absence rather than a fabricated figure (rule 3). */}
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
                {/* Only offered once an amount is typed: a currency picker
                    beside an empty amount is a control with nothing to act
                    on, and the deal's own currency is the answer in almost
                    every case. */}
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
              {/* States the CONSEQUENCE of leaving it blank, which is the only
                  way the closer can tell that the book will carry an estimate
                  rather than an outcome. */}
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

          {/* RD §C.2 — manager-only finalize (hard win). A booked win must be
              backed: pick how it's evidenced + give a reference. */}
          {outcome === 'won' && canFinalize && (
            <div className="rounded-lg border border-border bg-muted/30 p-3">
              {!finalizeMode && (
                <label className="flex cursor-pointer items-start gap-2">
                  <input
                    type="checkbox"
                    checked={finalize}
                    onChange={(e) => {
                      setFinalize(e.target.checked);
                      // Its fields are about to unmount — drop their highlight.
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
                  {/* Labelled, not placeholder-only: a highlighted anonymous box
                      still leaves the user hunting for what to type. */}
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

          {/* Proof of the outcome — the signed order form on a win, the
              customer's decline note on a loss. Attaches to the deal, so it
              lands in its Documents tab; closing never depends on it. On a
              finalized win the governed evidence_ref above is still what the
              backend gates on (RD §C.2) — this is the artefact behind it. */}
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
