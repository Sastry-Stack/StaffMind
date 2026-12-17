import { useEffect, useState } from 'react';
import { Coins } from 'lucide-react';
import { Popover, PopoverContent, PopoverTrigger } from '@/components/ui/popover';
import { formatMoney } from '@/lib/format';
import { POPOVER_FIT, popoverMaxHeight } from './popoverFit';

export type AmountOp = 'gte' | 'lte' | 'between' | 'eq';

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

const CEILING: Record<AmountFormat, number | null> = { money: null, percent: 100 };

const show = (raw: string, format: AmountFormat, currency: string): string =>
  format === 'percent' ? `${Number(raw)}%` : formatMoney(raw, currency);

export function encodeAmount(op: AmountOp, a: string, b: string): string {
  if (!isNum(a)) return '';
  const x = String(Number(a));
  if (op === 'between') return isNum(b) ? 'between:' + x + ':' + String(Number(b)) : '';
  return op + ':' + x;
}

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

export const AmountFacetBody = ({
  label, value, onChange, currency = 'USD', currencyMix, noun = 'Records',
  format = 'money', note, noteExtra, onDone,
}: {
  label: string;
  value: string;
  onChange: (v: string) => void;
  currency?: string;
  currencyMix?: Record<string, number>;
  noun?: string;
  format?: AmountFormat;
  note?: string;
  noteExtra?: string;
  onDone?: () => void;
}) => {
  const [op, setOp] = useState<AmountOp>('gte');
  const [a, setA] = useState('');
  const [b, setB] = useState('');
  const [problem, setProblem] = useState<string | null>(null);

  useEffect(() => {
    const parts = String(value ?? '').split(':');
    if (!value) { setOp('gte'); setA(''); setB(''); setProblem(null); return; }
    setOp((parts[0] as AmountOp) ?? 'gte');
    setA(parts[1] ?? '');
    setB(parts[2] ?? '');
    setProblem(null);
  }, [value]);

  const apply = () => {
    if (!isNum(a)) { setProblem('Enter an amount to filter by.'); return; }
    const cap = CEILING[format];
    const over = (s: string) => cap !== null && isNum(s) && Number(s) > cap;
    if (over(a) || over(b)) {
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
