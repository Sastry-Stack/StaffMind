export interface ActualsInput {
  total?: number | null;
  attainmentPct?: number | null;
  hasRows?: boolean;
}

export interface ActualsState {
  connected: boolean;
  headline: string;
  detail: string;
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
