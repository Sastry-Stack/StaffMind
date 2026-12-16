/**
 * Business division — Services vs Staffing (mirrors src/core/division.py).
 *
 * Every user works in ONE division, set by an administrator in Settings →
 * Users (Services by default). The app renders the Staffing StaffMind for a Staffing
 * user and exactly today's Services StaffMind for everyone else.
 *
 * Administrators sit above the partition and may VIEW either division. Their
 * choice is kept per browser and sent on every request as `X-StaffMind-Division`
 * (lib/api/client.ts). The SERVER decides what that header is worth: it is
 * honoured for org_admin / super_admin only and ignored for everybody else,
 * so a stale value in a shared browser can never widen a rep's access.
 *
 * Like every gate in the frontend this is UX, not security — the server
 * filters every read to the caller's division regardless of what the UI shows.
 */
import { useCallback, useSyncExternalStore } from 'react';
import { useAuth } from '@/contexts/AuthContext';
import { queryClient } from '@/lib/queryClient';
import { isStaffingManager } from '@/lib/roles';

export type Division = 'services' | 'staffing';

export const DIVISION_HEADER = 'X-StaffMind-Division';
const VIEW_KEY = 'staffmind.viewDivision';
const SWITCH_ROLES = ['org_admin', 'super_admin'];

// Srikanth, 2026-11-30: "don't call it staffing, call it talent solutions."
// The KEY stays `staffing` — it is the partition key, written on every row of
// seven tables, and this codebase keeps a label/key split on purpose (the lead
// status `converted` backs "Closed Won" the same way). Renaming a stored value
// for a word is how a vocabulary change becomes a data migration.
export const DIVISION_LABEL: Record<Division, string> = {
  services: 'Services',
  staffing: 'Talent Solutions',
};

const listeners = new Set<() => void>();

/** The administrator's chosen view, or null. Never throws (private mode). */
export const readViewDivision = (): Division | null => {
  try {
    const v = localStorage.getItem(VIEW_KEY);
    return v === 'services' || v === 'staffing' ? v : null;
  } catch {
    return null;
  }
};

const writeViewDivision = (d: Division | null) => {
  try {
    if (d) localStorage.setItem(VIEW_KEY, d);
    else localStorage.removeItem(VIEW_KEY);
  } catch {
    /* storage unavailable — the choice lasts for this page only */
  }
  listeners.forEach((l) => l());
};

const subscribe = (l: () => void) => {
  listeners.add(l);
  return () => listeners.delete(l);
};

export const canSwitchDivision = (role?: string | null): boolean =>
  !!role && SWITCH_ROLES.includes(role);

type DivisionUser = {
  role?: string | null;
  division?: string | null;
  enabled_divisions?: string[] | null;
} | null | undefined;

/** The divisions the user's ORGANISATION has (`enabled_divisions`, set by the
 *  Platform Admin — migration 0112). An older backend that does not send it
 *  means "both", which is what every org had before the setting existed. */
export const enabledDivisionsOf = (user: DivisionUser): Division[] => {
  const known = (user?.enabled_divisions ?? ['services', 'staffing'])
    .filter((d): d is Division => d === 'services' || d === 'staffing');
  return (['services', 'staffing'] as Division[]).filter((d) => known.includes(d));
};

/** May this person switch divisions — an administrator, in an org that has
 *  BOTH divisions. With one division there is nothing to switch to. */
export const canSwitchIn = (user: DivisionUser): boolean =>
  canSwitchDivision(user?.role) && enabledDivisionsOf(user).length > 1;

/** The division the app is showing for this user right now — always one the
 *  org has. Mirrors `resolve_division` in src/core/division.py: an admin's
 *  chosen view counts only while that StaffMind is on, and an admin whose home StaffMind
 *  is off lands in the one that is. */
export const effectiveDivision = (
  user: DivisionUser,
  view: Division | null = readViewDivision(),
): Division => {
  const enabled = enabledDivisionsOf(user);
  const home: Division = user?.division === 'staffing' ? 'staffing' : 'services';
  if (canSwitchDivision(user?.role)) {
    if (view && enabled.includes(view)) return view;
    if (enabled.includes(home)) return home;
    return enabled[0] ?? home;
  }
  return home;
};

