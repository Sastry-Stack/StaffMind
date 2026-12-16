/**
 * Enterprise Design System — shared tone tokens.
 *
 * ONE mapping from a semantic tone to the token-based Tailwind classes every
 * DS component uses (badges, metrics, pills, states). Colours come from the
 * CSS-variable design tokens in index.css (--success, --warning, --info,
 * --destructive, --primary, --muted) so light/dark switch automatically.
 *
 * Do not hand-roll `bg-success/10 text-success` in components — import `tone`
 * or `toneClasses(t)` so the palette stays consistent everywhere.
 */

export type Tone =
  | 'primary'
  | 'success'
  | 'warning'
  | 'destructive'
  | 'info'
  | 'neutral';

export interface ToneClasses {
  /** Tinted soft background (chips, tiles). */
  soft: string;
  /** Solid-ish accent background (dots, fills). */
  solid: string;
  /** Foreground text/icon colour. */
  text: string;
  /** Border colour for outlined surfaces. */
  border: string;
  /** Small status dot. */
  dot: string;
}

const MAP: Record<Tone, ToneClasses> = {
  primary: {
    soft: 'bg-primary/10',
    solid: 'bg-primary',
    text: 'text-primary',
    border: 'border-primary/30',
    dot: 'bg-primary',
  },
  success: {
    soft: 'bg-success/10',
    solid: 'bg-success',
    text: 'text-success',
    border: 'border-success/30',
    dot: 'bg-success',
  },
  warning: {
    soft: 'bg-warning/10',
    solid: 'bg-warning',
    text: 'text-warning',
    border: 'border-warning/30',
    dot: 'bg-warning',
  },
  destructive: {
    soft: 'bg-destructive/10',
    solid: 'bg-destructive',
    text: 'text-destructive',
    border: 'border-destructive/30',
    dot: 'bg-destructive',
  },
  info: {
    soft: 'bg-info/10',
    solid: 'bg-info',
    text: 'text-info',
    border: 'border-info/30',
    dot: 'bg-info',
  },
  neutral: {
    soft: 'bg-muted',
    solid: 'bg-muted-foreground',
    text: 'text-muted-foreground',
    border: 'border-border',
    dot: 'bg-muted-foreground',
  },
};

export const toneClasses = (t: Tone): ToneClasses => MAP[t];
