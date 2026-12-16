/**
 * describeActuals — is Ledger 4 actually being fed, or merely empty?
 *
 * Actuals (realized revenue) come from Delivery/PMO, not from StaffMind. Until that
 * integration is connected the ledger has nothing in it, and rendering a
 * dollar figure with a "% of plan" implies a measurement nobody is taking.
 * That is how a single leftover build-test row came to display
 * "$120,000 · 7.5% of plan" beside "95.6% attained" on the leadership page —
 * a real number, but a false impression, which is harder to catch than an
 * obviously fake one.
 *
 * The distinction this encodes: **absence is not zero.** "No one has recorded
 * anything" and "we delivered nothing" are different facts and must not render
 * the same way. Only the first suppresses the percentage.
 */
export interface ActualsInput {
  /** FX-converted sum of every actuals row for the year. */
  total?: number | null;
  /** Realized ÷ target, as a percentage. Null when no target is set. */
  attainmentPct?: number | null;
  /**
   * True when the ledger has rows even if they net to zero — actuals are
   * append-only with signed corrections, so a fully reversed recognition is a
   * FED ledger reading zero, not an unfed one.
   */
  hasRows?: boolean;
}

export interface ActualsState {
  /** Has anything ever been recognised? Drives absence vs. data. */
  connected: boolean;
  /** Short label for the section. */
  headline: string;
  /** The honest explanation shown underneath. */
  detail: string;
  /** Never show a percentage over an unfed ledger. */
  showPercent: boolean;
}

const NOT_CONNECTED_DETAIL =
  'Recognised revenue is owned by Delivery/PMO and flows back into StaffMind by ' +
  'feed or operator entry. Nothing has been recorded yet, so there is no ' +
  'realisation to report — this is an empty ledger, not zero delivery.';

export function describeActuals(input: ActualsInput): ActualsState {
  const total = typeof input.total === 'number' ? input.total : 0;
  const pct = typeof input.attainmentPct === 'number' ? input.attainmentPct : null;
  const connected = input.hasRows === true || total !== 0;

  if (!connected) {
    return {
      connected: false,
      headline: 'Not connected',
      detail: NOT_CONNECTED_DETAIL,
      showPercent: false,
    };
  }
  return {
    connected: true,
    headline: pct != null ? `${pct.toFixed(1)}% of plan recognised` : 'Recognised to date',
    detail:
      'Realized revenue from Delivery/PMO, keyed by opportunity × fiscal ' +
      'period. A separate ledger from bookings — StaffMind reads it, never writes it.',
    showPercent: pct != null,
  };
}
