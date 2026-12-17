import { type ReactNode } from 'react';
import { Link } from 'react-router-dom';
import { motion } from 'framer-motion';
import type { LucideIcon } from 'lucide-react';

export type DeckTone =
  | 'primary'
  | 'success'
  | 'info'
  | 'warning'
  | 'destructive'
  | 'chart-5'
  | 'muted';

const TONE_CLASS: Record<DeckTone, { wrap: string; icon: string; label: string }> = {
  primary: {
    wrap: 'from-primary/20 to-primary/5 border-primary/20',
    icon: 'text-primary',
    label: 'text-primary',
  },
  success: {
    wrap: 'from-success/20 to-success/5 border-success/20',
    icon: 'text-success',
    label: 'text-success',
  },
  info: {
    wrap: 'from-info/20 to-info/5 border-info/20',
    icon: 'text-info',
    label: 'text-info',
  },
  warning: {
    wrap: 'from-warning/20 to-warning/5 border-warning/20',
    icon: 'text-warning',
    label: 'text-warning',
  },
  destructive: {
    wrap: 'from-destructive/20 to-destructive/5 border-destructive/20',
    icon: 'text-destructive',
    label: 'text-destructive',
  },
  'chart-5': {
    wrap: 'from-chart-5/20 to-chart-5/5 border-chart-5/20',
    icon: 'text-chart-5',
    label: 'text-chart-5',
  },
  muted: {
    wrap: 'from-muted to-muted/30 border-border',
    icon: 'text-foreground',
    label: 'text-foreground',
  },
};

export type DeckCardProps = {
  icon: LucideIcon;
  label: string;
  value?: ReactNode;
  sub?: ReactNode;
  tone?: DeckTone;
  href?: string;
  onClick?: () => void;
  delay?: number;
  active?: boolean;
  disableHover?: boolean;
  className?: string;
};

export const DeckCard = ({
  icon: Icon,
  label,
  value,
  sub,
  tone = 'primary',
  href,
  onClick,
  delay = 0,
  active = false,
  disableHover = false,
  className = '',
}: DeckCardProps) => {
  const t = TONE_CLASS[tone];
  const interactive = !!(href || onClick);
  const hover = interactive && !disableHover
    ? 'transition-all hover:shadow-glow hover:scale-[1.04] hover:border-primary/40 cursor-pointer'
    : '';
  const activeRing = active ? 'shadow-glow ring-2 ring-primary/40' : '';
  const inner = (
    <motion.div
      initial={{ opacity: 0, scale: 0.95, y: 8 }}
      animate={{ opacity: 1, scale: 1, y: 0 }}
      transition={{ delay }}
      className={`group relative overflow-hidden rounded-xl border bg-gradient-to-br p-4 ${t.wrap} ${hover} ${activeRing} ${className}`}
    >
      <Icon className={`mb-2 h-5 w-5 ${t.icon} transition-transform ${interactive ? 'group-hover:scale-110' : ''}`} />
      {value !== undefined && (
        <p className="text-2xl font-bold leading-tight tabular-nums break-words">{value}</p>
      )}
      <p className={`text-xs font-semibold leading-tight ${t.label}`}>{label}</p>
      {sub && (
        <p className="mt-0.5 text-xs text-muted-foreground">{sub}</p>
      )}
      <div className="pointer-events-none absolute right-1.5 bottom-1.5 opacity-[0.10] transition-opacity group-hover:opacity-[0.18]">
        <Icon className="h-9 w-9" />
      </div>
    </motion.div>
  );
  if (href) {
    return <Link to={href} className="block">{inner}</Link>;
  }
  if (onClick) {
    return (
      <button type="button" onClick={onClick} className="block w-full text-left">
        {inner}
      </button>
    );
  }
  return inner;
};
