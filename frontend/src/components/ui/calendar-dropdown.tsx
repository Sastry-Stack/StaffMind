/**
 * CalendarDropdown — the month/year caption control, drawn by US.
 *
 * react-day-picker's `captionLayout="dropdown"` renders a native `<select>`.
 * Its option LIST is drawn by the browser, so it arrives with the OS blue
 * highlight, square corners and the system font in the middle of a themed
 * calendar. No CSS of ours can reach it. That was the last un-themed surface in
 * the date picker, so the select has to go.
 *
 * This replaces it with the app's own `Select` (rule 12 — reuse the one we
 * have, do not invent a third dropdown), passed to DayPicker via
 * `components={{ Dropdown }}`.
 *
 * Two details that matter:
 *
 *  - react-day-picker hands us the choices as `<option>` CHILDREN and expects a
 *    `ChangeEvent<HTMLSelectElement>` back. We read the options out of
 *    `children` and synthesise the minimal event shape its handler actually
 *    touches (`target.value`). Coupled to the library, so it is done in exactly
 *    one place rather than at each call site.
 *
 *  - Nesting: this Select opens inside a Popover which may itself be inside a
 *    Dialog. Radix supports that, and the app already does Select-inside-Dialog
 *    on Leads, Settings and Revenue Attainment. `position="popper"` keeps the
 *    list beside its trigger instead of overlaying it.
 */
import * as React from 'react';
import type { DropdownProps } from 'react-day-picker';

import {
  Select, SelectContent, SelectItem, SelectTrigger, SelectValue,
} from '@/components/ui/select';
import { cn } from '@/lib/utils';

type Choice = { value: string; label: string };

/** Pull `{value,label}` out of the `<option>` children the library supplies. */
const readChoices = (children: React.ReactNode): Choice[] => {
  const out: Choice[] = [];
  React.Children.forEach(children, (child) => {
    if (!React.isValidElement(child)) return;
    const p = child.props as { value?: string | number; children?: React.ReactNode };
    if (p.value === undefined) return;
    out.push({ value: String(p.value), label: String(p.children ?? p.value) });
  });
  return out;
};

export function CalendarDropdown({
  value, onChange, children, name,
}: DropdownProps & { name?: string }) {
  const choices = readChoices(children);
  const current = value === undefined || value === null ? '' : String(value);
  // The year list runs to ~16 entries and the month list to 12; a scrolling
  // list that opens already scrolled to the selection is why this is worth
  // having over the native control.
  const isYear = name === 'years';

  return (
    <Select
      value={current}
      onValueChange={(v) => {
        // The library's handler reads only `event.target.value`; give it exactly
        // that rather than faking a whole synthetic event.
        onChange?.({ target: { value: v } } as React.ChangeEvent<HTMLSelectElement>);
      }}
    >
      <SelectTrigger
        aria-label={isYear ? 'Year' : 'Month'}
        className={cn(
          // Sized for a caption, not a form field: the shared trigger is h-10
          // full-width, which would dwarf the calendar it sits above.
          'h-8 w-auto gap-1 border-0 bg-transparent px-2.5 py-0 text-sm font-medium',
          'shadow-none ring-offset-0 focus:ring-0 hover:bg-accent',
          // Resize the trigger's OWN chevron rather than hiding it and adding
          // another. The first attempt did exactly that, and `[&>svg]:hidden`
          // matched both — the built-in icon AND the replacement — so the
          // caption lost its dropdown affordance entirely. `SelectPrimitive.Icon
          // asChild` renders the svg as a direct child, so this reaches it.
          '[&>svg]:h-3 [&>svg]:w-3 [&>svg]:shrink-0 [&>svg]:opacity-100',
          '[&>svg]:text-muted-foreground',
        )}
      >
        <SelectValue />
      </SelectTrigger>
      <SelectContent
        position="popper"
        side="bottom"
        align="center"
        sideOffset={4}
        collisionPadding={12}
        className={cn('min-w-0', isYear ? 'max-h-64' : 'max-h-72')}
      >
        {choices.map((c) => (
          <SelectItem key={c.value} value={c.value} className="text-sm">
            {c.label}
          </SelectItem>
        ))}
      </SelectContent>
    </Select>
  );
}

export default CalendarDropdown;
