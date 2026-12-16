/**
 * DealProposalsCard — THE quote/proposal UI (capture-audit Y-C).
 *
 * The backend proposal lifecycle (RD §D, MVP-1) was complete and
 * rep-unreachable: draft (AI narrative) → send (customer-visible ⇒ L1
 * approval via the engine) → reply → accept (fires the CLM contract
 * request) / decline. This card is the one canonical surface for it —
 * mounted on the Deal Workspace next to Goals/Partners.
 *
 * Laws honored: the SEND never sends directly — it queues an engine
 * intent for the owner's approval (the card says so); Accept is the
 * human business decision that triggers the CLM request; recipient must
 * be a contact connected to the deal (server-enforced; the picker is
 * account-scoped so the happy path can't get it wrong).
 */
import { forwardRef, useCallback, useEffect, useImperativeHandle, useState } from 'react';
import { toast } from 'sonner';
import { CheckCircle2, Eye, FileText, Pencil, Plus, Send, Sparkles, Trash2, XCircle } from 'lucide-react';
// Rule 13: ONE shared confirm dialog for every destructive verb, never a
// per-card modal.
import { ConfirmActionDialog } from '@/components/shared/ConfirmActionDialog';

import {
  Dialog,
  DialogContent,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog';
import { PromptDialog } from '@/components/ui/PromptDialog';
import { ConfirmDialog } from '@/components/ui/ConfirmDialog';
import { ContactPicker } from '@/components/pickers';
import { ContactQuickCreateModal } from '@/components/shared/ContactQuickCreateModal';
import { Quotes as QuotesApi } from '@/lib/api/endpoints';
import { formatApiError } from '@/lib/api/formatError';
import { openBlobResponse, unpackBlobError } from '@/lib/api/download';
import { formatDate, formatDateTime, formatMoney } from '@/lib/format';
import { SupportingDocuments } from '@/components/shared/SupportingDocuments';
import { FieldError } from '@/components/shared/FieldError';
import { useFieldGuard } from '@/lib/forms/useFieldGuard';
import { cn } from '@/lib/utils';

type QuoteRow = {
  id: string;
  version: number;
  status: string; // draft | sent | accepted | declined | expired
  currency: string;
  amount: string;
  narrative: string | null;
  document_sections: Record<string, string> | null;
  email_subject: string | null;
  email_body: string | null;
  validity_until: string | null;
  sent_at: string | null;
  accepted_at: string | null;
};

/**
 * The proposal document's standard sections, in render order.
 *
 * Mirrors DOCUMENT_SECTIONS in src/agents/skill_proposal.py, which is what the
 * PDF renders and what the model is asked to produce. The editor works section
 * by section for a reason: it used to flatten them into one textarea, so an
 * AI-drafted document was saved back as prose and its structure was lost
 * between generating it and sending it (found 2026-08-30).
 */
const DOC_SECTIONS: ReadonlyArray<readonly [string, string]> = [
  ['executive_summary', 'Executive summary'],
  ['scope_approach', 'Scope & approach'],
  ['commercials', 'Commercials'],
  ['validity_next_steps', 'Validity & next steps'],
];

const STATUS_STYLE: Record<string, string> = {
  draft: 'bg-muted text-muted-foreground',
  sent: 'bg-info/10 text-info',
  accepted: 'bg-success/10 text-success',
  declined: 'bg-destructive/10 text-destructive',
  expired: 'bg-warning/10 text-warning',
};

/**
 * What the Deal Workspace's stage panel can ask this card to do.
 *
 * The panel's call-to-action used to only SCROLL here, which did nothing at all
 * when there were no proposals yet — the scroll target is the list, and the list
 * does not render until one exists (found 2026-08-31). Scrolling was also the
 * weaker behaviour: "Draft a proposal" should open the draft, not park the user
 * next to a button they still have to find.
 *
 * Exposed as a handle rather than lifting the dialogs into the page, so the
 * proposal flows stay owned by the one component that implements them (rule 12).
 */
export type DealProposalsHandle = {
  /** Open the draft dialog for a new proposal. */
  openDraft: () => void;
  /** Open the send dialog for the newest DRAFT, or fall back to drafting one. */
  sendLatestDraft: () => void;
};

export const DealProposalsCard = forwardRef<DealProposalsHandle, {
  opportunityId: string;
  accountId: string | null;
  /** Prefill for a new draft — the deal's TCV. */
  defaultAmount?: number | null;
  defaultCurrency?: string;
  /** Draft/send only make sense on an open deal. */
  isOpenDeal: boolean;
  /** Fired after any mutation so the host page can refetch its timeline. */
  onChanged?: () => void;
}>(({
  opportunityId,
  accountId,
  defaultAmount,
  defaultCurrency,
  isOpenDeal,
  onChanged,
}, ref) => {
  const [quotes, setQuotes] = useState<QuoteRow[] | null>(null);
  const [busy, setBusy] = useState(false);

  // Draft/Edit dialog state (one form for both — editId=null ⇒ create draft).
  const [draftOpen, setDraftOpen] = useState(false);
  const [editId, setEditId] = useState<string | null>(null);
  const [editVersion, setEditVersion] = useState<number | null>(null);
  const [amount, setAmount] = useState('');
  const [currency, setCurrency] = useState(defaultCurrency ?? 'USD');
  const [validity, setValidity] = useState('');
  const [narrative, setNarrative] = useState('');
  // The document, section by section. `narrative` is kept in step as the flat
  // form so nothing that reads it (the PDF fallback, the send fallback, a
  // legacy quote) has to know about sections.
  const [sections, setSections] = useState<Record<string, string>>({});
  const setSection = (key: string, value: string) =>
    setSections((prev) => ({ ...prev, [key]: value }));
  const sectionsHaveText = Object.values(sections).some((v) => v.trim());
  // The COVERING EMAIL — a separate artefact from the document. Until
  // 2026-08-30 the send used the document text as the email body, so there was
  // nothing here to edit and nothing to review.
  const [emailSubject, setEmailSubject] = useState('');
  const [emailBody, setEmailBody] = useState('');
  // Ticked by default: attaching the document is the norm, and the send refuses
  // outright if a render it expected to do fails.
  const [attachDocument, setAttachDocument] = useState(true);
  // HOW the proposal gets written (2026-08-30). Two exclusive modes rather than
  // one form that half-serves both: AI drafts and the rep reviews, or the rep
  // writes it. Defaults to AI because that is the faster path and the one the
  // deal context actually supports.
  const [mode, setMode] = useState<'ai' | 'manual'>('ai');
  // In AI mode, whether a document is generated at all. Unticked drafts only
  // the covering email — for a rep who attaches their own file instead.
  const [wantDocument, setWantDocument] = useState(true);
  const isAiMode = mode === 'ai' && !editId;
  // "Has the AI produced anything yet" — decides whether the review fields are
  // shown. An empty textarea beside a Generate button asks the user to do the
  // job they just delegated.
  const hasContent = Boolean(
    narrative.trim() || emailBody.trim() || emailSubject.trim()
    || Object.values(sections).some((v) => v.trim()),
  );

  // View (read-only full proposal) dialog
  const [viewFor, setViewFor] = useState<QuoteRow | null>(null);
  // Opens on the covering email: it is what the customer reads first, and it
  // was the half this dialog could not show at all.
  const [viewTab, setViewTab] = useState<'email' | 'document'>('email');
  // WHICH artefact is being drafted (or null). A boolean put both blocks into
  // a loading state when only one was working.
  const [generating, setGenerating] = useState<'document' | 'email' | 'both' | null>(null);

  const previewDocument = async (quoteId: string) => {
    try {
      const resp = await QuotesApi.document(quoteId);
      if (!openBlobResponse(resp)) {
        toast.error('Your browser blocked the preview window — allow popups for this site.');
      }
    } catch (err) {
      toast.error(formatApiError(await unpackBlobError(err), 'Could not render the preview'));
    }
  };

  /**
   * Draft with AI — either artefact, or both.
   *
   * Generation is PER ARTEFACT (2026-08-30). A rep may want the document
   * drafted while writing the covering note themselves, or the reverse; a
   * single all-or-nothing button served neither. `target` also decides what the
   * server generates, so asking for one does not bill a model call for the
   * other and then discard it.
   */
  const draftWithAI = async (target: 'document' | 'email' | 'both' = 'both') => {
    // The amount grounds every draft, so refuse here rather than produce a
    // proposal with no value in it and let the user find out afterwards.
    const n = Number(amount);
    if (!amount.trim() || !Number.isFinite(n) || n < 0) {
      guard.block('amount', 'Enter the proposal amount first — the draft is built around it.');
      return;
    }
    guard.clear();
    setGenerating(target);
    try {
      const wantDoc = target !== 'email';
      const wantMail = target !== 'document';
      const { narrative: text, document_sections, email_subject, email_body } =
        await QuotesApi.draftNarrative({
          opportunity_id: opportunityId,
          amount: amount.trim() || undefined,
          currency,
          want_document: wantDoc,
          want_email: wantMail,
        });
      if (wantDoc) {
        setNarrative(text);
        // The STRUCTURE, not just the prose. Taking only `text` here is what
        // discarded the model's sections before they could be saved.
        setSections(document_sections ?? {});
      }
      if (wantMail) {
        setEmailSubject(email_subject ?? '');
        setEmailBody(email_body ?? '');
      }
      toast.success(
        target === 'document' ? 'Document drafted — review before sending'
          : target === 'email' ? 'Covering email drafted — review before sending'
          : 'Drafted — review and edit before sending',
      );
    } catch (err) {
      toast.error(formatApiError(err, 'AI draft failed'));
    } finally {
      setGenerating(null);
    }
  };

  // Delete-draft confirmation (shared dialog)
  const [deleteFor, setDeleteFor] = useState<QuoteRow | null>(null);
  // Send dialog state
  const [sendFor, setSendFor] = useState<QuoteRow | null>(null);
  const [sendContactId, setSendContactId] = useState('');
  const guard = useFieldGuard<'amount' | 'recipient'>();
  const draftCount = (quotes ?? []).filter((q) => q.status === 'draft').length;
  // Which drafts the picker is offering (null = not picking).
  const [pickSend, setPickSend] = useState<QuoteRow[] | null>(null);
  // Which half of the proposal the send dialog is previewing.
  const [sendTab, setSendTab] = useState<'email' | 'document'>('email');

  /** Open the send dialog on ONE specific proposal. A single path in, so the
   *  picker and the card's own Send button cannot drift on what they reset. */
  const beginSend = (q: QuoteRow) => {
    setPickSend(null);
    setSendContactId('');
    setAttachDocument(true);
    setSendTab('email');
    guard.clear();
    setSendFor(q);
  };

  useImperativeHandle(ref, () => ({
    openDraft,
    sendLatestDraft: () => {
      const drafts = (quotes ?? []).filter((q) => q.status === 'draft');
      // Nothing to send yet: open the draft dialog rather than doing nothing.
      // The stage said "send the proposal" because none has been sent — if none
      // exists either, drafting one IS the next step.
      if (drafts.length === 0) { openDraft(); return; }
      // ONE draft is not a choice: go straight to the send dialog. A picker
      // holding a single row is a step for its own sake.
      if (drafts.length === 1) { beginSend(drafts[0]); return; }
      // SEVERAL: ask which. This used to take the newest silently — with three
      // versions on a deal that is a real decision, and a customer send cannot
      // be recalled once approved.
      setPickSend(drafts);
    },
  }));
  // Inline "+ New contact" for a recipient not yet in the StaffMind (rule 12).
  const [showNewContact, setShowNewContact] = useState(false);
  const [sendContactReloadKey, setSendContactReloadKey] = useState(0);

  // Reply / decline prompts + accept confirm
  const [replyFor, setReplyFor] = useState<QuoteRow | null>(null);
  const [declineFor, setDeclineFor] = useState<QuoteRow | null>(null);
  const [acceptFor, setAcceptFor] = useState<QuoteRow | null>(null);

  const load = useCallback(async () => {
    try {
      const resp = await QuotesApi.listForOpportunity(opportunityId);
      const items = (resp as { items?: QuoteRow[] }).items ?? [];
      setQuotes(items);
    } catch (err) {
      toast.error(formatApiError(err, 'Failed to load proposals'));
      setQuotes([]);
    }
  }, [opportunityId]);

  useEffect(() => { void load(); }, [load]);

  const afterMutation = async () => {
    await load();
    onChanged?.();
  };

  const openDraft = () => {
    setEditId(null);
    setEditVersion(null);
    setAmount(defaultAmount != null && defaultAmount > 0 ? String(defaultAmount) : '');
    setCurrency(defaultCurrency ?? 'USD');
    setValidity('');
    setNarrative('');
    setSections({});
    setEmailSubject('');
    setEmailBody('');
    setMode('ai');
    setWantDocument(true);
    setDraftOpen(true);
  };

  const openEdit = (q: QuoteRow) => {
    setEditId(q.id);
    setEditVersion(q.version);
    setAmount(q.amount ?? '');
    setCurrency(q.currency ?? 'USD');
    setValidity(q.validity_until ?? '');
    setNarrative(q.narrative ?? '');
    // A quote drafted before sections existed — or written by hand — has none.
    // Its text lands in the first section so it is still editable, rather than
    // disappearing behind an editor that only knows about structure.
    setSections(
      q.document_sections && Object.keys(q.document_sections).length
        ? q.document_sections
        : (q.narrative ? { executive_summary: q.narrative } : {}),
    );
    setEmailSubject(q.email_subject ?? '');
    setEmailBody(q.email_body ?? '');
    setDraftOpen(true);
  };

  const submitDraft = async () => {
    const n = Number(amount);
    if (!amount.trim() || !Number.isFinite(n) || n < 0) {
      guard.block('amount', 'Enter a valid proposal amount.');
      return;
    }
    guard.clear();
    setBusy(true);
    try {
      if (editId) {
        await QuotesApi.update(editId, {
          amount: amount.trim(),
          currency,
          validity_until: validity || null,
          // The structured document is what is saved; the server derives the
          // flat `narrative` from it so the two can never disagree.
          document_sections: sectionsHaveText ? sections : null,
          // Blank narrative ⇒ backend regenerates BOTH artefacts.
          narrative: sectionsHaveText ? undefined : (narrative.trim() || ''),
          // Sent separately so correcting the email never rewrites the
          // document, which is the entire point of them being two things.
          email_subject: emailSubject.trim() || null,
          email_body: emailBody.trim() || null,
        });
        toast.success('Proposal updated');
      } else {
        await QuotesApi.draft({
          opportunity_id: opportunityId,
          amount: amount.trim(),
          currency,
          validity_until: validity || null,
          document_sections: sectionsHaveText ? sections : null,
          // Blank narrative → the backend drafts one (real LLM, deterministic
          // fallback) and stamps an AgentDecision.
          narrative: narrative.trim() || null,
        });
        toast.success('Proposal drafted');
      }
      setDraftOpen(false);
      await afterMutation();
    } catch (err) {
      toast.error(formatApiError(err, editId ? 'Failed to update proposal' : 'Failed to draft proposal'));
    } finally {
      setBusy(false);
    }
  };

  const submitDelete = async () => {
    if (!deleteFor) return;
    // ConfirmActionDialog owns the busy state and stays open on failure, so a
    // rejected delete (e.g. a send approval is already pending on this draft)
    // surfaces the server's reason instead of closing as if it worked.
    try {
      await QuotesApi.remove(deleteFor.id);
      toast.success(`Draft v${deleteFor.version} deleted`);
      setDeleteFor(null);
      await afterMutation();
    } catch (err) {
      toast.error(formatApiError(err, 'Failed to delete the draft'));
      throw err;
    }
  };

  const submitSend = async () => {
    if (!sendFor || !sendContactId) {
      guard.block('recipient', 'Pick the recipient contact.');
      return;
    }
    guard.clear();
    setBusy(true);
    try {
      await QuotesApi.send(sendFor.id, {
        to_contact_id: sendContactId,
        attach_document: attachDocument,
      });
      toast.success(
        'Queued for approval — customer sends always need the owner’s sign-off (L1). Approve it from Approvals.',
      );
      setSendFor(null);
      setSendContactId('');
      await afterMutation();
    } catch (err) {
      toast.error(formatApiError(err, 'Failed to queue the send'));
    } finally {
      setBusy(false);
    }
  };

  const submitReply = async (note: string) => {
    if (!replyFor) return;
    setBusy(true);
    try {
      await QuotesApi.reply(replyFor.id, { note });
      toast.success('Customer reply recorded — the Deal Coach will reassess');
      setReplyFor(null);
      await afterMutation();
    } catch (err) {
      toast.error(formatApiError(err, 'Failed to record the reply'));
    } finally {
      setBusy(false);
    }
  };

  const submitAccept = async () => {
    if (!acceptFor) return;
    setBusy(true);
    try {
      await QuotesApi.accept(acceptFor.id);
      toast.success('Accepted — CLM contract request initiated');
      setAcceptFor(null);
      await afterMutation();
    } catch (err) {
      toast.error(formatApiError(err, 'Failed to accept'));
    } finally {
      setBusy(false);
    }
  };

  const submitDecline = async (note: string) => {
    if (!declineFor) return;
    setBusy(true);
    try {
      await QuotesApi.decline(declineFor.id, note || undefined);
      toast.success('Proposal declined');
      setDeclineFor(null);
      await afterMutation();
    } catch (err) {
      toast.error(formatApiError(err, 'Failed to decline'));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div id="deal-proposals" className="rounded-xl border border-border bg-card p-5 shadow-card">
      <div className="mb-3 flex items-center justify-between">
        <h3 className="flex items-center gap-1.5 text-sm font-semibold">
          <FileText className="h-3.5 w-3.5 text-primary" />
          Proposals
          {/* The count belongs in the header: the list scrolls now, so "how
              many are there" is no longer answerable by looking at it. Drafts
              are called out separately because they are the ones still
              needing a decision. */}
          {quotes !== null && quotes.length > 0 && (
            <span
              data-testid="proposal-count"
              className="rounded-full bg-muted px-1.5 py-0.5 text-xs font-medium text-muted-foreground"
            >
              {quotes.length}
              {draftCount > 0 && draftCount !== quotes.length && ` · ${draftCount} draft${draftCount === 1 ? '' : 's'}`}
            </span>
          )}
        </h3>
        {isOpenDeal && (
          <button
            onClick={openDraft}
            className="inline-flex items-center gap-1 rounded-md border border-border px-2 py-1 text-xs font-medium text-muted-foreground hover:bg-accent hover:text-foreground"
          >
            <Plus className="h-3 w-3" /> Draft proposal
          </button>
        )}
      </div>

      {quotes === null ? (
        <p className="text-xs text-muted-foreground">Loading…</p>
      ) : quotes.length === 0 ? (
        <p className="rounded-lg border border-dashed border-border p-3 text-xs text-muted-foreground">
          No proposals yet.
          {isOpenDeal && ' Draft one — the amount prefills from the deal’s TCV and the narrative can be AI-drafted.'}
        </p>
      ) : (
        /* Bounded height with its own scroll. A deal accumulates a version per
           revision, and the card grew without limit — pushing everything below
           it (Goals, Partners, the timeline) off the page. `-mr-2 pr-2` keeps
           the scrollbar off the cards themselves. */
        <div
          data-testid="proposal-list"
          className="-mr-2 max-h-[26rem] space-y-2 overflow-y-auto pr-2"
        >
          {quotes.map((q) => (
            <div key={q.id} className="rounded-lg border border-border p-3">
              <div className="flex flex-wrap items-center justify-between gap-x-2 gap-y-2">
                <div className="flex min-w-0 items-center gap-2 text-sm">
                  <span className="font-semibold">v{q.version}</span>
                  <span className="font-medium tabular-nums">
                    {formatMoney(q.amount, q.currency)}
                  </span>
                  <span
                    className={`rounded-full px-1.5 py-0.5 text-xs font-medium capitalize ${
                      STATUS_STYLE[q.status] ?? 'bg-muted text-muted-foreground'
                    }`}
                  >
                    {q.status}
                  </span>
                </div>
                <div className="flex flex-wrap items-center gap-1">
                  <button
                    onClick={() => { setViewTab('email'); setViewFor(q); }}
                    className="inline-flex shrink-0 items-center gap-1 whitespace-nowrap rounded-md border border-border px-2 py-1 text-xs text-muted-foreground hover:bg-accent hover:text-foreground"
                    title="View the full proposal"
                  >
                    <Eye className="h-3 w-3" /> View
                  </button>
                  {q.status === 'draft' && isOpenDeal && (
                    <button
                      onClick={() => openEdit(q)}
                      className="inline-flex shrink-0 items-center gap-1 whitespace-nowrap rounded-md border border-border px-2 py-1 text-xs text-muted-foreground hover:bg-accent hover:text-foreground"
                      title="Edit this draft (amount, terms, narrative)"
                    >
                      <Pencil className="h-3 w-3" /> Edit
                    </button>
                  )}
                  {q.status === 'draft' && isOpenDeal && (
                    <button
                      onClick={() => beginSend(q)}
                      className="inline-flex shrink-0 items-center gap-1 whitespace-nowrap rounded-md border border-border px-2 py-1 text-xs text-muted-foreground hover:bg-accent hover:text-foreground"
                      title="Queues the customer send for the owner's approval (L1)"
                    >
                      <Send className="h-3 w-3" /> Send
                    </button>
                  )}
                  {/* Delete a draft created by mistake. Draft-only, mirroring
                      the server rule — a sent proposal is negotiation history
                      (RD §D) and offers no Delete at all. Soft-delete, so no
                      approval step and nothing is orphaned. */}
                  {q.status === 'draft' && isOpenDeal && (
                    <button
                      onClick={() => setDeleteFor(q)}
                      className="inline-flex shrink-0 items-center gap-1 whitespace-nowrap rounded-md border border-destructive/40 px-2 py-1 text-xs text-destructive hover:bg-destructive/10"
                      title="Delete this draft — recoverable, and nothing is sent"
                    >
                      <Trash2 className="h-3 w-3" /> Delete
                    </button>
                  )}
                  {q.status === 'sent' && (
                    <>
                      <button
                        onClick={() => setReplyFor(q)}
                        className="shrink-0 whitespace-nowrap rounded-md border border-border px-2 py-1 text-xs text-muted-foreground hover:bg-accent hover:text-foreground"
                      >
                        Record reply
                      </button>
                      <button
                        onClick={() => setAcceptFor(q)}
                        className="inline-flex shrink-0 items-center gap-1 whitespace-nowrap rounded-md border border-primary/40 px-2 py-1 text-xs text-primary hover:bg-primary/10"
                      >
                        <CheckCircle2 className="h-3 w-3" /> Accepted
                      </button>
                      <button
                        onClick={() => setDeclineFor(q)}
                        className="inline-flex shrink-0 items-center gap-1 whitespace-nowrap rounded-md border border-destructive/40 px-2 py-1 text-xs text-destructive hover:bg-destructive/10"
                      >
                        <XCircle className="h-3 w-3" /> Declined
                      </button>
                    </>
                  )}
                </div>
              </div>
              <div className="mt-1 flex flex-wrap gap-x-3 text-xs text-muted-foreground">
                {q.sent_at && <span>Sent {formatDateTime(q.sent_at)}</span>}
                {q.accepted_at && <span>Accepted {formatDateTime(q.accepted_at)}</span>}
                {q.validity_until && <span>Valid until {formatDate(q.validity_until)}</span>}
              </div>
              {q.narrative && (
                <button
                  onClick={() => { setViewTab('email'); setViewFor(q); }}
                  className="mt-1.5 block w-full text-left"
                  title="View the full proposal"
                >
                  <span className="line-clamp-2 text-xs text-muted-foreground/90">{q.narrative}</span>
                  <span className="text-xs font-medium text-primary hover:underline">Read more</span>
                </button>
              )}
            </div>
          ))}
        </div>
      )}

      {/* ── Draft / Edit dialog ────────────────────────────────────────────
          TWO EXPLICIT MODES (2026-08-30, at the org's request). A proposal is
          either WRITTEN by the rep or DRAFTED by the AI and then reviewed —
          those need different fields, and a single form that half-served both
          is the shape rule 11 exists to prevent. The mode is a deliberate
          choice, and a field that only makes sense in one branch does not
          render in the other. */}
      <Dialog open={draftOpen} onOpenChange={(o) => { if (!o && !busy) setDraftOpen(false); }}>
        <DialogContent className="sm:max-w-2xl max-h-[88vh] overflow-y-auto">
          <DialogHeader>
            <DialogTitle>{editId ? `Edit proposal v${editVersion}` : 'Draft proposal'}</DialogTitle>
          </DialogHeader>
          {/* min-w-0: DialogContent is a grid, whose items will not shrink
              below their content — a document row would overflow without it. */}
          <div className="min-w-0 space-y-3">

            {/* Mode toggle — only on CREATE. Editing an existing proposal is
                always manual: the text already exists and the choice being
                offered would be "replace what you wrote", which is what the
                Redraft button inside the document block already does. */}
            {!editId && (
              <div className="flex gap-2 rounded-lg border border-border bg-muted/30 p-1" role="tablist">
                {([
                  ['ai', 'Draft with AI', 'Generate from this deal, then review'],
                  ['manual', 'Write it myself', 'Start blank — you can still draft either part'],
                ] as const).map(([m, label, hint]) => (
                  <button
                    key={m}
                    type="button"
                    role="tab"
                    aria-selected={mode === m}
                    data-testid={`proposal-mode-${m}`}
                    onClick={() => setMode(m)}
                    className={cn(
                      'flex-1 rounded-md px-3 py-2 text-left transition-colors',
                      mode === m
                        ? 'bg-background shadow-sm ring-1 ring-primary/40'
                        : 'hover:bg-background/60',
                    )}
                  >
                    <span className={cn('block text-sm font-medium',
                                        mode === m ? 'text-primary' : 'text-foreground')}>
                      {label}
                    </span>
                    <span className="block text-xs text-muted-foreground">{hint}</span>
                  </button>
                ))}
              </div>
            )}

            {/* ── COMMERCIALS — both modes need these ─────────────────────── */}
            <div className="grid grid-cols-2 gap-3">
              <div>
                <label className="mb-1 block text-xs font-medium text-muted-foreground">Amount *</label>
                <input
                  type="number"
                  min="0"
                  value={amount}
                  onChange={(e) => setAmount(e.target.value)}
                  {...guard.mark('amount')}
                  className={cn('w-full rounded-md border border-input bg-background px-3 py-2 text-sm outline-none focus:ring-2 focus:ring-ring',
                                guard.bad('amount'))}
                />
                <FieldError guard={guard} field="amount" />
              </div>
              <div>
                <label className="mb-1 block text-xs font-medium text-muted-foreground">Currency</label>
                <select
                  value={currency}
                  onChange={(e) => setCurrency(e.target.value)}
                  className="w-full rounded-md border border-input bg-background px-3 py-2 text-sm outline-none focus:ring-2 focus:ring-ring"
                >
                  {['USD', 'EUR', 'GBP', 'JPY', 'AUD', 'CAD', 'CHF', 'INR'].map((ccy) => (
                    <option key={ccy} value={ccy}>{ccy}</option>
                  ))}
                </select>
              </div>
            </div>
            <div>
              <label className="mb-1 block text-xs font-medium text-muted-foreground">Valid until (optional)</label>
              <input
                type="date"
                value={validity}
                onChange={(e) => setValidity(e.target.value)}
                className="w-full rounded-md border border-input bg-background px-3 py-2 text-sm outline-none focus:ring-2 focus:ring-ring"
              />
              <p className="mt-1 text-xs text-muted-foreground">
                Printed on the document and mentioned in the covering email.
              </p>
            </div>

            {/* ── AI MODE, before generating ──────────────────────────────── */}
            {isAiMode && !hasContent && (
              <div className="rounded-lg border border-primary/30 bg-primary/5 p-3">
                <p className="text-sm font-medium">Generate the proposal</p>
                <p className="mt-0.5 text-xs text-muted-foreground">
                  Grounded in this deal — the account, contact, service offering,
                  engagement type, value and dates. Nothing is invented; a fact the
                  record does not hold is left out.
                </p>
                <label className="mt-3 flex cursor-pointer items-start gap-2 text-sm">
                  <input
                    type="checkbox"
                    checked={wantDocument}
                    onChange={(e) => setWantDocument(e.target.checked)}
                    data-testid="want-document"
                    className="mt-0.5 h-4 w-4 shrink-0 cursor-pointer"
                  />
                  <span className="min-w-0">
                    Generate the proposal document
                    <span className="block text-xs text-muted-foreground">
                      {wantDocument
                        ? 'A document is drafted and becomes the attached PDF.'
                        : 'Only the covering email is drafted — attach your own file below, or send the note alone.'}
                    </span>
                  </span>
                </label>
                <button
                  type="button"
                  onClick={() => void draftWithAI(wantDocument ? 'both' : 'email')}
                  disabled={!!generating || busy}
                  data-testid="generate-proposal"
                  className="mt-3 inline-flex items-center gap-1.5 rounded-lg gradient-primary px-3 py-2 text-sm font-medium text-primary-foreground disabled:opacity-50"
                >
                  <Sparkles className="h-3.5 w-3.5" />
                  {generating ? 'Generating…' : 'Generate'}
                </button>
              </div>
            )}

            {/* ── THE DOCUMENT ────────────────────────────────────────────────
                Hidden in AI mode until something has been generated: an empty
                box beside a Generate button asks the user to do the job they
                just delegated. In manual mode it is the point of the form. */}
            {(!isAiMode || hasContent) && (
              <div className="rounded-lg border border-border p-3">
                <div className="mb-1 flex items-center justify-between gap-2">
                  <label className="block text-sm font-semibold">Proposal document</label>
                  <div className="flex items-center gap-1">
                    {editId && (
                      <button
                        type="button"
                        onClick={() => void previewDocument(editId)}
                        className="inline-flex items-center gap-1 rounded-md border border-border px-2 py-1 text-xs font-medium hover:bg-accent"
                        title="Open the rendered PDF exactly as the customer receives it"
                        data-testid="proposal-preview"
                      >
                        <Eye className="h-3 w-3" /> Preview PDF
                      </button>
                    )}
                    {/* Available in BOTH modes: writing the covering email
                        yourself and having the document drafted is a normal
                        way to work, and the mode tabs only choose a starting
                        point. */}
                    <button
                      type="button"
                      onClick={() => void draftWithAI('document')}
                      disabled={!!generating || busy}
                      data-testid="draft-document-ai"
                      className="inline-flex items-center gap-1 rounded-md border border-primary/40 px-2 py-1 text-xs font-medium text-primary hover:bg-primary/10 disabled:opacity-50"
                      title="Draft only this document with AI, grounded in the deal"
                    >
                      <Sparkles className="h-3 w-3" />
                      {generating === 'document' ? 'Drafting…'
                        : sectionsHaveText ? 'Redraft' : 'Draft with AI'}
                    </button>
                  </div>
                </div>
                <p className="mb-2 text-xs text-muted-foreground">
                  Becomes the attached PDF. Sections left empty are omitted from
                  the document rather than printed as empty headings.
                </p>
                {/* One box PER SECTION. The document has a standard shape,
                    and editing it as a single blob is what lost that shape
                    between generating and saving. A section left empty is
                    omitted from the PDF rather than printed as a bare
                    heading. */}
                <div className="space-y-2" data-testid="proposal-document-body">
                  {DOC_SECTIONS.map(([key, label]) => (
                    <div key={key}>
                      <label className="mb-0.5 block text-xs font-medium text-muted-foreground">
                        {label}
                        <span className="ml-1 font-normal opacity-70">(optional)</span>
                      </label>
                      <textarea
                        rows={4}
                        value={sections[key] ?? ''}
                        onChange={(e) => setSection(key, e.target.value)}
                        data-testid={`doc-section-${key}`}
                        placeholder={isAiMode
                          ? 'Generated text appears here — review before sending…'
                          : `Write the ${label.toLowerCase()}…`}
                        className="min-h-[72px] w-full resize-y rounded-md border border-input bg-background px-3 py-2 text-sm leading-relaxed outline-none focus:ring-2 focus:ring-ring"
                      />
                    </div>
                  ))}
                </div>
              </div>
            )}

            {/* ── THE COVERING EMAIL ──────────────────────────────────────── */}
            {(!isAiMode || hasContent) && (
              <div className="rounded-lg border border-border p-3">
                <div className="mb-1 flex items-center justify-between gap-2">
                  <label className="block text-sm font-semibold">Covering email</label>
                  <button
                    type="button"
                    onClick={() => void draftWithAI('email')}
                    disabled={!!generating || busy}
                    data-testid="draft-email-ai"
                    className="inline-flex items-center gap-1 rounded-md border border-primary/40 px-2 py-1 text-xs font-medium text-primary hover:bg-primary/10 disabled:opacity-50"
                    title="Draft only the covering email with AI"
                  >
                    <Sparkles className="h-3 w-3" />
                    {generating === 'email' ? 'Drafting…'
                      : emailBody.trim() ? 'Redraft' : 'Draft with AI'}
                  </button>
                </div>
                <p className="mb-2 text-xs text-muted-foreground">
                  The message that carries the proposal — not the proposal itself.
                </p>
                <input
                  value={emailSubject}
                  onChange={(e) => setEmailSubject(e.target.value)}
                  placeholder="Subject — names the customer and the engagement"
                  data-testid="proposal-email-subject"
                  className="mb-2 w-full rounded-md border border-input bg-background px-3 py-2 text-sm outline-none focus:ring-2 focus:ring-ring"
                />
                <textarea
                  rows={6}
                  value={emailBody}
                  onChange={(e) => setEmailBody(e.target.value)}
                  placeholder="A short covering note…"
                  data-testid="proposal-email-body"
                  className="min-h-[120px] w-full resize-y rounded-md border border-input bg-background px-3 py-2 text-sm leading-relaxed outline-none focus:ring-2 focus:ring-ring"
                />
              </div>
            )}

            {/* Your own file, as an alternative or an addition to the generated
                document. Attaches to the deal, so it reaches its Documents tab. */}
            <SupportingDocuments
              entityType="opportunity"
              entityId={opportunityId}
              label={wantDocument ? 'Attach a further document' : 'Attach the proposal document'}
              hint="Saved to this deal's Documents — a file you send alongside the proposal."
            />

            <div className="flex justify-end gap-2">
              <button
                onClick={() => setDraftOpen(false)}
                disabled={busy}
                className="rounded-lg border border-border px-4 py-2 text-sm hover:bg-accent disabled:opacity-50"
              >
                Cancel
              </button>
              <button
                onClick={() => void submitDraft()}
                disabled={busy}
                className="rounded-lg gradient-primary px-4 py-2 text-sm font-medium text-primary-foreground disabled:opacity-50"
              >
                {busy ? 'Saving…' : editId ? 'Save changes' : 'Draft proposal'}
              </button>
            </div>
          </div>
        </DialogContent>
      </Dialog>
      {/* View dialog — the full proposal (read-only) */}
      <Dialog open={!!viewFor} onOpenChange={(o) => { if (!o) setViewFor(null); }}>
        <DialogContent className="sm:max-w-2xl max-h-[88vh] overflow-y-auto">
          <DialogHeader>
            <DialogTitle>
              Proposal {viewFor ? `v${viewFor.version}` : ''}
              {viewFor && (
                <span className={`ml-2 rounded-full px-1.5 py-0.5 align-middle text-xs font-medium capitalize ${STATUS_STYLE[viewFor.status] ?? 'bg-muted text-muted-foreground'}`}>
                  {viewFor.status}
                </span>
              )}
            </DialogTitle>
          </DialogHeader>
          {viewFor && (
            <div className="space-y-3">
              <div className="flex flex-wrap gap-x-6 gap-y-1 text-sm">
                <div><span className="text-muted-foreground">Amount </span><span className="font-semibold tabular-nums">{formatMoney(viewFor.amount, viewFor.currency)}</span></div>
                {viewFor.validity_until && <div><span className="text-muted-foreground">Valid until </span>{formatDate(viewFor.validity_until)}</div>}
                {viewFor.sent_at && <div><span className="text-muted-foreground">Sent </span>{formatDateTime(viewFor.sent_at)}</div>}
                {viewFor.accepted_at && <div><span className="text-muted-foreground">Accepted </span>{formatDateTime(viewFor.accepted_at)}</div>}
              </div>
              {/* TWO TABS, because a proposal is two artefacts (2026-08-30).
                  This dialog showed the document alone, so the covering email —
                  the thing the customer actually opens first — could not be
                  reviewed from the surface built for reviewing proposals. */}
              <div className="flex gap-1 rounded-lg border border-border bg-muted/30 p-1">
                {([
                  ['email', 'Covering email'],
                  ['document', 'Document'],
                ] as const).map(([t, label]) => (
                  <button
                    key={t}
                    type="button"
                    role="tab"
                    aria-selected={viewTab === t}
                    data-testid={`view-tab-${t}`}
                    onClick={() => setViewTab(t)}
                    className={cn(
                      'flex-1 rounded-md px-3 py-1.5 text-sm font-medium transition-colors',
                      viewTab === t
                        ? 'bg-background text-primary shadow-sm ring-1 ring-primary/40'
                        : 'text-muted-foreground hover:bg-background/60',
                    )}
                  >
                    {label}
                  </button>
                ))}
              </div>

              {viewTab === 'email' ? (
                <div
                  data-testid="view-email"
                  className="max-h-[60vh] min-h-[240px] overflow-auto rounded-md border border-border bg-muted/20 p-4"
                >
                  {viewFor.email_subject || viewFor.email_body ? (
                    <>
                      <p className="text-xs text-muted-foreground">Subject</p>
                      <p className="mb-3 text-sm font-semibold break-words">
                        {viewFor.email_subject || <span className="font-normal text-muted-foreground">(none)</span>}
                      </p>
                      <p className="text-xs text-muted-foreground">Message</p>
                      <div className="whitespace-pre-wrap text-sm leading-relaxed">
                        {viewFor.email_body}
                      </div>
                    </>
                  ) : (
                    // Honest absence, not a blank box: proposals drafted before
                    // the covering email existed genuinely have none, and the
                    // send falls back to the document text for those.
                    <p className="text-sm text-muted-foreground">
                      No covering email was drafted for this proposal. Sending it
                      will use the document text as the message, as it did before
                      the two were separated.
                    </p>
                  )}
                </div>
              ) : (
                <div
                  data-testid="view-document"
                  className="max-h-[60vh] min-h-[240px] overflow-auto whitespace-pre-wrap rounded-md border border-border bg-muted/20 p-4 text-sm leading-relaxed"
                >
                  {viewFor.narrative || <span className="text-muted-foreground">No document.</span>}
                </div>
              )}

              <div className="flex justify-end gap-2">
                <button
                  onClick={() => void previewDocument(viewFor.id)}
                  data-testid="view-preview-pdf"
                  className="inline-flex items-center gap-1 rounded-lg border border-border px-3 py-1.5 text-sm hover:bg-accent"
                  title="Open the rendered PDF exactly as the customer receives it"
                >
                  <Eye className="h-3.5 w-3.5" /> Preview PDF
                </button>
                {viewFor.status === 'draft' && isOpenDeal && (
                  <button
                    onClick={() => { const q = viewFor; setViewFor(null); openEdit(q); }}
                    className="inline-flex items-center gap-1 rounded-lg border border-border px-3 py-1.5 text-sm hover:bg-accent"
                  >
                    <Pencil className="h-3.5 w-3.5" /> Edit this draft
                  </button>
                )}
              </div>
            </div>
          )}
        </DialogContent>
      </Dialog>

      {/* Which proposal to send.
          Only when there is genuinely a choice: with one draft the send dialog
          opens directly, because a picker holding a single row is a step for
          its own sake. With several, the previous behaviour silently sent the
          NEWEST — and a customer send cannot be recalled, so quietly choosing
          for the rep was the wrong default (2026-08-31). */}
      <Dialog open={!!pickSend} onOpenChange={(o) => { if (!o) setPickSend(null); }}>
        <DialogContent className="sm:max-w-lg">
          <DialogHeader>
            <DialogTitle>Which proposal do you want to send?</DialogTitle>
          </DialogHeader>
          <p className="text-xs text-muted-foreground">
            This deal has {pickSend?.length ?? 0} drafts. Pick the one to put in
            front of the customer — you can review it before it is queued.
          </p>
          <div className="max-h-[40vh] space-y-2 overflow-y-auto" data-testid="send-picker">
            {(pickSend ?? []).map((q) => (
              <button
                key={q.id}
                type="button"
                onClick={() => beginSend(q)}
                data-testid={`send-pick-v${q.version}`}
                className="flex w-full items-start gap-3 rounded-lg border border-border p-3 text-left transition-colors hover:border-primary/40 hover:bg-accent"
              >
                <span className="shrink-0 text-sm font-semibold">v{q.version}</span>
                <span className="min-w-0 flex-1">
                  <span className="block text-sm font-medium tabular-nums">
                    {formatMoney(q.amount, q.currency)}
                    {q.validity_until && (
                      <span className="ml-2 text-xs font-normal text-muted-foreground">
                        valid until {formatDate(q.validity_until)}
                      </span>
                    )}
                  </span>
                  {/* ONE line, and only as a tiebreaker.
                      This showed the whole document: with two versions of the
                      same proposal that is several identical paragraphs each,
                      which buries the facts that actually differ (found
                      2026-08-31). Version, value and validity distinguish two
                      drafts; the prose almost never does.

                      `truncate`, not `line-clamp-2`: both `block` and
                      `line-clamp-*` set `display`, so the clamp silently lost
                      and nothing was cut at all. */}
                  <span className="mt-0.5 block truncate text-xs text-muted-foreground">
                    {q.narrative?.trim().split('\n')[0] || 'No document on this proposal.'}
                  </span>
                </span>
                <Send className="mt-0.5 h-3.5 w-3.5 shrink-0 text-muted-foreground" />
              </button>
            ))}
          </div>
          <div className="flex justify-end">
            <button
              onClick={() => setPickSend(null)}
              className="rounded-lg border border-border px-4 py-2 text-sm hover:bg-accent"
            >
              Cancel
            </button>
          </div>
        </DialogContent>
      </Dialog>

      {/* Send dialog — recipient must be a contact on the deal's account */}
      <Dialog open={!!sendFor} onOpenChange={(o) => { if (!o && !busy) setSendFor(null); }}>
        <DialogContent className="sm:max-w-md">
          <DialogHeader>
            <DialogTitle>Send proposal {sendFor ? `v${sendFor.version}` : ''}</DialogTitle>
          </DialogHeader>
          <div className="space-y-3">
            <p className="text-xs text-muted-foreground">
              Customer-visible sends always require the owner&apos;s approval
              (L1). This queues the send — approve it from Approvals.
            </p>
            <div>
              <label className="mb-1 block text-xs font-medium text-muted-foreground">Recipient *</label>
              <div {...guard.markGroup('recipient')} className={cn(guard.badGroup('recipient'))}>
                <ContactPicker
                  accountId={accountId}
                  value={sendContactId}
                  reloadKey={sendContactReloadKey}
                  onChange={(id) => setSendContactId(id)}
                  onAddNew={accountId ? () => setShowNewContact(true) : undefined}
                />
              </div>
              <FieldError guard={guard} field="recipient" />
            </div>
            <ContactQuickCreateModal
              open={showNewContact}
              accountId={accountId ?? ''}
              onClose={() => setShowNewContact(false)}
              onCreated={(c) => { setSendContactReloadKey((k) => k + 1); setSendContactId(c.id); }}
            />

            {/* What the customer will actually read. Shown here because the rep
                is about to queue it and, before this, never saw it — the email
                body was the document text and nobody had reviewed it AS an
                email. */}
            {/* BOTH artefacts, on the same tabs the View dialog and the
                approval card use. The email was previewed here and the document
                was not — so a rep could queue a customer send having never seen
                the attachment they were about to send (2026-08-31). */}
            {sendFor && (sendFor.email_subject || sendFor.narrative) && (
              <div className="rounded-md border border-border">
                <div className="flex gap-1 border-b border-border bg-muted/30 p-1">
                  {([['email', 'Covering email'], ['document', 'Document']] as const).map(([t, label]) => (
                    <button
                      key={t}
                      type="button"
                      role="tab"
                      aria-selected={sendTab === t}
                      data-testid={`send-tab-${t}`}
                      onClick={() => setSendTab(t)}
                      className={cn(
                        'flex-1 rounded px-2 py-1 text-xs font-medium transition-colors',
                        sendTab === t
                          ? 'bg-background text-primary shadow-sm ring-1 ring-primary/40'
                          : 'text-muted-foreground hover:bg-background/60',
                      )}
                    >
                      {label}
                    </button>
                  ))}
                </div>
                {sendTab === 'email' ? (
                  <div className="p-3" data-testid="send-preview-email">
                    <div className="mb-1 text-sm font-medium" data-testid="send-preview-subject">
                      {sendFor.email_subject || <span className="text-muted-foreground">(no subject)</span>}
                    </div>
                    <div className="max-h-32 overflow-auto whitespace-pre-wrap text-xs leading-relaxed text-muted-foreground">
                      {sendFor.email_body}
                    </div>
                  </div>
                ) : (
                  <div className="p-3" data-testid="send-preview-document">
                    <div className="max-h-32 overflow-auto whitespace-pre-wrap text-xs leading-relaxed text-muted-foreground">
                      {sendFor.narrative || 'No document on this proposal.'}
                    </div>
                    <button
                      type="button"
                      onClick={() => void previewDocument(sendFor.id)}
                      data-testid="send-preview-pdf"
                      className="mt-2 inline-flex items-center gap-1 rounded-md border border-border px-2 py-1 text-xs font-medium hover:bg-accent"
                    >
                      <Eye className="h-3 w-3" /> Preview the PDF
                    </button>
                  </div>
                )}
              </div>
            )}

            {/* The attachment is a CHOICE (2026-08-30). Ticked by default,
                because attaching the document is the norm. Unticked sends the
                covering note alone — a deliberate decision, which is why the
                engine skips the render rather than failing it. */}
            <label className="flex cursor-pointer items-start gap-2 text-sm">
              <input
                type="checkbox"
                checked={attachDocument}
                onChange={(e) => setAttachDocument(e.target.checked)}
                data-testid="attach-document"
                className="mt-0.5 h-4 w-4 shrink-0 cursor-pointer"
              />
              <span className="min-w-0">
                Attach the proposal document (PDF)
                <span className="block text-xs text-muted-foreground">
                  {attachDocument
                    ? 'The rendered proposal is attached to the email.'
                    : 'The covering email is sent on its own, with no attachment.'}
                </span>
              </span>
            </label>

            <div className="flex justify-end gap-2">
              <button
                onClick={() => setSendFor(null)}
                disabled={busy}
                className="rounded-lg border border-border px-4 py-2 text-sm hover:bg-accent disabled:opacity-50"
              >
                Cancel
              </button>
              <button
                onClick={() => void submitSend()}
                disabled={busy || !sendContactId}
                className="rounded-lg gradient-primary px-4 py-2 text-sm font-medium text-primary-foreground disabled:opacity-50"
              >
                {busy ? 'Queueing…' : 'Queue for approval'}
              </button>
            </div>
          </div>
        </DialogContent>
      </Dialog>

      <PromptDialog
        open={!!replyFor}
        title="Record customer reply"
        message="Logged as an Activity on the deal (negotiation history); the Deal Coach reassesses."
        label="What did the customer say?"
        required
        confirmLabel="Record"
        busy={busy}
        onConfirm={(note) => void submitReply(note)}
        onClose={() => setReplyFor(null)}
      />
      <PromptDialog
        open={!!declineFor}
        title="Proposal declined"
        message="Optionally note why — it lands in the audit trail."
        label="Reason (optional)"
        confirmLabel="Mark declined"
        destructive
        busy={busy}
        onConfirm={(note) => void submitDecline(note)}
        onClose={() => setDeclineFor(null)}
      />
      <ConfirmDialog
        open={!!acceptFor}
        title="Customer accepted?"
        message={
          <p>
            Marks the proposal <strong>accepted</strong> and initiates the
            CLM contract request — the executed contract will drive the
            Won close.
          </p>
        }
        confirmLabel="Accept & request contract"
        busy={busy}
        onConfirm={() => void submitAccept()}
        onClose={() => setAcceptFor(null)}
      />
      {/* Delete a mistaken draft. Says plainly that it is recoverable and that
          nothing reaches the customer — the two things a reviewer needs to know
          before pressing a red button. */}
      <ConfirmActionDialog
        open={!!deleteFor}
        title={`Delete draft v${deleteFor?.version ?? ''}?`}
        message={
          <p>
            This proposal has never been sent, so nothing reaches the customer.
            It is removed from the deal but kept recoverable, and the other
            versions are untouched.
          </p>
        }
        confirmLabel="Delete draft"
        tone="danger"
        onConfirm={submitDelete}
        onClose={() => setDeleteFor(null)}
      />
    </div>
  );
});

DealProposalsCard.displayName = 'DealProposalsCard';

export default DealProposalsCard;
