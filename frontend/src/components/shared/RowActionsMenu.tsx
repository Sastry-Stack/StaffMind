import { useState, type ReactNode } from 'react';
import { MoreHorizontal, type LucideIcon } from 'lucide-react';
import {
  DropdownMenu, DropdownMenuTrigger, DropdownMenuContent, DropdownMenuItem, DropdownMenuSeparator,
} from '@/components/ui/dropdown-menu';
import { ConfirmActionDialog } from '@/components/shared/ConfirmActionDialog';

export interface RowAction {
  key: string;
  label: string;
  icon?: LucideIcon;
  tone?: 'default' | 'danger';
  run: () => Promise<void> | void;
  confirm?: {
    title: string;
    message: ReactNode;
    confirmLabel?: string;
    tone?: 'default' | 'danger';
  };
  dividerBefore?: boolean;
  disabled?: boolean;
  disabledReason?: string;
}

export const RowActionsMenu = ({ actions, label = 'Row actions' }: {
  actions: RowAction[];
  label?: string;
}) => {
  const [pending, setPending] = useState<RowAction | null>(null);

  if (actions.length === 0) return null;

  const select = (a: RowAction) => {
    if (a.confirm) setPending(a);
    else void a.run();
  };

  return (
    <div onClick={(e) => e.stopPropagation()} className="flex justify-end">
      <DropdownMenu>
        <DropdownMenuTrigger asChild>
          <button
            type="button"
            aria-label={label}
            className="inline-flex h-7 w-7 items-center justify-center rounded-md text-muted-foreground hover:bg-accent hover:text-foreground focus:outline-none focus:ring-2 focus:ring-ring"
          >
            <MoreHorizontal className="h-4 w-4" />
          </button>
        </DropdownMenuTrigger>
        <DropdownMenuContent
          align="end"
          className={actions.some((a) => a.disabledReason) ? 'w-64' : 'w-44'}
        >
          {actions.map((a) => {
            const Icon = a.icon;
            return (
              <div key={a.key}>
                {a.dividerBefore && <DropdownMenuSeparator />}
                {a.disabled ? (
                  <div
                    className="px-2 py-1.5 text-sm text-muted-foreground"
                    aria-disabled="true"
                    data-disabled-action={a.key}
                  >
                    <div className="flex items-center">
                      {Icon && <Icon className="mr-2 h-4 w-4" />}
                      {a.label}
                    </div>
                    {a.disabledReason && (
                      <div className="mt-0.5 text-xs leading-snug">{a.disabledReason}</div>
                    )}
                  </div>
                ) : (
                  <DropdownMenuItem
                    onSelect={(e) => { e.preventDefault(); select(a); }}
                    className={a.tone === 'danger' ? 'text-destructive focus:text-destructive' : undefined}
                  >
                    {Icon && <Icon className="mr-2 h-4 w-4" />}
                    {a.label}
                  </DropdownMenuItem>
                )}
              </div>
            );
          })}
        </DropdownMenuContent>
      </DropdownMenu>

      {pending?.confirm && (
        <ConfirmActionDialog
          open
          onClose={() => setPending(null)}
          onConfirm={() => pending.run()}
          title={pending.confirm.title}
          message={pending.confirm.message}
          confirmLabel={pending.confirm.confirmLabel}
          tone={pending.confirm.tone}
        />
      )}
    </div>
  );
};

export default RowActionsMenu;
