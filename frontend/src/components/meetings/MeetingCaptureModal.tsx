/**
 * Manual Meeting Capture — the human door into the Scribe.
 *
 * A seller who had a Zoom / phone / in-person meeting pastes the real notes
 * here and gets the identical AI treatment as an autonomous Teams meeting:
 * summary, commitments → tasks, a follow-up draft queued for approval, and a
 * Deal Coach reassessment. Dual-path by design — manual on top of autonomy —
 * and it needs no external integration, so it works the day you deploy.
 *
 * Consent is mandatory (fail-closed on the backend too): the rep attests the
 * participants consented before the note is stored + processed.
 */
import { useEffect, useState } from 'react';
import { toast } from 'sonner';
import { Plus, Trash2, Sparkles } from 'lucide-react';
import {
  Dialog,
  DialogContent,
  DialogHeader,
  DialogTitle,
  DialogDescription,
  DialogFooter,
} from '@/components/ui/dialog';
import { Button } from '@/components/ui/button';
import { Textarea } from '@/components/ui/textarea';
import { Input } from '@/components/ui/input';
import { OpportunityPicker } from '@/components/pickers';
import { FieldError } from '@/components/shared/FieldError';
import { useFieldGuard } from '@/lib/forms/useFieldGuard';
import { cn } from '@/lib/utils';
import { Meetings } from '@/lib/api/endpoints';

type Attendee = { name: string; email: string };

const BLANK_ATTENDEE: Attendee = { name: '', email: '' };

export type MeetingCaptureModalProps = {
  open: boolean;
  onClose: () => void;
  /** Pre-select (and lock) the deal — used when opened from a deal page. */
  opportunityId?: string;
  /** Fired after a successful capture with the new transcript id. */
  onCaptured?: (transcriptId: string) => void;
};

