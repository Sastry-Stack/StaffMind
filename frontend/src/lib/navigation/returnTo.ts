import { useLocation, type Location } from 'react-router-dom';

/**
 * Carrying a list view across a trip to a record page, and back.
 *
 * THE BUG THIS EXISTS FOR
 * -----------------------
 * `pages/Opportunities.tsx` deliberately keeps its filters in the query
 * string so the active view survives navigation — the comment there says so
 * outright. But `DealDetail`'s breadcrumb, its "Back to Opportunities" pill
 * and its post-delete redirect were all bare `to="/opportunities"`, so the
 * one affordance the page offers for going back threw that view away. A user
 * who filtered to twelve deals, opened one, and clicked Back landed on the
 * unfiltered list.
 *
 * The browser's own Back button always worked, because the history entry
 * carries the search string. That asymmetry is what made it feel like a bug
 * rather than a missing feature: the same gesture worked one way and not the
 * other.
 *
 * WHY HISTORY STATE RATHER THAN `navigate(-1)`
 * --------------------------------------------
 * `navigate(-1)` would fix the Back pill and nothing else. It cannot give the
 * breadcrumb a real `href` (so middle-click and open-in-new-tab break), and
 * after deleting a record it would navigate back TO the record that no longer
 * exists. Carrying the origin forward gives all three call sites one real URL
 * they can use as a link, a redirect target, or both.
 *
 * It also degrades honestly: a deal opened from Today, from search, or from a
 * pasted link has no origin to return to, and gets the plain list.
 */

/** The key we stash the origin under. Internal — go through the helpers. */
const RETURN_KEY = 'returnTo';

/**
 * Build the `state` for a navigation INTO a record, remembering the list the
 * user is leaving (path + query, so filters and page survive).
 *
 * ```ts
 * onRowClick={(o) => navigate(`/deals/${o.id}`, returnToState(location))}
 * ```
 */
export const returnToState = (
  location: Pick<Location, 'pathname' | 'search'>,
): { state: Record<string, string> } => ({
  state: { [RETURN_KEY]: `${location.pathname}${location.search}` },
});

/**
 * Read the origin back on the record page, falling back to the bare list.
 *
 * The fallback matters: most routes into a record page do not come from a
 * list at all, and a record page must never depend on having been reached a
 * particular way.
 */
export const useReturnTo = (fallback: string): string => {
  const location = useLocation();
  const state = location.state as Record<string, unknown> | null;
  const value = state?.[RETURN_KEY];
  // Only ever an in-app path. A value arriving from history state is not
  // attacker-controlled in any meaningful way here, but an absolute URL in a
  // `to=` would still be an open redirect waiting to be copied into somewhere
  // it matters, so this refuses anything that is not a rooted relative path.
  if (typeof value === 'string' && value.startsWith('/') && !value.startsWith('//')) {
    return value;
  }
  return fallback;
};
