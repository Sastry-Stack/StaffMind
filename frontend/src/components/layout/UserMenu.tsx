import type { ReactNode } from 'react';
import { Link } from 'react-router-dom';
import { Shield, Globe, User, Settings, LogOut, Check, Building2 } from 'lucide-react';
import {
  DropdownMenu, DropdownMenuContent, DropdownMenuItem,
  DropdownMenuLabel, DropdownMenuSeparator, DropdownMenuTrigger,
} from '../ui/dropdown-menu';

/**
 * The ONE account menu (rule 12) — identity + role + Timezone + Settings +
 * Log Out. Rendered behind two triggers: the top-right avatar (D365-standard
 * account control) and the sidebar-footer identity block. The Timezone dialog
 * and the logout handler live ONCE in the parent (AppLayout) and are invoked
 * via `onOpenTimezone` / `onLogout`, so there is a single implementation of
 * each — this component only lays out the menu.
 */
export interface UserMenuProps {
  /** The clickable element that opens the menu (avatar button or identity row). */
  trigger: ReactNode;
  displayName: string;
  displayEmail: string;
  prettyRole: string;
  /** Whether this role may reach the admin Settings page. */
  canAccessSettings: boolean;
  /** Which line of business this session is looking at. */
  division?: 'services' | 'staffing';
  /** Human label for it ("Services" / "Talent Solutions"). */
  divisionLabel?: string;
  /** Only an org/super admin may look at the other division. When absent the
   *  menu still SHOWS the current one — knowing which product you are in is
   *  not an administrator's privilege. */
  onSwitchDivision?: (d: 'services' | 'staffing') => void;
  /** Open the shared Timezone dialog (owned by the parent). */
  onOpenTimezone: () => void;
  /** Sign out (owned by the parent). */
  onLogout: () => void;
  side?: 'top' | 'bottom' | 'left' | 'right';
  align?: 'start' | 'center' | 'end';
}

export function UserMenu({
  trigger,
  displayName,
  displayEmail,
  prettyRole,
  canAccessSettings,
  division,
  divisionLabel,
  onSwitchDivision,
  onOpenTimezone,
  onLogout,
  side = 'bottom',
  align = 'end',
}: UserMenuProps) {
  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>{trigger}</DropdownMenuTrigger>
      <DropdownMenuContent side={side} align={align} className="w-56">
        <DropdownMenuLabel className="font-normal">
          <div className="flex flex-col space-y-1">
            <p className="text-sm font-medium">{displayName}</p>
            <p className="text-xs text-muted-foreground">{displayEmail}</p>
          </div>
        </DropdownMenuLabel>
        <DropdownMenuSeparator />
        <DropdownMenuItem className="gap-2 text-xs">
          <Shield className="h-3.5 w-3.5 text-primary" />
          <span>Role:</span>
          <span className="ml-auto rounded-full bg-primary/10 px-2 py-0.5 text-xs font-semibold text-primary">
            {prettyRole}
          </span>
        </DropdownMenuItem>
        {/* Division (0098). This lived as a Services|Staffing tab pair pinned
            beside the logo — the most prominent control in the product, for a
            setting almost nobody may change and nobody changes twice a day.
            It belongs with identity: "which company am I, which role am I,
            which side of the business am I looking at".

            Shown to EVERYONE in a division, switchable only by an admin. A
            recruiter cannot change it, but they should still be able to see
            what they are in. */}
        {division ? (
          <>
            <DropdownMenuSeparator />
            <DropdownMenuLabel className="flex items-center gap-2 py-1 text-xs font-normal text-muted-foreground">
              <Building2 className="h-3.5 w-3.5" aria-hidden="true" />
              Division
            </DropdownMenuLabel>
            {onSwitchDivision ? (
              (['services', 'staffing'] as const).map((d) => (
                <DropdownMenuItem
                  key={d}
                  className="gap-2"
                  data-testid={`division-option-${d}`}
                  onSelect={() => onSwitchDivision(d)}
                >
                  <Check
                    className={division === d ? 'h-4 w-4' : 'h-4 w-4 opacity-0'}
                    aria-hidden="true"
                  />
                  <span>{d === 'services' ? 'Services' : 'Talent Solutions'}</span>
                </DropdownMenuItem>
              ))
            ) : (
              <DropdownMenuItem disabled className="gap-2" data-testid="division-current">
                <Check className="h-4 w-4" aria-hidden="true" />
                <span>{divisionLabel ?? division}</span>
              </DropdownMenuItem>
            )}
          </>
        ) : null}
        <DropdownMenuSeparator />
        {/* Personal timezone — EVERY role (self-scoped PATCH /me). preventDefault
            keeps focus off the closing menu; the parent opens the dialog. */}
        <DropdownMenuItem
          className="gap-2"
          onSelect={(e) => { e.preventDefault(); onOpenTimezone(); }}
        >
          <Globe className="h-4 w-4" /> Timezone
        </DropdownMenuItem>
        {canAccessSettings && (
          <>
            <DropdownMenuItem className="gap-2" asChild>
              <Link to="/settings"><User className="h-4 w-4" /> My Profile</Link>
            </DropdownMenuItem>
            <DropdownMenuItem className="gap-2" asChild>
              <Link to="/settings"><Settings className="h-4 w-4" /> Settings</Link>
            </DropdownMenuItem>
          </>
        )}
        <DropdownMenuSeparator />
        <DropdownMenuItem
          className="gap-2 text-destructive focus:text-destructive"
          onSelect={onLogout}
        >
          <LogOut className="h-4 w-4" /> Log Out
        </DropdownMenuItem>
      </DropdownMenuContent>
    </DropdownMenu>
  );
}
