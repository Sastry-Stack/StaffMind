import { useEffect, useRef, useState } from 'react';
import { Bot, ChevronDown, ChevronUp, CornerDownLeft, Loader2, Sparkles, User, X } from 'lucide-react';

import { StaffMind, type StaffMindMessageRecord, type StaffMindConfirmResult } from '@/lib/api/endpoints';
import { formatApiError } from '@/lib/api/formatError';
import { Button } from '@/components/ui/button';
import { Markdown } from '@/lib/markdown';
import { CitationChip } from '@/components/shared/CitationChip';

export const STARTERS = [
  'What should I work on today?',
  'Which deals are at risk?',
  'Which approvals are waiting?',
];

const LONGEST_STARTER = STARTERS.reduce((a, b) => (b.length > a.length ? b : a));

const ROTATE_MS = 3200;

type Turn = { role: 'user' | 'assistant'; msg: StaffMindMessageRecord | { content: string } };

const evidenceNames = (trace: unknown): Record<string, string> => {
  if (!trace || typeof trace !== 'object') return {};
  const labels = (trace as Record<string, unknown>).evidence_labels;
  return labels && typeof labels === 'object' ? (labels as Record<string, string>) : {};
};

export function StaffMindDock({ variant = 'inline' }: { variant?: 'inline' | 'bottom' } = {}) {
  const bottom = variant === 'bottom';
  const [open, setOpen] = useState(true);
  const [collapsed, setCollapsed] = useState(bottom);
  const [rotation, setRotation] = useState(0);
  const [sessionId, setSessionId] = useState<string | null>(null);
  const [turns, setTurns] = useState<Turn[]>([]);
  const [draft, setDraft] = useState('');
  const [waiting, setWaiting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [confirming, setConfirming] = useState<string | null>(null);
  const [confirmResults, setConfirmResults] = useState<Record<string, StaffMindConfirmResult>>({});
  const scrollRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    scrollRef.current?.scrollTo?.({ top: scrollRef.current.scrollHeight });
  }, [turns.length, waiting]);

  useEffect(() => {
    if (!collapsed || turns.length > 0) return;
    if (window.matchMedia?.('(prefers-reduced-motion: reduce)')?.matches) return;
    const id = window.setInterval(
      () => setRotation((i) => (i + 1) % STARTERS.length),
      ROTATE_MS,
    );
    return () => window.clearInterval(id);
  }, [collapsed, turns.length]);

  const ask = async (text: string) => {
    const q = text.trim();
    if (!q || waiting) return;
    setDraft('');
    setError(null);
    setTurns((t) => [...t, { role: 'user', msg: { content: q } }]);
    setWaiting(true);
    try {
      let sid = sessionId;
      if (!sid) { sid = (await StaffMind.createSession()).id; setSessionId(sid); }
      const assistant = await StaffMind.send(sid, q);
      setTurns((t) => [...t, { role: 'assistant', msg: assistant }]);
    } catch (e) {
      setError(formatApiError(e, 'StaffMind could not answer — try again'));
    } finally {
      setWaiting(false);
    }
  };

  const confirm = async (messageId: string) => {
    setConfirming(messageId);
    try {
      const res = await StaffMind.confirmAction(messageId);
      setConfirmResults((r) => ({ ...r, [messageId]: res }));
    } catch (e) {
      setError(formatApiError(e, 'Action failed'));
    } finally {
      setConfirming(null);
    }
  };

  const hasThread = open && turns.length > 0;
  const panelOpen = bottom && (hasThread || !!error);

  const windowControls = (onBlue: boolean) => {
    const cls = onBlue
      ? 'rounded-md p-1 text-primary-foreground/85 transition-colors hover:bg-white/20 hover:text-primary-foreground dark:text-muted-foreground dark:hover:bg-accent dark:hover:text-foreground'
      : 'rounded-md p-1 text-muted-foreground transition-colors hover:bg-accent hover:text-foreground';
    return (
      <>
        {turns.length > 0 && (
          <button
            onClick={() => setOpen((o) => !o)}
            aria-label={open ? 'Hide conversation' : 'Show conversation'}
            className={cls}
          >
            {open ? (bottom ? <ChevronDown className="h-4 w-4" /> : <ChevronUp className="h-4 w-4" />)
                  : (bottom ? <ChevronUp className="h-4 w-4" /> : <ChevronDown className="h-4 w-4" />)}
          </button>
        )}
        <button
          onClick={() => setCollapsed(true)}
          aria-label="Close StaffMind"
          title="Close StaffMind"
          className={cls}
        >
          <X className="h-4 w-4" />
        </button>
      </>
    );
  };

  const inputRow = (
    <div className="flex items-center gap-2 px-3 py-2">
      <Sparkles className="h-4 w-4 shrink-0 text-primary" />
      <input
        value={draft}
        onChange={(e) => setDraft(e.target.value)}
        onKeyDown={(e) => { if (e.key === 'Enter') void ask(draft); }}
        placeholder="Ask StaffMind — do anything: ask, draft, or act…"
        aria-label="Ask StaffMind"
        disabled={waiting}
        className="flex-1 bg-transparent px-1 py-1 text-sm outline-none disabled:opacity-50"
      />
      <Button size="sm" onClick={() => void ask(draft)} disabled={waiting || !draft.trim()}>
        {waiting ? <Loader2 className="h-4 w-4 animate-spin" /> : <CornerDownLeft className="h-4 w-4" />}
      </Button>
      {!bottom && windowControls(false)}
    </div>
  );

  const starters = turns.length === 0 ? (
    <div className={`flex flex-wrap gap-1.5 px-3 py-2 ${bottom ? '' : 'border-t border-border'}`}>
      {STARTERS.map((s) => (
        <button
          key={s}
          onClick={() => void ask(s)}
          className={
            bottom
              ? 'rounded-full border border-primary/30 bg-primary/5 px-2.5 py-1 text-xs font-medium text-primary transition-colors hover:bg-primary/10'
              : 'rounded-full border border-border px-2.5 py-1 text-xs text-muted-foreground hover:bg-accent hover:text-foreground'
          }
        >
          {s}
        </button>
      ))}
    </div>
  ) : null;

  const errorEl = error ? (
    <p
      className={`px-3 py-2 text-xs text-destructive ${hasThread || !bottom ? 'border-t border-border' : ''}`}
      role="alert"
    >
      {error}
    </p>
  ) : null;

  const thread = hasThread ? (
    <div className={`px-4 py-3 ${bottom ? '' : 'border-t border-border'}`}>
      <div
        ref={scrollRef}
        className={`space-y-3 overflow-y-auto overscroll-contain ${bottom ? 'min-h-32 max-h-72' : 'max-h-72'}`}
      >
        {turns.map((t, i) => (
          <div key={i} className={`flex gap-2 text-sm ${t.role === 'user' ? 'justify-end' : ''}`}>
            {t.role === 'assistant' && <Bot className="mt-0.5 h-4 w-4 shrink-0 text-primary" />}
            <div className={`max-w-[85%] rounded-lg px-3 py-2 ${t.role === 'user' ? 'bg-primary/10' : 'bg-muted/40'}`}>
              {t.role === 'assistant'
                ? <Markdown text={t.msg.content} className="leading-relaxed" />
                : <p className="whitespace-pre-wrap leading-relaxed">{t.msg.content}</p>}
              {'citations' in t.msg && t.msg.citations?.length > 0 && (
                <div className="mt-1.5 flex flex-wrap gap-1">
                  {t.msg.citations.map((c) => (
                    <CitationChip
                      key={c}
                      cite={c}
                      name={evidenceNames('tool_trace' in t.msg ? t.msg.tool_trace : null)[c]}
                    />
                  ))}
                </div>
              )}
              {'proposed_action' in t.msg && t.msg.proposed_action && (
                <ProposedAction
                  message={t.msg}
                  busy={confirming === t.msg.id}
                  result={confirmResults[t.msg.id]}
                  onConfirm={() => confirm(t.msg.id)}
                />
              )}
            </div>
            {t.role === 'user' && <User className="mt-0.5 h-4 w-4 shrink-0 text-muted-foreground" />}
          </div>
        ))}
        {waiting && (
          <div className="flex items-center gap-2 text-xs text-muted-foreground">
            <Loader2 className="h-3.5 w-3.5 animate-spin" /> StaffMind is thinking…
          </div>
        )}
      </div>
    </div>
  ) : null;

  const onKeyDown = (e: React.KeyboardEvent) => {
    if (e.key !== 'Escape') return;
    e.stopPropagation();
    if (hasThread) setOpen(false);
    else setCollapsed(true);
  };

  if (collapsed) {
    return (
      <div className={bottom ? 'flex justify-end' : ''} data-tour="staffmind-dock" data-testid="staffmind-dock">
        <button
          onClick={() => setCollapsed(false)}
          aria-label="Open Ask StaffMind"
          className="surface-overlay surface-overlay-primary flex items-center gap-2 rounded-full py-1.5 pl-3 pr-3 animate-in fade-in slide-in-from-bottom-2 duration-500"
        >
          <Sparkles className="h-3.5 w-3.5 shrink-0 dark:text-primary" />
          <span className="text-xs font-semibold">Ask StaffMind</span>
          {turns.length > 0 ? (
            <span className="text-xs text-primary-foreground/95 dark:text-muted-foreground">
              {turns.length} message{turns.length === 1 ? '' : 's'}
            </span>
          ) : (
            <>
              <span
                className="relative hidden rounded-full bg-white px-2.5 py-0.5 text-xs text-slate-900 sm:inline-block"
                aria-hidden="true"
              >
                <span className="invisible whitespace-nowrap">{LONGEST_STARTER}</span>
                <span
                  key={rotation}
                  className="absolute inset-0 flex items-center justify-center whitespace-nowrap px-2.5 animate-in fade-in slide-in-from-bottom-1 duration-500"
                >
                  “{STARTERS[rotation]}”
                </span>
              </span>
            </>
          )}
        </button>
      </div>
    );
  }

  if (bottom) {
    const titleStrip = (
      <div className="flex items-center gap-2 border-b border-primary/20 bg-primary px-4 py-2 text-primary-foreground dark:bg-primary/20 dark:text-foreground">
        <Sparkles className="h-3.5 w-3.5 shrink-0 dark:text-primary" />
        <span className="text-xs font-semibold">Ask StaffMind</span>
        <span className="truncate text-xs text-primary-foreground/95 dark:text-muted-foreground">
          answers are cited; actions need your confirm
        </span>
        <div className="ml-auto flex shrink-0 items-center gap-0.5">
          {windowControls(true)}
        </div>
      </div>
    );

    return (
      <div
        className="relative animate-in fade-in slide-in-from-bottom-2 duration-500"
        data-testid="staffmind-dock"
        onKeyDown={onKeyDown}
      >
        {panelOpen && (
          <div className="surface-overlay absolute inset-x-0 bottom-full mb-2.5 overflow-hidden rounded-2xl">
            {titleStrip}
            {thread}
            {errorEl}
          </div>
        )}
        <div className="surface-overlay overflow-hidden rounded-2xl">
          {!panelOpen && titleStrip}
          {starters}
          {inputRow}
        </div>
      </div>
    );
  }

  return (
    <div className="surface-overlay rounded-2xl" data-testid="staffmind-dock" onKeyDown={onKeyDown}>
      {inputRow}{starters}{errorEl}{thread}
    </div>
  );
}

function ProposedAction({
  message, busy, result, onConfirm,
}: {
  message: StaffMindMessageRecord;
  busy: boolean;
  result?: StaffMindConfirmResult;
  onConfirm: () => void;
}) {
  const a = message.proposed_action!;
  return (
    <div className="mt-2 rounded-md border border-primary/30 bg-background p-2 text-xs">
      <div className="font-medium">Proposed: {a.action}</div>
      <div className="text-muted-foreground">{a.preview}</div>
      {result ? (
        <div className="mt-1 font-medium text-foreground">Outcome: {result.outcome}</div>
      ) : (
        <Button size="sm" className="mt-1.5" onClick={onConfirm} disabled={busy}>
          {busy ? 'Confirming…' : 'Confirm'}
        </Button>
      )}
    </div>
  );
}

export default StaffMindDock;
