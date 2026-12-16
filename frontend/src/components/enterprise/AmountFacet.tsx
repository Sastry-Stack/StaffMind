/**
 * AmountFacet — the ONE numeric/money range filter control in the product.
 *
 * Mounted through `FacetConfig.render` (see FacetFilter.tsx) on every grid with
 * a money column: Opportunities (Expected TCV), Leads (Est. value), Accounts
 * (Revenue). There is exactly one of these by design — before it, three pages
 * hand-rolled amount ENTRY three different ways (InlineEditCell's number type,
 * a raw <input type="number"> in Accounts.tsx, another in AccountEditDrawer)
 * with three different empty-value conventions. A second copy of this control
 * is a defect, not a feature (rule 12).
 *
 * OPERATORS, not a bare min/max pair: the requirement was "GTE, LTE, etc.", so
 * the user picks a comparison rather than reading two boxes and inferring one.
 * `between` reveals a second box, so the range case is still expressible — an
 * operator list that cannot say "between 50k and 250k" would be a downgrade.
 *
 * Strict > and < are deliberately absent. On a 2-decimal money column they
 * differ from >= / <= only for a value exactly on the bound, so offering both
 * pairs is four operators that do two things and gets picked wrong. Adding them
 * later means new wire params, because the wire is bound-shaped (below).
 *
 * WIRE SHAPE — the API takes INCLUSIVE BOUNDS, never an operator:
 *
 *     >= X              ->  min=X
 *     <= X              ->  max=X
 *     between X and Y   ->  min=X, max=Y
 *     = X               ->  min=X, max=X
 *
 * so the server has no operator enum to validate and each bound is appended
 * independently, exactly as the date bounds are. Bounds are named `*_min` /
 * `*_max` and NOT `*_from` / `*_to`, which everywhere else in this codebase
 * mean the half-open [from, to) date shape — money must include both ends.
 *
 * STATE SHAPE — one facet key holding one string, e.g. "gte:50000",
 * "between:50000:250000", '' = no filter. That is not a shortcut, it is the
 * requirement: `GridFilterState.facets` is `Record<string, string>`, so riding
 * a facet key means (a) saved views persist this filter with NO schema change,
 * because SavedViewPayload.facets is an unkeyed dict[str, str], and (b) the
 * grid-shell guard in EntityGrid.savedViews.test.tsx, which asserts the exact
 * top-level GridFilterState key set, keeps passing. A new top-level field would
 * be a 422 under the payload's extra="forbid" AND would break that guard.
 */
import { useEffect, useState } from 'react';
import { Coins } from 'lucide-react';
import { Popover, PopoverContent, PopoverTrigger } from '@/components/ui/popover';
import { formatMoney } from '@/lib/format';
import { POPOVER_FIT, popoverMaxHeight } from './popoverFit';

export type AmountOp = 'gte' | 'lte' | 'between' | 'eq';

/** What the number MEANS, which decides how it is rendered and bounded.
 *
 *  'money'   -> formatMoney, unbounded above, rows with no value drop out
 *  'percent' -> "70%", capped at 100, and NO row ever drops out because
 *               probability_pct is NOT NULL
 *
 *  This is a prop rather than a second component on purpose: a PercentFacet
 *  clone would duplicate the operator model, the encode/decode pair and the
 *  refusal handling to change one formatter (rule 12). */
export type AmountFormat = 'money' | 'percent';

export interface AmountBounds {
  min?: string;
  max?: string;
}

const OPS: { value: AmountOp; label: string; short: string }[] = [
  { value: 'gte', label: 'at least (≥)', short: '≥' },
  { value: 'lte', label: 'at most (≤)', short: '≤' },
  { value: 'between', label: 'between', short: '' },
  { value: 'eq', label: 'exactly (=)', short: '=' },
];

const isNum = (s: string): boolean => s.trim() !== '' && Number.isFinite(Number(s));

