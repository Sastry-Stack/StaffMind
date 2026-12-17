
export type Tone =
  | 'primary'
  | 'success'
  | 'warning'
  | 'destructive'
  | 'info'
  | 'neutral';

export interface ToneClasses {
  soft: string;
  solid: string;
  text: string;
  border: string;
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
