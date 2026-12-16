/**
 * Ask StaffMind — the conversational surface (MISSION-003, 005 §8 / AI §10).
 *
 * Sessions are strictly personal (backend self-scoped, /api/v1/ask-staffmind).
 * Honesty rules rendered here:
 *   - answers arrive citation-validated from the backend; citations render
 *     as chips, the "How I got this" trace shows tools + row counts + mode
 *     + any stripped-citation count — trust through transparency;
 *   - proposed actions never auto-execute: the user confirms explicitly,
 *     and the engine outcome (executed / queued_for_approval / error) is
 *     shown verbatim on the card;
 *   - no fake AI: every byte of assistant content comes from the backend;
 *     failures render as failure states with retry, never fabrications.
 *
 * Assistant turns render through the shared `lib/markdown.tsx` renderer
 * (rule 12 — one canonical component); the user's own typed turns stay plain
 * text with whitespace-pre-wrap. Neither path uses raw HTML injection.
 */
import { useEffect, useRef, useState } from 'react';
import { useLocation } from 'react-router-dom';
import { useQueryClient } from '@tanstack/react-query';
import {
  Bot,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  Clock,
  Loader2,
  Plus,
  RefreshCcw,
  Send,
  Trash2,
  User,
  XCircle,
} from 'lucide-react';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { PageHeader } from '@/components/enterprise';
import { toast } from 'sonner';
import { useRemoteData } from '@/lib/api/useRemoteData';
import { getUserTimeZone } from '@/lib/format';
import { RemoteBoundary } from '@/lib/api/RemoteBoundary';
import { formatApiError } from '@/lib/api/formatError';
import { Markdown } from '@/lib/markdown';
import { CitationChip } from '@/components/shared/CitationChip';
import { toolLabel, evidenceCountLabel, traceModeLabel } from '@/lib/citations';
import {
  StaffMind,
  type StaffMindConfirmResult,
  type StaffMindMessageRecord,
  type StaffMindSessionRecord,
} from '@/lib/api/endpoints';

// First-run example asks (005 §8 — contract examples).
const EXAMPLE_ASKS = [
  'What changed since yesterday?',
  'What should I focus on?',
  'Recap my last meeting',
  'Draft my follow-up',
];

// Map a citation id (`<type>:<id>[:<sub>]`) to the in-app route for the record
// it cites, or null when it isn't navigable (formula:, *:leadership_only, the
// deal-coach assessment which carries no opp id, etc.). Lets a user click a
// cited source to open the underlying record.
const formatWhen = (iso: string | null): string => {
  if (!iso) return '';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return '';
  return d.toLocaleString(undefined, {
    timeZone: getUserTimeZone(),
    month: 'short',
    day: 'numeric',
    hour: 'numeric',
    minute: '2-digit',
  });
};

const summarizeResult = (r: unknown): string => {
  if (r == null) return 'Done.';
  if (typeof r === 'string') return r;
  if (typeof r === 'object' && !Array.isArray(r)) {
    const entries = Object.entries(r as Record<string, unknown>)
      .slice(0, 4)
      .map(([k, v]) => `${k}: ${typeof v === 'object' && v !== null ? JSON.stringify(v) : String(v)}`);
    return entries.length ? entries.join(' · ') : 'Done.';
  }
  return JSON.stringify(r);
};

/** The cited records' own names, carried on the turn's trace. Absent on older
 *  messages and on turns whose sources had no name, so the chip falls back. */
const evidenceNames = (trace: unknown): Record<string, string> => {
  if (!trace || typeof trace !== 'object') return {};
  const labels = (trace as Record<string, unknown>).evidence_labels;
  return labels && typeof labels === 'object' ? (labels as Record<string, string>) : {};
};

// ─── "How I got this" — collapsed honesty trace ──────────────────────────────

