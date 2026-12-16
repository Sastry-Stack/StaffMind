/**
 * CopyableId — the ONE chip for showing a human-readable short id (OPP-6F08B9,
 * …) that the user can copy (CLAUDE.md rule 12). Click to copy; a brief check
 * confirms. Monospace so ids stay legible. Used on listing rows and record
 * headers alike.
 */
import { useState } from 'react';
import { Copy, Check } from 'lucide-react';

export const CopyableId = ({ value, className = '' }: { value: string; className?: string }) => {
  const [copied, setCopied] = useState(false);
  if (!value) return null;

  const copy = async (e: React.MouseEvent) => {
    e.stopPropagation(); // never trigger the row's onRowClick
    try {
      await navigator.clipboard.writeText(value);
      setCopied(true);
      setTimeout(() => setCopied(false), 1200);
    } catch {
      /* clipboard blocked (insecure context) — no-op, id stays visible */
    }
  };

  return (
    <button
      type="button"
      onClick={copy}
      title={copied ? 'Copied' : `Copy ${value}`}
      className={`group inline-flex items-center gap-1 rounded-md border border-border bg-card px-1.5 py-0.5 font-mono text-[11px] font-medium text-foreground/80 hover:bg-accent hover:text-foreground ${className}`}
    >
      {value}
      {copied
        ? <Check className="h-3 w-3 text-success" />
        : <Copy className="h-3 w-3 opacity-0 transition-opacity group-hover:opacity-70" />}
    </button>
  );
};

export default CopyableId;
