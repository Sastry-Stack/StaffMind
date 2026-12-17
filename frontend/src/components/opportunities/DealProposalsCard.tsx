import { forwardRef, useCallback, useEffect, useImperativeHandle, useState } from 'react';
import { toast } from 'sonner';
import { CheckCircle2, Eye, FileText, Pencil, Plus, Send, Sparkles, Trash2, XCircle } from 'lucide-react';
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
  status: string;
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

export type DealProposalsHandle = {
  openDraft: () => void;
  sendLatestDraft: () => void;
};

export const DealProposalsCard = forwardRef<DealProposalsHandle, {
  opportunityId: string;
  accountId: string | null;
  defaultAmount?: number | null;
  defaultCurrency?: string;
  isOpenDeal: boolean;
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

  const [draftOpen, setDraftOpen] = useState(false);
  const [editId, setEditId] = useState<string | null>(null);
  const [editVersion, setEditVersion] = useState<number | null>(null);
  const [amount, setAmount] = useState('');
  const [currency, setCurrency] = useState(defaultCurrency ?? 'USD');
  const [validity, setValidity] = useState('');
  const [narrative, setNarrative] = useState('');
  const [sections, setSections] = useState<Record<string, string>>({});
  const setSection = (key: string, value: string) =>
    setSections((prev) => ({ ...prev, [key]: value }));
  const sectionsHaveText = Object.values(sections).some((v) => v.trim());
  const [emailSubject, setEmailSubject] = useState('');
  const [emailBody, setEmailBody] = useState('');
  const [attachDocument, setAttachDocument] = useState(true);
  const [mode, setMode] = useState<'ai' | 'manual'>('ai');
  const [wantDocument, setWantDocument] = useState(true);
  const isAiMode = mode === 'ai' && !editId;
  const hasContent = Boolean(
    narrative.trim() || emailBody.trim() || emailSubject.trim()
    || Object.values(sections).some((v) => v.trim()),
  );

  const [viewFor, setViewFor] = useState<QuoteRow | null>(null);
  const [viewTab, setViewTab] = useState<'email' | 'document'>('email');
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

  const draftWithAI = async (target: 'document' | 'email' | 'both' = 'both') => {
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

  const [deleteFor, setDeleteFor] = useState<QuoteRow | null>(null);
  const [sendFor, setSendFor] = useState<QuoteRow | null>(null);
  const [sendContactId, setSendContactId] = useState('');
  const guard = useFieldGuard<'amount' | 'recipient'>();
  const draftCount = (quotes ?? []).filter((q) => q.status === 'draft').length;
  const [pickSend, setPickSend] = useState<QuoteRow[] | null>(null);
  const [sendTab, setSendTab] = useState<'email' | 'document'>('email');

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
      if (drafts.length === 0) { openDraft(); return; }
      if (drafts.length === 1) { beginSend(drafts[0]); return; }
      setPickSend(drafts);
    },
  }));
  const [showNewContact, setShowNewContact] = useState(false);
  const [sendContactReloadKey, setSendContactReloadKey] = useState(0);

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
          document_sections: sectionsHaveText ? sections : null,
          narrative: sectionsHaveText ? undefined : (narrative.trim() || ''),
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

      <Dialog open={draftOpen} onOpenChange={(o) => { if (!o && !busy) setDraftOpen(false); }}>
        <DialogContent className="sm:max-w-2xl max-h-[88vh] overflow-y-auto">
          <DialogHeader>
            <DialogTitle>{editId ? `Edit proposal v${editVersion}` : 'Draft proposal'}</DialogTitle>
          </DialogHeader>
          <div className="min-w-0 space-y-3">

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
