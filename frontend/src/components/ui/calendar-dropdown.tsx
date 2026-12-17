import * as React from 'react';
import type { DropdownProps } from 'react-day-picker';

import {
  Select, SelectContent, SelectItem, SelectTrigger, SelectValue,
} from '@/components/ui/select';
import { cn } from '@/lib/utils';

type Choice = { value: string; label: string };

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
  const isYear = name === 'years';

  return (
    <Select
      value={current}
      onValueChange={(v) => {
        onChange?.({ target: { value: v } } as React.ChangeEvent<HTMLSelectElement>);
      }}
    >
      <SelectTrigger
        aria-label={isYear ? 'Year' : 'Month'}
        className={cn(
          'h-8 w-auto gap-1 border-0 bg-transparent px-2.5 py-0 text-sm font-medium',
          'shadow-none ring-offset-0 focus:ring-0 hover:bg-accent',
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
