import { useState, type ReactNode } from 'react';
import { ListFilter, Check } from 'lucide-react';
import { Popover, PopoverContent, PopoverTrigger } from '@/components/ui/popover';
import {
  Select, SelectContent, SelectItem, SelectTrigger, SelectValue,
} from '@/components/ui/select';
import { cn } from '@/lib/utils';
import { POPOVER_FIT, popoverMaxHeight } from './popoverFit';

export interface FacetOption {
  value: string;
  label: string;
}

export interface FacetConfig {
  key: string;
  label: string;
  allLabel?: string;
  options: FacetOption[];
  multi?: boolean;
  render?: (value: string, onChange: (v: string) => void) => ReactNode;
  headerBody?: (value: string, onChange: (v: string) => void) => ReactNode;
  summarize?: (value: string) => string;
}

const ALL_SENTINEL = '__all__';

export const splitCsv = (v: string): string[] => (v ? v.split(',').filter(Boolean) : []);
export const toggleCsv = (v: string, val: string): string => {
  const set = splitCsv(v);
  const next = set.includes(val) ? set.filter((x) => x !== val) : [...set, val];
  return next.join(',');
};

export const FacetValueList = ({
  options, value, onChange, allLabel,
}: {
  options: FacetOption[];
  value: string;
  onChange: (v: string) => void;
  allLabel: string;
}) => {
  const selected = splitCsv(value);
  return (
    <div className="max-h-72 overflow-auto">
      <FacetRow label={allLabel} active={selected.length === 0} onClick={() => onChange('')} />
      {options.map((o) => (
        <FacetRow
          key={o.value}
          label={o.label}
          active={selected.includes(o.value)}
          onClick={() => onChange(toggleCsv(value, o.value))}
        />
      ))}
    </div>
  );
};

const FacetRow = ({ label, active, onClick }: { label: string; active: boolean; onClick: () => void }) => (
  <button
    type="button"
    onClick={onClick}
    className={`flex w-full items-center gap-2 rounded-md px-2 py-1.5 text-left text-sm normal-case tracking-normal hover:bg-accent ${
      active ? 'font-medium text-foreground' : 'text-muted-foreground'
    }`}
  >
    <span className="flex h-3.5 w-3.5 shrink-0 items-center justify-center">
      {active && <Check className="h-3.5 w-3.5 text-primary" />}
    </span>
    <span className="truncate">{label}</span>
  </button>
);

export const FacetFilter = ({
  config,
  value,
  onChange,
}: {
  config: FacetConfig;
  value: string;
  onChange: (v: string) => void;
}) => {
  const allLabel = config.allLabel || `All ${config.label}`;

  const [open, setOpen] = useState(false);
  const [draft, setDraft] = useState(value);
  const onOpenChange = (o: boolean) => {
    if (o) {
      setDraft(value);
      setOpen(true);
    } else {
      setOpen(false);
      if (draft !== value) onChange(draft);
    }
  };


  if (config.multi === false) {
    return (
      <Select
        value={value || ALL_SENTINEL}
        onValueChange={(v) => onChange(v === ALL_SENTINEL ? '' : v)}
      >
        <SelectTrigger
          aria-label={config.label}
          className={cn(
            'h-9 w-auto min-w-[150px] gap-2 rounded-lg text-sm',
            value ? 'border-primary/50 text-foreground' : 'text-muted-foreground',
          )}
        >
          <ListFilter className="h-4 w-4 shrink-0 text-muted-foreground" />
          <SelectValue />
        </SelectTrigger>
        <SelectContent>
          <SelectItem value={ALL_SENTINEL}>{allLabel}</SelectItem>
          {config.options.map((o) => (
            <SelectItem key={o.value} value={o.value}>{o.label}</SelectItem>
          ))}
        </SelectContent>
      </Select>
    );
  }

  if (config.headerBody) {
    const active = !!value;
    const summary = active ? config.summarize?.(value) : undefined;
    return (
      <Popover open={open} onOpenChange={(o) => setOpen(o)}>
        <PopoverTrigger asChild>
          <button
            type="button"
            aria-label={config.label}
            title={summary ? `${config.label}: ${summary}` : config.label}
            className={`inline-flex h-9 max-w-[18rem] items-center gap-1.5 rounded-lg border px-3 text-sm outline-none focus:ring-2 focus:ring-ring ${
              active ? 'border-primary/50 text-foreground' : 'border-input text-muted-foreground'
            }`}
          >
            <ListFilter className="h-4 w-4 shrink-0" />
            <span className="shrink-0">{config.label}</span>
            {summary && (
              <span className="ml-0.5 truncate font-semibold text-primary">{summary}</span>
            )}
          </button>
        </PopoverTrigger>
        <PopoverContent
          align="start"
          {...POPOVER_FIT}
          className="flex w-64 flex-col overflow-y-auto p-1"
          style={popoverMaxHeight()}
        >
          <p className="px-2 py-1 text-xs font-medium text-muted-foreground">{config.label}</p>
          {config.headerBody(value, onChange)}
        </PopoverContent>
      </Popover>
    );
  }

  const count = splitCsv(value).length;
  return (
    <Popover open={open} onOpenChange={onOpenChange}>
      <PopoverTrigger asChild>
        <button
          type="button"
          aria-label={config.label}
          title={config.label}
          className={`inline-flex h-9 items-center gap-1.5 rounded-lg border px-3 text-sm outline-none focus:ring-2 focus:ring-ring ${
            count > 0 ? 'border-primary/50 text-foreground' : 'border-input text-muted-foreground'
          }`}
        >
          <ListFilter className="h-4 w-4" />
          {config.label}
          {count > 0 && (
            <span className="ml-0.5 inline-flex min-w-[1.25rem] items-center justify-center rounded-full bg-primary/15 px-1.5 text-xs font-semibold tabular-nums text-primary">
              {count}
            </span>
          )}
        </button>
      </PopoverTrigger>
      <PopoverContent
        align="start"
        {...POPOVER_FIT}
        className="flex w-52 flex-col overflow-y-auto p-1"
        style={popoverMaxHeight()}
      >
        <p className="px-2 py-1 text-xs font-medium text-muted-foreground">{config.label}</p>
        <FacetValueList options={config.options} value={draft} onChange={setDraft} allLabel={allLabel} />
        <div className="mt-2 flex items-center justify-end gap-2 border-t border-border pt-2">
          <button
            type="button"
            onClick={() => { setDraft(''); onChange(''); setOpen(false); }}
            className="rounded-lg px-2.5 py-1.5 text-sm text-muted-foreground hover:bg-accent hover:text-foreground"
          >
            Clear
          </button>
          <button
            type="button"
            onClick={() => { onChange(draft); setOpen(false); }}
            className="rounded-lg bg-primary px-3 py-1.5 text-sm font-medium text-primary-foreground hover:bg-primary/90"
          >
            Apply{splitCsv(draft).length > 0 ? ` (${splitCsv(draft).length})` : ''}
          </button>
        </div>
      </PopoverContent>
    </Popover>
  );
};

export default FacetFilter;
