export type Currency =
  | 'USD'
  | 'EUR'
  | 'GBP'
  | 'JPY'
  | 'AUD'
  | 'CAD'
  | 'CHF'
  | 'INR';

export const currencySymbols: Record<Currency, string> = {
  USD: '$',
  EUR: '€',
  GBP: '£',
  JPY: '¥',
  AUD: 'A$',
  CAD: 'C$',
  CHF: 'CHF',
  INR: '₹',
};

export const formatCurrency = (value: number, currency: Currency = 'USD') => {
  return new Intl.NumberFormat('en-US', {
    style: 'currency',
    currency,
    maximumFractionDigits: 0,
  }).format(value);
};

export const formatCurrencyShort = (
  value: number,
  currency: Currency = 'USD',
) => {
  const sym = currencySymbols[currency];
  if (value >= 1_000_000) return `${sym}${(value / 1_000_000).toFixed(1)}M`;
  if (value >= 1_000) return `${sym}${(value / 1_000).toFixed(0)}K`;
  return `${sym}${value}`;
};


export const formatMoney = (
  raw: string | number | null | undefined,
  currency = 'USD',
): string => {
  const n = typeof raw === 'number' ? raw : parseFloat(String(raw ?? '0'));
  if (!Number.isFinite(n)) return '—';
  const c: Currency = (Object.keys(currencySymbols) as Currency[]).includes(
    currency as Currency,
  )
    ? (currency as Currency)
    : 'USD';
  return formatCurrency(n, c);
};

export const formatMoneyShort = (
  raw: string | number | null | undefined,
  currency = 'USD',
): string => {
  const n = typeof raw === 'number' ? raw : parseFloat(String(raw ?? '0'));
  if (!Number.isFinite(n)) return '—';
  const c: Currency = (Object.keys(currencySymbols) as Currency[]).includes(
    currency as Currency,
  )
    ? (currency as Currency)
    : 'USD';
  return formatCurrencyShort(n, c);
};

export const timeAgo = (iso: string | Date | null | undefined): string => {
  if (!iso) return '';
  const d = typeof iso === 'string' ? new Date(iso) : iso;
  const ms = Date.now() - d.getTime();
  if (!Number.isFinite(ms)) return '';
  const mins = Math.floor(ms / 60_000);
  if (mins < 1) return 'just now';
  if (mins < 60) return `${mins}m ago`;
  const hours = Math.floor(mins / 60);
  if (hours < 24) return `${hours}h ago`;
  const days = Math.floor(hours / 24);
  if (days < 30) return `${days}d ago`;
  const months = Math.floor(days / 30);
  if (months < 12) return `${months}mo ago`;
  return `${Math.floor(months / 12)}y ago`;
};


const _deviceTz = (): string => {
  try {
    return Intl.DateTimeFormat().resolvedOptions().timeZone || 'UTC';
  } catch {
    return 'UTC';
  }
};

let _userTz: string = _deviceTz();

const _isValidZone = (tz: string): boolean => {
  try {
    new Intl.DateTimeFormat('en-US', { timeZone: tz });
    return true;
  } catch {
    return false;
  }
};

const _tzListeners = new Set<() => void>();

export const subscribeUserTimeZone = (cb: () => void): (() => void) => {
  _tzListeners.add(cb);
  return () => {
    _tzListeners.delete(cb);
  };
};

export const setUserTimeZone = (tz: string | null | undefined): void => {
  const prev = _userTz;
  if (!tz) {
    _userTz = _deviceTz();
  } else if (_isValidZone(tz)) {
    _userTz = tz;
  }
  if (_userTz !== prev) _tzListeners.forEach((cb) => cb());
};

export const getUserTimeZone = (): string => _userTz;


