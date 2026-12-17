
export const BRAND_NAME = 'StaffMind';

export const VENDOR_NAME = 'Pinacca Inc.';

export const documentTitle = (pageName?: string): string =>
  pageName ? `${BRAND_NAME} — ${pageName}` : BRAND_NAME;