const ToolTraceRow = ({
  trace,
  citations,
}: {
  trace: Record<string, unknown>;
  /** The answer's sources. They live INSIDE this panel rather than under the
   *  reply: a row of pills below every answer competed with the answer itself,
   *  and sources are working-out, not content. The trigger keeps the count so
   *  the reader can still see at a glance that an answer IS sourced. */
  citations: string[];
}) => {
  const [open, setOpen] = useState(false);
  const tools =
    trace.tools && typeof trace.tools === 'object'
      ? (trace.tools as Record<string, number>)
      : {};
  const toolEntries = Object.entries(tools);
  const mode = typeof trace.mode === 'string' ? trace.mode : null;
  const strippedCount = Array.isArray(trace.stripped_citations)
    ? trace.stripped_citations.length
    : 0;
  const actionNote = typeof trace.action_note === 'string' ? trace.action_note : null;

  return (
    <div className="mt-2 border-t border-border pt-2">
      <button
        onClick={() => setOpen((v) => !v)}
        className="flex items-center gap-1 text-xs text-muted-foreground transition-colors hover:text-foreground"
      >
        {open ? <ChevronDown className="h-3.5 w-3.5" /> : <ChevronRight className="h-3.5 w-3.5" />}
        How I got this
        {citations.length > 0 && (
          <span className="text-muted-foreground">
            · {citations.length} source{citations.length === 1 ? '' : 's'}
          </span>
        )}
      </button>
      {open && (
        <div className="mt-2 space-y-1.5 rounded-lg bg-accent/40 p-2.5 text-xs text-muted-foreground">
          {citations.length > 0 && (
            <div className="space-y-1">
              <div className="font-medium text-foreground">Sources</div>
              <div className="flex flex-wrap gap-1.5">
                {citations.map((c, i) => (
                  <CitationChip key={`${c}-${i}`} cite={c} name={evidenceNames(trace)[c]} />
                ))}
              </div>
            </div>
          )}
          {mode && <div>{traceModeLabel(mode)}</div>}
          {toolEntries.length > 0 ? (
            <div className="space-y-1">
              <div className="font-medium text-foreground">Where I looked</div>
              <div className="flex flex-wrap gap-1.5">
                {toolEntries.map(([name, count]) => (
                  <span
                    key={name}
                    className="rounded-md border border-border bg-background px-1.5 py-0.5"
                    title={name}
                  >
                    {toolLabel(name)} · {evidenceCountLabel(Number(count))}
                  </span>
                ))}
              </div>
            </div>
          ) : (
            <div>I answered without looking anything up.</div>
          )}
          {strippedCount > 0 && (
            <div className="text-warning">
              {strippedCount === 1 ? '1 source was' : `${strippedCount} sources were`} removed —
              the answer referred to something the evidence did not support.
            </div>
          )}
          {actionNote && <div>{actionNote}</div>}
        </div>
      )}
    </div>
  );
};

// ─── Proposed-action card ────────────────────────────────────────────────────

type ActionCardProps = {
  msg: StaffMindMessageRecord;
  confirming: boolean;
  result: StaffMindConfirmResult | undefined;
  error: string | undefined;
  dismissed: boolean;
  onConfirm: () => void;
  onDismiss: () => void;
};