const _zoneOffsetMs = (zone: string, utcMs: number): number => {
  const dtf = new Intl.DateTimeFormat('en-US', {
    timeZone: zone, hourCycle: 'h23',
    year: 'numeric', month: '2-digit', day: '2-digit',
    hour: '2-digit', minute: '2-digit', second: '2-digit',
  });
  const p: Record<string, string> = {};
  for (const part of dtf.formatToParts(new Date(utcMs))) p[part.type] = part.value;
  const h = p.hour === '24' ? 0 : Number(p.hour);
  const asIfUtc = Date.UTC(Number(p.year), Number(p.month) - 1, Number(p.day), h, Number(p.minute), Number(p.second));
  return asIfUtc - Math.floor(utcMs / 1000) * 1000;
};

const _zonedWallClockToUtc = (
  y: number, m: number, d: number, hh: number, mm: number, ss: number, ms: number, zone: string,
): Date => {
  const guess = Date.UTC(y, m - 1, d, hh, mm, ss, ms);
  const utc1 = guess - _zoneOffsetMs(zone, guess);
  const utc2 = guess - _zoneOffsetMs(zone, utc1);
  return new Date(utc2);
};

export const localTodayISO = (): string => {
  const parts = new Intl.DateTimeFormat('en-CA', {
    timeZone: _userTz, year: 'numeric', month: '2-digit', day: '2-digit',
  }).format(new Date());
  return parts;
};

export const localDayISO = (input: string | Date | number): string => {
  const d = input instanceof Date ? input : new Date(input);
  if (Number.isNaN(d.getTime())) return '';
  return new Intl.DateTimeFormat('en-CA', {
    timeZone: _userTz, year: 'numeric', month: '2-digit', day: '2-digit',
  }).format(d);
};

export const instantRangeToUtc = (
  from: string | null,
  to: string | null,
): { from: string | null; to: string | null } => {
  const parse = (s: string): [number, number, number] => {
    const [y, m, d] = s.split('-').map(Number);
    return [y, m, d];
  };
  const fromIso = from
    ? _zonedWallClockToUtc(...parse(from), 0, 0, 0, 0, _userTz).toISOString()
    : null;
  const toIso = to
    ? _zonedWallClockToUtc(...parse(to), 23, 59, 59, 999, _userTz).toISOString()
    : null;
  return { from: fromIso, to: toIso };
};

export const localInputToUtc = (value: string | null | undefined): string | null => {
  if (!value) return null;
  const m = /^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2})(?::(\d{2}))?/.exec(value);
  if (!m) return null;
  const [, y, mo, d, hh, mm, ss] = m;
  return _zonedWallClockToUtc(
    Number(y), Number(mo), Number(d), Number(hh), Number(mm), Number(ss ?? 0), 0, _userTz,
  ).toISOString();
};

export const utcToLocalInput = (input: string | Date | null | undefined): string => {
  if (!input) return '';
  const d = input instanceof Date ? input : new Date(input);
  if (Number.isNaN(d.getTime())) return '';
  const p: Record<string, string> = {};
  for (const part of new Intl.DateTimeFormat('en-US', {
    timeZone: _userTz, hourCycle: 'h23',
    year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit',
  }).formatToParts(d)) p[part.type] = part.value;
  const hh = p.hour === '24' ? '00' : p.hour;
  return `${p.year}-${p.month}-${p.day}T${hh}:${p.minute}`;
};


const _DATE_ONLY = /^\d{4}-\d{2}-\d{2}$/;
const _DATE_OPTS: Intl.DateTimeFormatOptions = { year: 'numeric', month: 'long', day: 'numeric' };
const _DATE_SHORT_OPTS: Intl.DateTimeFormatOptions = { year: 'numeric', month: 'short', day: 'numeric' };
const _TIME_OPTS: Intl.DateTimeFormatOptions = { hour: 'numeric', minute: '2-digit' };
const _TIME_SEC_OPTS: Intl.DateTimeFormatOptions = {
  hour: 'numeric', minute: '2-digit', second: '2-digit',
};