/** Upper bound the control itself enforces, matching the server's Query(le=…).
 *  Percent is a real 0..100 scale; money has no meaningful ceiling here. */
const CEILING: Record<AmountFormat, number | null> = { money: null, percent: 100 };

const show = (raw: string, format: AmountFormat, currency: string): string =>
  format === 'percent' ? `${Number(raw)}%` : formatMoney(raw, currency);

/** Encode a picked comparison into the single facet string. */
export function encodeAmount(op: AmountOp, a: string, b: string): string {
  if (!isNum(a)) return '';
  const x = String(Number(a));
  if (op === 'between') return isNum(b) ? 'between:' + x + ':' + String(Number(b)) : '';
  return op + ':' + x;
}

/**
 * Decode the facet string into the two API bounds. THE one decoder — every
 * grid's `toApiParams` calls this rather than re-parsing, so the fetch and the
 * export cannot disagree about what the filter meant.
 *
 * Anything unparseable decodes to NO bounds. A filter we cannot read must show
 * the unfiltered list, never a silently wrong subset: a stale saved view is the
 * realistic source of a bad string, and inventing a bound from it would hide
 * rows the user is entitled to see.
 */
export function decodeAmount(raw: string | undefined | null): AmountBounds {
  const parts = String(raw ?? '').split(':');
  const op = parts[0];
  const a = parts[1] ?? '';
  const b = parts[2] ?? '';
  if (!op || !isNum(a)) return {};
  const x = String(Number(a));
  switch (op as AmountOp) {
    case 'gte': return { min: x };
    case 'lte': return { max: x };
    case 'eq': return { min: x, max: x };
    case 'between': return isNum(b) ? { min: x, max: String(Number(b)) } : {};
    default: return {};
  }
}

/** Human summary for the trigger, e.g. "≥ $50,000" / "$50,000 – $250,000". */
export function summarizeAmount(
  raw: string, currency = 'USD', format: AmountFormat = 'money',
): string {
  const parts = String(raw ?? '').split(':');
  const op = parts[0];
  const bounds = decodeAmount(raw);
  if (bounds.min === undefined && bounds.max === undefined) return '';
  if (op === 'between') {
    return show(parts[1], format, currency) + ' – ' + show(parts[2], format, currency);
  }
  const short = OPS.find((o) => o.value === op)?.short ?? '';
  return (short + ' ' + show(parts[1], format, currency)).trim();
}

/**
 * The CONTROL ITSELF, with no popover around it.
 *
 * Split out of `AmountFacet` so the same control can be mounted in two
 * places: the toolbar button below, and a COLUMN HEADER funnel via
 * `FacetConfig.headerBody`. The header funnel brings its own popover, and
 * nesting this component's old one inside it would have put a popover in a
 * popover — which is why money columns had no header filter at all.
 *
 * `onDone` lets the host close itself once a value is applied or cleared.
 * All the state (operator, bounds, refusal) lives HERE rather than in the
 * host, so there is exactly one copy of the validation (rule 12).
 */