const ProposedActionCard = ({
  msg,
  confirming,
  result,
  error,
  dismissed,
  onConfirm,
  onDismiss,
}: ActionCardProps) => {
  const pa = msg.proposed_action;
  if (!pa) return null;

  if (dismissed) {
    return (
      <p className="mt-3 border-t border-border pt-2 text-xs text-muted-foreground">
        Proposed action dismissed — nothing was executed.
      </p>
    );
  }

  const queuedReason =
    result && result.outcome.startsWith('queued_for_approval')
      ? result.outcome.split(':').slice(1).join(':').trim() || 'awaiting an approver with authority'
      : null;

  return (
    <div className="mt-3 rounded-lg border border-border bg-accent/30 p-3">
      <div className="mb-1.5 flex items-center justify-between gap-2">
        <span className="text-xs font-semibold uppercase tracking-wider text-muted-foreground">
          Proposed action
        </span>
        <Badge variant="outline" className="shrink-0 text-xs">
          {pa.action}
        </Badge>
      </div>
      <p className="whitespace-pre-wrap text-sm">{pa.preview}</p>

      {/* Outcome, rendered honestly from the engine response */}
      {result && result.outcome === 'executed' && (
        <div className="mt-2 flex items-start gap-1.5 rounded-md border border-success/30 bg-success/10 p-2 text-xs text-success">
          <CheckCircle2 className="mt-0.5 h-3.5 w-3.5 shrink-0" />
          <span>Executed. {summarizeResult(result.result)}</span>
        </div>
      )}
      {queuedReason && (
        <div className="mt-2 flex items-start gap-1.5 rounded-md border border-warning/30 bg-warning/10 p-2 text-xs text-warning">
          <Clock className="mt-0.5 h-3.5 w-3.5 shrink-0" />
          <span>Queued for approval — {queuedReason}</span>
        </div>
      )}
      {result && !queuedReason && result.outcome !== 'executed' && (
        <div className="mt-2 flex items-start gap-1.5 rounded-md border border-destructive/30 bg-destructive/10 p-2 text-xs text-destructive">
          <XCircle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
          <span>{result.error || `Action ended in status "${result.status}".`}</span>
        </div>
      )}
      {error && (
        <div className="mt-2 flex items-start gap-1.5 rounded-md border border-destructive/30 bg-destructive/10 p-2 text-xs text-destructive">
          <XCircle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
          <span>{error}</span>
        </div>
      )}

      {/* Buttons vs confirmed state */}
      {result || msg.action_intent_id ? (
        !result && (
          <p className="mt-2 flex items-center gap-1.5 text-xs text-muted-foreground">
            <CheckCircle2 className="h-3.5 w-3.5 text-success" />
            Confirmed — this action was already submitted to the execution engine.
          </p>
        )
      ) : (
        <div className="mt-2.5 flex items-center gap-2">
          <Button size="sm" onClick={onConfirm} disabled={confirming}>
            {confirming ? (
              <>
                <Loader2 className="mr-1.5 h-3.5 w-3.5 animate-spin" /> Confirming…
              </>
            ) : (
              'Confirm'
            )}
          </Button>
          <Button size="sm" variant="outline" onClick={onDismiss} disabled={confirming}>
            Dismiss
          </Button>
        </div>
      )}
    </div>
  );
};

// ─── First-run / empty-thread state ──────────────────────────────────────────

const EmptyThread = ({ onPick }: { onPick: (text: string) => void }) => (
  <div className="flex h-full flex-col items-center justify-center py-10">
    <div className="mb-5 rounded-2xl bg-gradient-to-br from-primary/20 to-sky-500/20 p-5">
      <Bot className="h-10 w-10 text-primary" />
    </div>
    <h2 className="mb-2 text-lg font-bold">Ask StaffMind about your book</h2>
    <p className="mb-6 max-w-md text-center text-sm text-muted-foreground">
      Answers come from your StaffMind data with citations. Actions only run after you confirm them.
    </p>
    <div className="grid max-w-lg gap-2 sm:grid-cols-2">
      {EXAMPLE_ASKS.map((q) => (
        <button
          key={q}
          onClick={() => onPick(q)}
          className="rounded-xl border border-border bg-background p-3 text-left text-sm transition-all hover:border-primary/30 hover:bg-accent"
        >
          {q}
        </button>
      ))}
    </div>
  </div>
);

// ─── Page ────────────────────────────────────────────────────────────────────

const SESSIONS_KEY = ['staffmind', 'sessions'] as const;
const messagesKey = (sessionId: string) => ['staffmind', 'messages', sessionId] as const;