export const formatDate = (input: string | Date | number | null | undefined): string => {
  if (input === null || input === undefined || input === '') return '—';
  try {
    if (typeof input === 'string' && _DATE_ONLY.test(input)) {
      const d = new Date(`${input}T00:00:00Z`);
      if (Number.isNaN(d.getTime())) return '—';
      return new Intl.DateTimeFormat('en-US', { timeZone: 'UTC', ..._DATE_OPTS }).format(d);
    }
    const d = input instanceof Date ? input : new Date(input);
    if (Number.isNaN(d.getTime())) return '—';
    return new Intl.DateTimeFormat('en-US', { timeZone: _userTz, ..._DATE_OPTS }).format(d);
  } catch {
    return '—';
  }
};

export const formatDateShort = (input: string | Date | number | null | undefined): string => {
  if (input === null || input === undefined || input === '') return '—';
  try {
    if (typeof input === 'string' && _DATE_ONLY.test(input)) {
      const d = new Date(`${input}T00:00:00Z`);
      if (Number.isNaN(d.getTime())) return '—';
      return new Intl.DateTimeFormat('en-US', { timeZone: 'UTC', ..._DATE_SHORT_OPTS }).format(d);
    }
    const d = input instanceof Date ? input : new Date(input);
    if (Number.isNaN(d.getTime())) return '—';
    return new Intl.DateTimeFormat('en-US', { timeZone: _userTz, ..._DATE_SHORT_OPTS }).format(d);
  } catch {
    return '—';
  }
};

export const formatDateTimeWithZone = (input: string | Date | number | null | undefined): string => {
  const base = formatDateTime(input);
  if (base === '—') return base;
  try {
    const d = input instanceof Date ? input : new Date(input as string | number);
    const zone = new Intl.DateTimeFormat('en-US', { timeZone: _userTz, timeZoneName: 'short' })
      .formatToParts(d).find((p) => p.type === 'timeZoneName')?.value;
    return zone ? `${base} ${zone}` : base;
  } catch {
    return base;
  }
};

export const utcLabel = (input: string | Date | number | null | undefined): string => {
  if (input === null || input === undefined || input === '') return '';
  try {
    const d = input instanceof Date ? input : new Date(input);
    if (Number.isNaN(d.getTime())) return '';
    return `${d.toISOString().slice(0, 16).replace('T', ' ')} UTC`;
  } catch {
    return '';
  }
};

export const formatTime = (input: string | Date | number | null | undefined): string => {
  if (input === null || input === undefined || input === '') return '—';
  try {
    if (typeof input === 'string' && _DATE_ONLY.test(input)) return '—';
    const d = input instanceof Date ? input : new Date(input);
    if (Number.isNaN(d.getTime())) return '—';
    return new Intl.DateTimeFormat('en-US', { timeZone: _userTz, ..._TIME_OPTS }).format(d);
  } catch {
    return '—';
  }
};

export const formatTimeWithSeconds = (
  input: string | Date | number | null | undefined,
): string => {
  if (input === null || input === undefined || input === '') return '—';
  try {
    if (typeof input === 'string' && _DATE_ONLY.test(input)) return '—';
    const d = input instanceof Date ? input : new Date(input);
    if (Number.isNaN(d.getTime())) return '—';
    return new Intl.DateTimeFormat('en-US', { timeZone: _userTz, ..._TIME_SEC_OPTS }).format(d);
  } catch {
    return '—';
  }
};

export const formatDateTime = (input: string | Date | number | null | undefined): string => {
  if (input === null || input === undefined || input === '') return '—';
  try {
    if (typeof input === 'string' && _DATE_ONLY.test(input)) return formatDate(input);
    const d = input instanceof Date ? input : new Date(input);
    if (Number.isNaN(d.getTime())) return '—';
    const date = new Intl.DateTimeFormat('en-US', { timeZone: _userTz, ..._DATE_OPTS }).format(d);
    const time = new Intl.DateTimeFormat('en-US', { timeZone: _userTz, ..._TIME_OPTS }).format(d);
    return `${date} at ${time}`;
  } catch {
    return '—';
  }
};
