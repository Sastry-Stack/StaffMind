/**
 * RowActionsMenu — the ONE per-row action menu for every listing grid
 * (CLAUDE.md rule 12: one component, reused; rule 13: soft-delete-only,
 * RBAC-gated lifecycle). Renders a `⋯` trigger → a shadcn DropdownMenu of
 * actions; actions carrying a `confirm` route through the shared
 * ConfirmActionDialog before running. Callers pass ONLY the actions the user
 * is allowed to perform (role-gated at the call site) — an empty list renders
 * nothing.
 *
 * The trigger stops event propagation so opening the menu never fires the
 * row's onRowClick (which would navigate away).
 */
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
  /** The async effect (API call + toast + refetch). */
  run: () => Promise<void> | void;
  /** When set, the item opens the shared confirm dialog before running. */
  confirm?: {
    title: string;
    message: ReactNode;
    confirmLabel?: string;
    tone?: 'default' | 'danger';
  };
  /** Draw a divider above this item (e.g. before a destructive action). */
  dividerBefore?: boolean;
  /** Render the item inert instead of omitting it, with `disabledReason` shown
   *  underneath. Prefer this over dropping an action the user expects to find:
   *  an admin who cannot see Delete at all concludes the product has no delete,
   *  whereas "Delete — Converted: this lead now lives on as its opportunity"
   *  answers the question. Honest absence, not silent absence. */
  disabled?: boolean;
  /** Why the action is unavailable. Required in spirit whenever `disabled` is
   *  set — a greyed row with no explanation is the same dead end. */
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
    // Contain clicks so the row's onRowClick (navigate/open) never fires.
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
        {/* Wider only when an explanation has to fit: a reason sentence wraps to
            four lines at w-44, but menus without one should not grow. */}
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
                  // Inert but VISIBLE, with the reason. Not a DropdownMenuItem:
                  // a disabled item is unfocusable, so its reason would be
                  // unreachable by keyboard and invisible to a screen reader.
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
                      // text-xs is 12px — the density floor, not below it.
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
