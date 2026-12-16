/**
 * TextFilterBody — the ONE "column contains…" control in the product.
 *
 * Mounted through `FacetConfig.headerBody`, so it renders inside the column
 * header's funnel popover and drives the same facet state every other filter
 * does. One implementation for Opportunity name, Account and Lead subject
 * (rule 12); a second copy per column is how three columns end up with three
 * different ideas of what Enter does.
 *
 * WHY THIS IS NOT THE TOOLBAR SEARCH BOX
 * --------------------------------------
 * The toolbar's keyword box (`q`) matches ACROSS several fields at once — for
 * opportunities that is name, deal id and account name. That is the right
 * behaviour for "I half-remember something", and the wrong behaviour for a
 * control sitting in the Account column header, which has to narrow THAT
 * column or it is lying about what it does. They compose: keyword AND column.
 *
 * APPLIES ON ENTER OR ON CLOSE, never per keystroke. Every applied filter is
 * a server round trip that remounts the table, and filtering per keystroke
 * would refetch on every letter and yank the popover out from under the
 * cursor. This mirrors the buffered behaviour the enumerated funnel already
 * has (`DataTable.HeaderFilter`), so the two kinds of funnel feel the same.
 */
import { useEffect, useRef, useState } from 'react';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';

export const TextFilterBody = ({
  value,
  onChange,
  placeholder = 'Contains…',
}: {
  /** The applied facet value ('' = no filter). */
  value: string;
  onChange: (v: string) => void;
  placeholder?: string;
}) => {
  const [draft, setDraft] = useState(value);
  const ref = useRef<HTMLInputElement>(null);

  // Re-seed from the applied value when it changes underneath us — Clear
  // filters, a saved view, a KPI drill. Without this, reopening the funnel
  // after "Clear filters" would show the text that is no longer in force.
  useEffect(() => { setDraft(value); }, [value]);

  // The funnel exists to be typed into; focusing it saves a click every time.
  useEffect(() => { ref.current?.focus(); ref.current?.select(); }, []);

  const apply = () => { if (draft !== value) onChange(draft); };

  return (
    <div className="p-1">
      <Input
        ref={ref}
        value={draft}
        placeholder={placeholder}
        className="h-8 text-sm"
        onChange={(e) => setDraft(e.target.value)}
        onKeyDown={(e) => {
          if (e.key === 'Enter') { e.preventDefault(); apply(); }
          // Escape reverts the draft rather than applying it — the popover
          // closes on Escape, and applying what someone just abandoned is the
          // opposite of what they asked for.
          if (e.key === 'Escape') setDraft(value);
        }}
        // The popover closes when focus leaves; apply what was typed so the
        // filter is not silently discarded by clicking away.
        onBlur={apply}
      />
      {/* Same Apply / Clear footer as the other two funnel bodies (the
          checklist and AmountFacet), so every column header behaves the same
          way whatever kind of filter it carries. Enter and blur still apply —
          the button is the AFFORDANCE, not the only route. */}
      <div className="mt-2 flex items-center justify-end gap-2 border-t border-border pt-2">
        {/* Clear is always available, not hidden when empty: a disabled or
            absent control makes the user wonder whether a filter is on. */}
        <Button
          type="button"
          variant="ghost"
          size="sm"
          className="h-7 px-2.5 text-sm text-muted-foreground"
          onClick={() => { setDraft(''); onChange(''); }}
        >
          Clear
        </Button>
        <Button
          type="button"
          size="sm"
          className="h-7 px-3 text-sm"
          onClick={apply}
        >
          Apply
        </Button>
      </div>
    </div>
  );
};

export default TextFilterBody;