export const MeetingCaptureModal = ({
  open,
  onClose,
  opportunityId,
  onCaptured,
}: MeetingCaptureModalProps) => {
  const [title, setTitle] = useState('');
  const [notes, setNotes] = useState('');
  const [dealId, setDealId] = useState(opportunityId ?? '');
  const [attendees, setAttendees] = useState<Attendee[]>([{ ...BLANK_ATTENDEE }]);
  const [consent, setConsent] = useState(false);
  const [submitting, setSubmitting] = useState(false);

  // Reset the form each time the modal (re)opens so a prior capture doesn't
  // linger. Respect a pre-selected deal when opened from a deal page.
  useEffect(() => {
    if (open) {
      setTitle('');
      setNotes('');
      setDealId(opportunityId ?? '');
      setAttendees([{ ...BLANK_ATTENDEE }]);
      setConsent(false);
      setSubmitting(false);
    }
  }, [open, opportunityId]);

  const guard = useFieldGuard<'notes' | 'consent'>();
  const notesReady = notes.trim().length > 0;
  const canSubmit = notesReady && consent && !submitting;

  const updateAttendee = (i: number, patch: Partial<Attendee>) =>
    setAttendees((prev) => prev.map((a, idx) => (idx === i ? { ...a, ...patch } : a)));

  const handleSubmit = async () => {
    if (!notesReady) {
      guard.block('notes', 'Paste the meeting notes first.');
      return;
    }
    if (!consent) {
      guard.block('consent', 'Please confirm participant consent to continue.');
      return;
    }
    guard.clear();
    setSubmitting(true);
    try {
      const participants = attendees
        .map((a) => ({ name: a.name.trim(), email: a.email.trim() }))
        .filter((a) => a.name || a.email);
      const res = await Meetings.capture({
        transcript_text: notes.trim(),
        title: title.trim() || undefined,
        participants: participants.length ? participants : undefined,
        opportunity_id: dealId || undefined,
        consent_attested: true,
      });
      toast.success(
        'Meeting captured — the Scribe is summarising it and drafting your follow-up.',
      );
      onCaptured?.(res.transcript_id);
      onClose();
    } catch (err) {
      const msg =
        err && typeof err === 'object' && 'message' in err
          ? String((err as { message?: string }).message ?? 'Failed to capture meeting')
          : 'Failed to capture meeting';
      toast.error(msg);
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <Dialog open={open} onOpenChange={(o) => !o && onClose()}>
      {/* Cap the height and scroll: a long transcript or several attendees used
          to push the footer (Capture & summarise) off-screen at low resolution
          with no way to reach it. */}
      <DialogContent className="max-w-xl max-h-[90vh] overflow-y-auto">
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2">
            <Sparkles className="h-4 w-4 text-primary" /> Log a meeting
          </DialogTitle>
          <DialogDescription>
            Paste notes from any call — Zoom, phone, in person. The Scribe will
            summarise it, pull out commitments, and draft your follow-up for
            approval. No Teams required.
          </DialogDescription>
        </DialogHeader>

        <div className="space-y-4">
          <div>
            <label className="mb-1 block text-xs font-medium text-muted-foreground">
              Title <span className="font-normal">(optional)</span>
            </label>
            <Input
              value={title}
              onChange={(e) => setTitle(e.target.value)}
              placeholder="e.g. Pilot kickoff call"
            />
          </div>

          <div>
            <label className="mb-1 block text-xs font-medium text-muted-foreground">
              Meeting notes / transcript <span className="text-destructive">*</span>
            </label>
            <Textarea
              value={notes}
              onChange={(e) => setNotes(e.target.value)}
              rows={8}
              placeholder="Paste the transcript or your notes here…"
              autoFocus
              {...guard.mark('notes')}
              className={cn(guard.bad('notes'))}
            />
            <FieldError guard={guard} field="notes" />
          </div>

          <div>
            <label className="mb-1 block text-xs font-medium text-muted-foreground">
              Deal to attach to <span className="font-normal">(optional)</span>
            </label>
            <OpportunityPicker
              value={dealId}
              onChange={(id) => setDealId(id)}
              disabled={Boolean(opportunityId)}
            />
            <p className="mt-1 text-[11px] text-muted-foreground">
              Leave blank and we'll try to match the deal from attendee emails.
            </p>
          </div>

          <div>
            <div className="mb-1 flex items-center justify-between">
              <label className="text-xs font-medium text-muted-foreground">
                Attendees <span className="font-normal">(optional)</span>
              </label>
              <button
                type="button"
                onClick={() => setAttendees((prev) => [...prev, { ...BLANK_ATTENDEE }])}
                className="inline-flex items-center gap-1 text-xs font-medium text-primary hover:underline"
              >
                <Plus className="h-3 w-3" /> Add attendee
              </button>
            </div>
            <div className="space-y-2">
              {attendees.map((a, i) => (
                <div key={i} className="flex items-center gap-2">
                  <Input
                    value={a.name}
                    onChange={(e) => updateAttendee(i, { name: e.target.value })}
                    placeholder="Name"
                    className="flex-1"
                  />
                  <Input
                    value={a.email}
                    onChange={(e) => updateAttendee(i, { email: e.target.value })}
                    placeholder="email@company.com"
                    className="flex-1"
                  />
                  {attendees.length > 1 && (
                    <button
                      type="button"
                      onClick={() =>
                        setAttendees((prev) => prev.filter((_, idx) => idx !== i))
                      }
                      className="rounded-md p-2 text-muted-foreground hover:bg-accent hover:text-destructive"
                      aria-label="Remove attendee"
                    >
                      <Trash2 className="h-4 w-4" />
                    </button>
                  )}
                </div>
              ))}
            </div>
          </div>

          <label className={cn('flex cursor-pointer items-start gap-2 rounded-lg border border-border bg-muted/30 p-3',
                               guard.bad('consent'))}>
            <input
              type="checkbox"
              checked={consent}
              onChange={(e) => setConsent(e.target.checked)}
              {...guard.mark('consent')}
              className="mt-0.5 h-4 w-4 rounded border-input"
            />
            <span className="text-xs text-muted-foreground">
              I confirm the meeting participants consented to this note being
              stored and processed. <span className="text-destructive">*</span>
            </span>
          </label>
          <FieldError guard={guard} field="consent" />
        </div>

        <DialogFooter>
          <Button variant="ghost" onClick={onClose} disabled={submitting}>
            Cancel
          </Button>
          <Button onClick={handleSubmit} disabled={!canSubmit}>
            {submitting ? 'Capturing…' : 'Capture & summarise'}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
};

export default MeetingCaptureModal;
