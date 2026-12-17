import * as React from 'react';
import { Bot, Cpu, Database, FileText, FunctionSquare, Quote } from 'lucide-react';
import { cn } from '@/lib/utils';
import { Tone, toneClasses } from './tone';

export type EvidenceSource = 'agent' | 'field' | 'heuristic' | 'snapshot' | 'memory' | 'citation';

const META: Record<EvidenceSource, { label: string; tone: Tone; icon: React.ComponentType<{ className?: string }>; hint: string }> = {
  agent:     { label: 'agent',     tone: 'neutral', icon: Bot,            hint: 'Emitted by a real backend agent' },
  field:     { label: 'live field',tone: 'info',    icon: Database,       hint: 'A real backend field' },
  heuristic: { label: 'heuristic', tone: 'neutral', icon: FunctionSquare, hint: 'A transparent rule over real fields — not AI' },
  snapshot:  { label: 'snapshot',  tone: 'info',    icon: Cpu,            hint: 'An immutable snapshot / read-model' },
  memory:    { label: 'memory',    tone: 'primary', icon: FileText,       hint: 'Retrieved memory / RAG evidence' },
  citation:  { label: 'cited',     tone: 'success', icon: Quote,          hint: 'A specific cited record' },
};

export interface EvidencePillProps {
  source: EvidenceSource;
  cite?: string;
  label?: string;
  showIcon?: boolean;
  className?: string;
}

export const EvidencePill = ({ source, cite, label, showIcon = true, className }: EvidencePillProps) => {
  const m = META[source];
  const c = toneClasses(m.tone);
  const Icon = m.icon;
  return (
    <span
      className={cn(
        'inline-flex items-center gap-1 rounded-full px-1.5 py-0.5 text-xs font-medium uppercase tracking-wide',
        c.soft, c.text, className,
      )}
      title={cite ? `${m.hint} — ${cite}` : m.hint}
    >
      {showIcon && <Icon className="h-2.5 w-2.5" aria-hidden />}
      {label ?? m.label}
      {cite && <span className="ml-0.5 normal-case opacity-70">{cite}</span>}
    </span>
  );
};

export default EvidencePill;