const AIAssistant = () => {
  const queryClient = useQueryClient();
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [draft, setDraft] = useState('');
  const [pendingText, setPendingText] = useState<string | null>(null);
  const [sendError, setSendError] = useState<string | null>(null);
  const [waiting, setWaiting] = useState(false);
  // Which session the in-flight / failed send belongs to — so its optimistic
  // bubble, spinner, and error never render under a DIFFERENT session the user
  // switched to mid-send.
  const [pendingSessionId, setPendingSessionId] = useState<string | null>(null);
  const [creating, setCreating] = useState(false);
  const [deletingId, setDeletingId] = useState<string | null>(null);
  const [confirmingId, setConfirmingId] = useState<string | null>(null);
  const [confirmResults, setConfirmResults] = useState<Record<string, StaffMindConfirmResult>>({});
  const [confirmErrors, setConfirmErrors] = useState<Record<string, string>>({});
  const [dismissedIds, setDismissedIds] = useState<Record<string, true>>({});
  const scrollRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLTextAreaElement>(null);

  const sessionsState = useRemoteData<StaffMindSessionRecord[]>(
    [...SESSIONS_KEY],
    StaffMind.listSessions,
    { isEmpty: () => false }, // an empty session list is a valid first-run state
  );

  const messagesState = useRemoteData<StaffMindMessageRecord[]>(
    selectedId ? [...messagesKey(selectedId)] : ['staffmind', 'messages', 'none'],
    () => StaffMind.messages(selectedId as string),
    { enabled: !!selectedId, isEmpty: () => false },
  );

  // Auto-select the most recent session once the list arrives.
  useEffect(() => {
    if (!selectedId && sessionsState.status === 'ok' && sessionsState.data.length > 0) {
      setSelectedId(sessionsState.data[0].id);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [sessionsState.status]);

  // Reset per-thread transient state on session switch.
  useEffect(() => {
    setPendingText(null);
    setSendError(null);
  }, [selectedId]);

  const threadLen = messagesState.status === 'ok' ? messagesState.data.length : 0;
  useEffect(() => {
    scrollRef.current?.scrollTo({ top: scrollRef.current.scrollHeight, behavior: 'smooth' });
  }, [threadLen, pendingText, waiting, selectedId]);

  const createSession = async (): Promise<string | null> => {
    setCreating(true);
    try {
      const s = await StaffMind.createSession();
      queryClient.setQueryData<StaffMindSessionRecord[]>([...SESSIONS_KEY], (old) => [
        s,
        ...(old ?? []),
      ]);
      setSelectedId(s.id);
      return s.id;
    } catch (err) {
      toast.error(formatApiError(err, 'Could not start a new conversation'));
      return null;
    } finally {
      setCreating(false);
    }
  };

  const deleteSession = async (id: string) => {
    setDeletingId(id);
    try {
      await StaffMind.deleteSession(id);
      queryClient.setQueryData<StaffMindSessionRecord[]>([...SESSIONS_KEY], (old) =>
        (old ?? []).filter((s) => s.id !== id),
      );
      queryClient.removeQueries({ queryKey: [...messagesKey(id)] });
      // If the open conversation was deleted, clear it — the auto-select
      // effect picks the next most-recent one (or shows the empty state).
      if (selectedId === id) setSelectedId(null);
      toast.success('Conversation deleted');
    } catch (err) {
      toast.error(formatApiError(err, 'Could not delete the conversation'));
    } finally {
      setDeletingId(null);
    }
  };

  const send = async (raw: string) => {
    const text = raw.trim();
    if (!text || waiting) return;
    let sid = selectedId;
    if (!sid) {
      sid = await createSession();
      if (!sid) return;
    }
    setDraft('');
    setPendingText(text);
    setPendingSessionId(sid);
    setSendError(null);
    setWaiting(true);
    try {
      const assistant = await StaffMind.send(sid, text);
      const userMsg: StaffMindMessageRecord = {
        id: `local-user-${Date.now()}`,
        session_id: sid,
        role: 'user',
        content: text,
        citations: [],
        tool_trace: null,
        proposed_action: null,
        action_intent_id: null,
        created_at: new Date().toISOString(),
      };
      queryClient.setQueryData<StaffMindMessageRecord[]>([...messagesKey(sid)], (old) => [
        ...(old ?? []),
        userMsg,
        assistant,
      ]);
      // Mirror the backend's title/updated_at bump in the rail.
      queryClient.setQueryData<StaffMindSessionRecord[]>([...SESSIONS_KEY], (old) =>
        (old ?? []).map((s) =>
          s.id === sid
            ? {
                ...s,
                title: s.title === 'New conversation' ? text.slice(0, 120) : s.title,
                updated_at: new Date().toISOString(),
              }
            : s,
        ),
      );
      setPendingText(null);
      setPendingSessionId(null);
    } catch (err) {
      setSendError(formatApiError(err, 'StaffMind could not answer'));
    } finally {
      setWaiting(false);
    }
  };

  const retrySend = () => {
    const t = pendingText;
    setPendingText(null);
    setPendingSessionId(null);
    setSendError(null);
    if (t) void send(t);
  };

  const editFailedSend = () => {
    if (pendingText) setDraft(pendingText);
    setPendingText(null);
    setPendingSessionId(null);
    setSendError(null);
    inputRef.current?.focus();
  };

  const confirmAction = async (msgId: string) => {
    setConfirmingId(msgId);
    setConfirmErrors((prev) => {
      const next = { ...prev };
      delete next[msgId];
      return next;
    });
    try {
      const res = await StaffMind.confirmAction(msgId);
      setConfirmResults((prev) => ({ ...prev, [msgId]: res }));
      if (selectedId) {
        queryClient.setQueryData<StaffMindMessageRecord[]>([...messagesKey(selectedId)], (old) =>
          (old ?? []).map((m) => (m.id === msgId ? { ...m, action_intent_id: res.intent_id } : m)),
        );
      }
    } catch (err) {
      setConfirmErrors((prev) => ({
        ...prev,
        [msgId]: formatApiError(err, 'Could not confirm the action'),
      }));
    } finally {
      setConfirmingId(null);
    }
  };

  const pickExample = (text: string) => {
    setDraft(text);
    inputRef.current?.focus();
  };

  // MISSION-007 — Mission Control's "Ask StaffMind" prompts arrive via router
  // state and reuse the example-ask path above: the question lands in the
  // draft with focus, and the USER sends it — nothing auto-sends. The state
  // is cleared immediately so back/refresh never re-prefills over an edit.
  const location = useLocation();
  useEffect(() => {
    const st = location.state as { staffmindPrefill?: string } | null;
    if (st?.staffmindPrefill) {
      pickExample(st.staffmindPrefill);
      window.history.replaceState({}, '');
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [location.state]);

  const onInputKeyDown = (e: React.KeyboardEvent<HTMLTextAreaElement>) => {
    // Enter or Cmd/Ctrl+Enter submits; Shift+Enter inserts a newline.
    // Ignore Enter while an IME composition is active (CJK/accent input) —
    // that Enter commits the candidate, it does not send the message.
    if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) {
      e.preventDefault();
      void send(draft);
    }
  };

  // The in-flight/failed send's transient UI belongs to ONE session — show it
  // only when that session is the one on screen (never leak it across a switch).
  const sendOwnsThisSession = pendingSessionId === selectedId;
  const pendingHere = !!pendingText && sendOwnsThisSession;
  const waitingHere = waiting && sendOwnsThisSession;

  const selectedSession =
    sessionsState.status === 'ok'
      ? sessionsState.data.find((s) => s.id === selectedId) ?? null
      : null;
  const anchorEntries = selectedSession
    ? Object.entries(selectedSession.anchors ?? {}).slice(0, 4)
    : [];

  return (
    <div className="flex h-[calc(100vh-7rem)] flex-col">
      <PageHeader
        title="Ask StaffMind"
        icon={Bot}
        className="mb-4"
        description="Ask about your pipeline, meetings, and commitments. Every claim is cited; every action waits for your confirmation."
        actions={<Badge variant="outline" className="text-xs">Self-scoped · cited answers</Badge>}
      />

      <div className="flex min-h-0 flex-1 gap-4">
        {/* Left rail — sessions */}
        <aside className="flex w-56 shrink-0 flex-col rounded-xl border border-border bg-card shadow-card sm:w-64">
          <div className="border-b border-border p-3">
            <Button
              size="sm"
              className="w-full"
              onClick={() => void createSession()}
              disabled={creating}
            >
              {creating ? (
                <Loader2 className="mr-1.5 h-4 w-4 animate-spin" />
              ) : (
                <Plus className="mr-1.5 h-4 w-4" />
              )}
              New conversation
            </Button>
          </div>
          <div className="flex-1 overflow-y-auto p-2">
            <RemoteBoundary state={sessionsState} compact loadingRows={5}>
              {(sessions) =>
                sessions.length === 0 ? (
                  <p className="p-2 text-xs text-muted-foreground">
                    No conversations yet. Start one — StaffMind answers from your own StaffMind data.
                  </p>
                ) : (
                  <div className="space-y-1">
                    {sessions.map((s) => (
                      <div
                        key={s.id}
                        className={`group relative flex items-center rounded-lg transition-colors ${
                          s.id === selectedId
                            ? 'bg-accent text-foreground'
                            : 'text-muted-foreground hover:bg-accent/50 hover:text-foreground'
                        }`}
                      >
                        <button
                          onClick={() => setSelectedId(s.id)}
                          className="min-w-0 flex-1 p-2 pr-8 text-left"
                        >
                          <span className="block truncate text-sm font-medium">{s.title}</span>
                          {s.updated_at && (
                            <span className="block text-xs text-muted-foreground">
                              {formatWhen(s.updated_at)}
                            </span>
                          )}
                        </button>
                        <button
                          type="button"
                          onClick={(e) => { e.stopPropagation(); void deleteSession(s.id); }}
                          disabled={deletingId === s.id}
                          title="Delete conversation"
                          aria-label="Delete conversation"
                          className="absolute right-1.5 rounded-md p-1 text-muted-foreground opacity-0 transition-opacity hover:bg-destructive/10 hover:text-destructive focus:opacity-100 group-hover:opacity-100 disabled:opacity-50"
                        >
                          <Trash2 className="h-3.5 w-3.5" />
                        </button>
                      </div>
                    ))}
                  </div>
                )
              }
            </RemoteBoundary>
          </div>
        </aside>

        {/* Main — thread */}
        <main className="flex min-w-0 flex-1 flex-col">
          {anchorEntries.length > 0 && (
            <div className="mb-2 flex flex-wrap items-center gap-1.5">
              <span className="text-xs text-muted-foreground">Discussing:</span>
              {anchorEntries.map(([k, v]) => (
                <Badge key={k} variant="outline" className="text-xs">
                  {k}: {typeof v === 'object' && v !== null ? JSON.stringify(v) : String(v)}
                </Badge>
              ))}
            </div>
          )}

          <div
            ref={scrollRef}
            className="flex-1 overflow-y-auto rounded-xl border border-border bg-card p-4 shadow-card"
          >
            {!selectedId ? (
              <EmptyThread onPick={pickExample} />
            ) : (
              <RemoteBoundary state={messagesState} loadingRows={4}>
                {(thread) =>
                  thread.length === 0 && !pendingHere && !waitingHere ? (
                    <EmptyThread onPick={pickExample} />
                  ) : (
                    <div className="space-y-4">
                      {thread.map((msg) => (
                        <div
                          key={msg.id}
                          className={`flex gap-3 ${msg.role === 'user' ? 'justify-end' : ''}`}
                        >
                          {msg.role === 'assistant' && (
                            <div className="flex h-8 w-8 shrink-0 items-center justify-center rounded-full gradient-primary">
                              <Bot className="h-4 w-4 text-primary-foreground" />
                            </div>
                          )}
                          <div
                            className={`max-w-[80%] rounded-xl p-4 ${
                              msg.role === 'user'
                                ? 'gradient-primary text-primary-foreground'
                                : 'border border-border bg-background'
                            }`}
                          >
                            {msg.role === 'assistant' ? (
                              // Assistant answers are markdown (headings, lists,
                              // tables, blockquotes) — render them richly.
                              <Markdown text={msg.content} className="text-sm leading-relaxed" />
                            ) : (
                              // User text is shown verbatim (never markdown-parse
                              // what the user typed).
                              <div className="text-sm leading-relaxed">
                                <Markdown text={msg.content} />
                              </div>
                            )}

                            {msg.role === 'assistant' && msg.tool_trace && (
                              <ToolTraceRow
                                trace={msg.tool_trace}
                                citations={msg.citations ?? []}
                              />
                            )}

                            {msg.role === 'assistant' && msg.proposed_action && (
                              <ProposedActionCard
                                msg={msg}
                                confirming={confirmingId === msg.id}
                                result={confirmResults[msg.id]}
                                error={confirmErrors[msg.id]}
                                dismissed={!!dismissedIds[msg.id]}
                                onConfirm={() => void confirmAction(msg.id)}
                                onDismiss={() =>
                                  setDismissedIds((prev) => ({ ...prev, [msg.id]: true }))
                                }
                              />
                            )}
                          </div>
                          {msg.role === 'user' && (
                            <div className="flex h-8 w-8 shrink-0 items-center justify-center rounded-full bg-secondary">
                              <User className="h-4 w-4 text-secondary-foreground" />
                            </div>
                          )}
                        </div>
                      ))}

                      {/* Optimistic user message (in flight or failed) */}
                      {pendingHere && (
                        <div className="flex justify-end gap-3">
                          <div className="max-w-[80%]">
                            <div className="rounded-xl gradient-primary p-4 text-primary-foreground">
                              <div className="whitespace-pre-wrap text-sm leading-relaxed">
                                {pendingText}
                              </div>
                            </div>
                            {sendError && (
                              <div className="mt-1.5 flex flex-wrap items-center justify-end gap-2 text-xs text-destructive">
                                <span>{sendError}</span>
                                <Button size="sm" variant="outline" onClick={retrySend}>
                                  <RefreshCcw className="mr-1 h-3 w-3" /> Retry
                                </Button>
                                <Button size="sm" variant="ghost" onClick={editFailedSend}>
                                  Edit
                                </Button>
                              </div>
                            )}
                          </div>
                          <div className="flex h-8 w-8 shrink-0 items-center justify-center rounded-full bg-secondary">
                            <User className="h-4 w-4 text-secondary-foreground" />
                          </div>
                        </div>
                      )}

                      {/* Honest loading state */}
                      {waitingHere && (
                        <div className="flex gap-3">
                          <div className="flex h-8 w-8 shrink-0 items-center justify-center rounded-full gradient-primary">
                            <Bot className="h-4 w-4 text-primary-foreground" />
                          </div>
                          <div className="flex items-center gap-2 rounded-xl border border-border bg-background p-4 text-sm text-muted-foreground">
                            <Loader2 className="h-4 w-4 animate-spin" />
                            StaffMind is working…
                          </div>
                        </div>
                      )}
                    </div>
                  )
                }
              </RemoteBoundary>
            )}
          </div>

          {/* Input */}
          <div className="mt-4 flex items-end gap-2">
            <textarea
              ref={inputRef}
              value={draft}
              onChange={(e) => setDraft(e.target.value)}
              onKeyDown={onInputKeyDown}
              rows={2}
              placeholder="Ask about your pipeline, meetings, or commitments… (Enter to send · Shift+Enter for a new line)"
              className="flex-1 resize-none rounded-xl border border-input bg-background px-4 py-3 text-sm outline-none focus:ring-2 focus:ring-ring"
            />
            <button
              onClick={() => void send(draft)}
              disabled={!draft.trim() || waiting}
              title="Send"
              className="rounded-xl gradient-primary px-4 py-3 text-primary-foreground transition-all hover:shadow-glow disabled:opacity-50"
            >
              <Send className="h-5 w-5" />
            </button>
          </div>
        </main>
      </div>
    </div>
  );
};

export default AIAssistant;