export const useDivision = () => {
  const { user, isLoading } = useAuth();
  const view = useSyncExternalStore(subscribe, readViewDivision, () => null);
  const division = effectiveDivision(user, view);
  const setDivision = useCallback((d: Division) => {
    writeViewDivision(d);
    // Everything cached belongs to the division being left; nothing may be
    // shown from it in the other one.
    queryClient.clear();
  }, []);
  return {
    division,
    isStaffing: division === 'staffing',
    canSwitch: canSwitchIn(user),
    /** The divisions this organisation has (Platform Admin, migration 0112). */
    enabled: enabledDivisionsOf(user),
    setDivision,
    /**
     * Whether `division` is the ANSWER or a guess.
     *
     * `effectiveDivision` reads the user's own division, and before the
     * session resolves there is no user — so it returns the default, which is
     * Services. For the nav that is a harmless flicker. For a page fork it is
     * not: a Staffing user's Today mounted the SERVICES page for one render,
     * which fetched `/api/v1/today` and was refused by the route partition,
     * putting a "Permission denied" toast over a board that was about to load
     * perfectly well.
     *
     * So a fork waits for this rather than acting on a default. Anything that
     * only renders chrome can keep using `division` directly.
     */
    ready: !isLoading && !!user,
  };
};

/** Routes the Staffing StaffMind has. Anything else redirects to Today in Staffing
 *  (administrators also keep Settings and the Audit Log). Mirrors the server's
 *  deny-by-default STAFFING_ROUTE_PREFIXES.
 *
 *  Company research (`/brief`, `/following`) is Talent Solutions' first: the
 *  server opens `/api/v1/research` to Staffing (RESEARCH_DIVISIONS), and every
 *  research link still hides itself while the org's switch is off. */
// '/activities' (2026-12-11, Srikanth): the Activities page - timeline,
// calendar, tasks - showing the viewer's own division only. Not for
// recruiters (RECRUITER_PATHS below).
export const STAFFING_PATHS = ['/today', '/accounts', '/contacts', '/leads', '/requirements', '/activities', '/brief', '/following'];

/** A RECRUITER's surface, narrower again (0105).
 *
 *  Srikanth, 2026-11-30: "they won't see any of these, they will just see the
 *  positions assigned to them, and a leaderboard."
 *
 *  Not a trust judgement — those screens are not their job, and a directory of
 *  every client the firm has is not something a seat-filling role needs in
 *  order to fill seats. Today carries the leaderboard; Requirements is
 *  narrowed further SERVER-side to the roles they are assigned, so this list
 *  and the data behind it agree.
 *
 *  Mirrors RECRUITER_ROUTE_PREFIXES in src/core/division.py — the server is
 *  the real gate; hiding a link they cannot use is convenience. */
const RECRUITER_PATHS = ['/today', '/requirements'];
const STAFFING_ADMIN_PATHS = ['/settings', '/audit-log'];

/** Settings, for the recycle bin only.
 *
 *  A `staffing_head` is in DELETE_ROLES, so they can soft-delete a requirement
 *  — and the bin that undoes it is a tab inside Settings, which the five
 *  Staffing paths did not include. Delete worked and restore was unreachable,
 *  which makes "recoverable" untrue for the one role most likely to use it.
 *
 *  Opening Settings costs nothing else: every tab in it is gated on its own
 *  role, so a Staffing Head who is not an administrator sees that one tab.
 *  Tombstone: `recycleBinReach.test.ts`. */
const STAFFING_RECOVERY_PATHS = ['/settings'];

export const staffingCanAccess = (path: string, role?: string | null): boolean => {
  const allowed = canSwitchDivision(role)
    ? [...STAFFING_PATHS, ...STAFFING_ADMIN_PATHS]
    : isStaffingManager(role)
      ? [...STAFFING_PATHS, ...STAFFING_RECOVERY_PATHS]
      : role === 'recruiter'
        ? RECRUITER_PATHS
        : STAFFING_PATHS;
  return allowed.some((p) => path === p || path.startsWith(p + '/'));
};
