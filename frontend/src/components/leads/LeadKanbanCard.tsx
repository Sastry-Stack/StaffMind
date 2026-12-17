import { motion } from 'framer-motion';
import { User, AlertCircle, GripVertical, Sparkles, Flame } from 'lucide-react';
import type { Lead } from '@/lib/types';


export type LeadKanbanCardProps = {
  lead: Lead;
  onSelect: (id: string) => void;
  onDragStart: (e: React.DragEvent<HTMLDivElement>, lead: Lead) => void;
};

export const LeadKanbanCard = ({ lead, onSelect, onDragStart }: LeadKanbanCardProps) => {
  const stale = (() => {
    const sourceTs = lead.firstContactAt ?? lead.createdAt;
    if (!sourceTs) return null;
    const ms = Date.parse(sourceTs);
    if (!Number.isFinite(ms)) return null;
    const days = Math.floor((Date.now() - ms) / 86_400_000);
    if (days < 7) return null;
    return { days, escalate: days >= 14 };
  })();

  const score = typeof lead.score === 'number' ? lead.score : null;

  return (
    <motion.div
      draggable
      onDragStart={(e) => onDragStart(e, lead)}
      onClick={() => onSelect(lead.id)}
      initial={{ opacity: 0, y: 8 }}
      animate={{ opacity: 1, y: 0 }}
      exit={{ opacity: 0, scale: 0.95 }}
      transition={{ duration: 0.18 }}
      className="group cursor-grab active:cursor-grabbing rounded-xl border border-border bg-card p-3 shadow-card transition-all hover:-translate-y-0.5 hover:border-primary/40 hover:shadow-glow"
    >
      <div className="flex items-start gap-2">
        <div className="min-w-0 flex-1">
          <p className="truncate text-sm font-semibold">{lead.name}</p>
          {(lead.mqlStatus === 'agent_recommended' || stale || lead.value > 100000) && (
            <div className="mt-1 flex items-center gap-1.5">
              {lead.mqlStatus === 'agent_recommended' && (
                <span className="shrink-0 inline-flex items-center gap-0.5 rounded-full bg-primary/10 px-1.5 py-0.5 text-xs font-bold uppercase tracking-wide text-primary">
                  <Sparkles className="h-2.5 w-2.5" /> agent
                </span>
              )}
              {stale && (
                <span className={`shrink-0 inline-flex items-center gap-0.5 rounded-full px-1.5 py-0.5 text-xs font-bold uppercase tracking-wide ${
                  stale.escalate ? 'bg-destructive/10 text-destructive' : 'bg-warning/10 text-warning'
                }`}>
                  <AlertCircle className="h-2.5 w-2.5" /> {stale.days}d
                </span>
              )}
              {lead.value > 100000 && (
                <span className="shrink-0 inline-flex items-center gap-0.5 rounded-full bg-warning/10 px-1.5 py-0.5 text-xs font-bold uppercase tracking-wide text-warning">
                  <Flame className="h-2.5 w-2.5" /> high-val
                </span>
              )}
            </div>
          )}
          <p className="mt-1 truncate text-xs text-muted-foreground">{lead.company || '—'}</p>
        </div>
        <GripVertical className="h-3.5 w-3.5 shrink-0 text-muted-foreground opacity-0 transition-opacity group-hover:opacity-100" />
      </div>

      <div className="mt-2.5 flex items-center gap-2">
        <div className="h-1.5 flex-1 overflow-hidden rounded-full bg-secondary">
          {score !== null && (
            <div
              className="h-full rounded-full gradient-primary transition-[width] duration-500"
              style={{ width: `${Math.max(0, Math.min(100, score))}%` }}
            />
          )}
        </div>
        <span className="text-xs font-semibold text-primary tabular-nums">
          {score !== null ? `${score}` : '—'}
        </span>
      </div>

      <div className="mt-2 flex items-center justify-between gap-2 text-xs text-muted-foreground">
        <span className="inline-flex items-center gap-1 truncate">
          <User className="h-3 w-3 shrink-0" /> {lead.assignedTo || 'Unassigned'}
        </span>
        {lead.source && (
          <span className="shrink-0 rounded-full bg-muted/40 px-1.5 py-0.5 text-xs capitalize">
            {lead.source.replace(/_/g, ' ')}
          </span>
        )}
      </div>
    </motion.div>
  );
};

export default LeadKanbanCard;
