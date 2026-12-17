import { useLocation, type Location } from 'react-router-dom';


const RETURN_KEY = 'returnTo';

export const returnToState = (
  location: Pick<Location, 'pathname' | 'search'>,
): { state: Record<string, string> } => ({
  state: { [RETURN_KEY]: `${location.pathname}${location.search}` },
});

export const useReturnTo = (fallback: string): string => {
  const location = useLocation();
  const state = location.state as Record<string, unknown> | null;
  const value = state?.[RETURN_KEY];
  if (typeof value === 'string' && value.startsWith('/') && !value.startsWith('//')) {
    return value;
  }
  return fallback;
};
