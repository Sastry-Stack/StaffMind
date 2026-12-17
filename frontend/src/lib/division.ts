import { useCallback, useSyncExternalStore } from 'react';
import { useAuth } from '@/contexts/AuthContext';
import { queryClient } from '@/lib/queryClient';
import { isStaffingManager } from '@/lib/roles';

export type Division = 'services' | 'staffing';

export const DIVISION_HEADER = 'X-StaffMind-Division';
const VIEW_KEY = 'staffmind.viewDivision';
const SWITCH_ROLES = ['org_admin', 'super_admin'];

export const DIVISION_LABEL: Record<Division, string> = {
  services: 'Services',
  staffing: 'Talent Solutions',
};

const listeners = new Set<() => void>();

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

export const enabledDivisionsOf = (user: DivisionUser): Division[] => {
  const known = (user?.enabled_divisions ?? ['services', 'staffing'])
    .filter((d): d is Division => d === 'services' || d === 'staffing');
  return (['services', 'staffing'] as Division[]).filter((d) => known.includes(d));
};

export const canSwitchIn = (user: DivisionUser): boolean =>
  canSwitchDivision(user?.role) && enabledDivisionsOf(user).length > 1;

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
    queryClient.clear();
  }, []);
  return {
    division,
    isStaffing: division === 'staffing',
    canSwitch: canSwitchIn(user),
    enabled: enabledDivisionsOf(user),
    setDivision,
    ready: !isLoading && !!user,
  };
};

export const STAFFING_PATHS = ['/today', '/accounts', '/contacts', '/leads', '/requirements', '/activities', '/brief', '/following'];

const RECRUITER_PATHS = ['/today', '/requirements'];
const STAFFING_ADMIN_PATHS = ['/settings', '/audit-log'];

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