export const AmountFacetBody = ({
  label, value, onChange, currency = 'USD', currencyMix, noun = 'Records',
  format = 'money', note, noteExtra, onDone,
}: {
  label: string;
  /** The facet string (see module docstring). '' = no filter. */
  value: string;
  onChange: (v: string) => void;
  /** Currency the summary formats in. */
  currency?: string;
  /** Currency spread over the population, when a surface knows it (the
   *  entity-KPI `board.currencies` map). More than one key => the comparison
   *  is across currencies and the note says which, instead of implying one. */
  currencyMix?: Record<string, number>;
  /** Plural noun for the "no amount" note ("Deals", "Leads", "Accounts"). */
  noun?: string;
  /** How the number reads and how it is bounded. Default 'money'. */
  format?: AmountFormat;
  /** Overrides the default footnote. Use it when the honest caveat is
   *  something other than "rows with no value are excluded" -- e.g. a percent
   *  column that is NOT NULL but whose closed rows are pinned. */
  note?: string;
  /** APPENDED to whichever note is shown, rather than replacing it.
   *
   *  `note` above is a full override, which is right when the default footnote
   *  would be a false statement (probability: nothing is "excluded for having
   *  no amount", the column is NOT NULL). But the closed-amount filter needs
   *  BOTH halves — the money caveat still applies verbatim, and it carries its
   *  own extra caveat about which population it can see. Inlining the currency
   *  sentence into a bespoke `note` would be a second copy of the one place
   *  that knows the currency spread (rule 12), and it would drift the first
   *  time the FX rule changes. */
  noteExtra?: string;
  /** Called after a value is applied or cleared, so a host popover can close. */
  onDone?: () => void;
}) => {
  const [op, setOp] = useState<AmountOp>('gte');
  const [a, setA] = useState('');
  const [b, setB] = useState('');
  const [problem, setProblem] = useState<string | null>(null);

  // Re-seed the draft from the applied value whenever it changes underneath us
  // (Clear filters, applying a saved view, a KPI drill) so reopening the
  // popover shows what is actually in force rather than a stale draft.
  useEffect(() => {
    const parts = String(value ?? '').split(':');
    if (!value) { setOp('gte'); setA(''); setB(''); setProblem(null); return; }
    setOp((parts[0] as AmountOp) ?? 'gte');
    setA(parts[1] ?? '');
    setB(parts[2] ?? '');
    setProblem(null);
  }, [value]);

  const apply = () => {
    // Deliberately NOT a disabled button: a grey Apply refuses silently and
    // never says which box is the problem (rule 12 amendment). Let the click
    // land and answer it. Inline rather than a toast because this is a verdict
    // about this control that the user can learn no other way, and a facet
    // popover has no form to scroll to.
    if (!isNum(a)) { setProblem('Enter an amount to filter by.'); return; }
    const cap = CEILING[format];
    const over = (s: string) => cap !== null && isNum(s) && Number(s) > cap;
    if (over(a) || over(b)) {
      // Refused HERE as well as by the server's Query(le=…), so the user gets
      // the answer without a round trip -- but the server keeps its own bound,
      // because a client check is a convenience and never a control.
      setProblem(`Enter a value between 0 and ${cap}.`);
      return;
    }
    if (op === 'between') {
      if (!isNum(b)) { setProblem('Enter both ends of the range.'); return; }
      if (Number(b) < Number(a)) {
        setProblem('The second amount must be at least the first.');
        return;
      }
    }
    setProblem(null);
    onChange(encodeAmount(op, a, b));
    onDone?.();
  };

  const clear = () => {
    setProblem(null);
    onChange('');
    onDone?.();
  };

  const mixed = Object.keys(currencyMix ?? {});

  return (
    <div className="p-1">
        {/* Deliberately a NATIVE <select>, unlike the toolbar controls which
            use shadcn Select.
            Converting this one broke three tests that pin real refusal
            behaviour (an inverted range is answered, `between` reveals a
            second box) because they drive it with fireEvent.change, which a
            Radix Select does not answer — it is a button plus a portalled
            listbox needing pointer events jsdom does not implement without
            polyfills. Trading those assertions for a restyled menu inside an
            already-themed popover is the wrong way round. The closed control
            carries the Select trigger's own classes, so what sits on the
            panel matches; only the opened list is the OS's. */}
        <select
          value={op}
          onChange={(e) => { setOp(e.target.value as AmountOp); setProblem(null); }}
          aria-label={`${label} comparison`}
          className="mb-2 flex h-9 w-full items-center justify-between rounded-lg border border-input bg-background px-3 py-2 text-sm ring-offset-background focus:outline-none focus:ring-2 focus:ring-ring focus:ring-offset-2 disabled:cursor-not-allowed disabled:opacity-50"
        >
          {OPS.map((o) => (
            <option key={o.value} value={o.value}>{o.label}</option>
          ))}
        </select>
        <input
          type="number"
          min={0}
          inputMode="decimal"
          value={a}
          max={CEILING[format] ?? undefined}
          onChange={(e) => { setA(e.target.value); setProblem(null); }}
          onKeyDown={(e) => { if (e.key === 'Enter') apply(); }}
          aria-label={op === 'between' ? `${label} from` : `${label} amount`}
          placeholder={op === 'between' ? 'From' : 'Amount'}
          className="h-9 w-full rounded-lg border border-input bg-background px-2 text-sm tabular-nums outline-none focus:ring-2 focus:ring-ring"
        />
        {op === 'between' && (
          <input
            type="number"
            min={0}
            inputMode="decimal"
            value={b}
            max={CEILING[format] ?? undefined}
            onChange={(e) => { setB(e.target.value); setProblem(null); }}
            onKeyDown={(e) => { if (e.key === 'Enter') apply(); }}
            aria-label={`${label} to`}
            placeholder="To"
            className="mt-2 h-9 w-full rounded-lg border border-input bg-background px-2 text-sm tabular-nums outline-none focus:ring-2 focus:ring-ring"
          />
        )}

        {problem && (
          <p role="alert" className="mt-2 text-xs font-medium text-destructive">{problem}</p>
        )}

        {/* The honest note. Amounts are compared AS STORED with no FX (rule 5
            keeps money math out of ad-hoc queries), and a row with no amount
            drops out of any bound — stating both here is what keeps a missing
            deal from reading as a bug. */}
        <p className="mt-2 text-[11px] leading-snug text-muted-foreground">
          {note ?? (
            <>
              {mixed.length > 1
                ? `Compared as entered (${mixed.slice().sort().join(', ')}) — not converted.`
                : `Amounts in ${currency}, compared as entered.`}
              {' '}
              {noun} with no amount are excluded.
            </>
          )}
          {noteExtra ? <>{' '}{noteExtra}</> : null}
        </p>

        <div className="mt-3 flex items-center justify-end gap-2">
          <button
            type="button"
            onClick={clear}
            className="rounded-lg px-2.5 py-1.5 text-sm text-muted-foreground hover:bg-accent hover:text-foreground"
          >
            Clear
          </button>
          <button
            type="button"
            onClick={apply}
            className="rounded-lg bg-primary px-3 py-1.5 text-sm font-medium text-primary-foreground hover:bg-primary/90"
          >
            Apply
          </button>
        </div>
    </div>
  );
};

