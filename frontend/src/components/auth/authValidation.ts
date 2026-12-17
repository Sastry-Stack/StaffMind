
export const isValidEmailShape = (email: string): boolean => {
  const e = email.trim().toLowerCase();
  return /^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(e);
};

export const emailShapeError = (email: string): string | null => {
  const e = email.trim();
  if (e.length === 0) return null;
  if (!e.includes('@')) return 'Enter a full email address.';
  if (!isValidEmailShape(e)) return 'That email doesn’t look quite right.';
  return null;
};

export const isEmailComplete = (email: string): boolean =>
  email.trim().length > 0 && isValidEmailShape(email);