/**
 * The TOOLBAR control — the body above, behind a button that summarises the
 * active filter. Unchanged in behaviour; it is now a shell.
 */
export const AmountFacet = (props: Parameters<typeof AmountFacetBody>[0]) => {
  const [open, setOpen] = useState(false);
  const summary = summarizeAmount(
    props.value, props.currency ?? 'USD', props.format ?? 'money',
  );
  return (
    <Popover open={open} onOpenChange={setOpen}>
      <PopoverTrigger asChild>
        <button
          type="button"
          aria-label={props.label}
          title={props.label}
          className={`inline-flex h-9 items-center gap-1.5 rounded-lg border px-3 text-sm outline-none focus:ring-2 focus:ring-ring ${
            summary ? 'border-primary/50 text-foreground' : 'border-input text-muted-foreground'
          }`}
        >
          <Coins className="h-4 w-4" />
          {props.label}
          {summary && (
            <span className="ml-0.5 font-semibold tabular-nums text-primary">{summary}</span>
          )}
        </button>
      </PopoverTrigger>
      <PopoverContent
        align="start"
        {...POPOVER_FIT}
        className="w-64 overflow-y-auto p-2"
        style={popoverMaxHeight()}
      >
        <p className="mb-2 px-1 text-xs font-medium text-muted-foreground">{props.label}</p>
        <AmountFacetBody {...props} onDone={() => setOpen(false)} />
      </PopoverContent>
    </Popover>
  );
};

export default AmountFacet;
