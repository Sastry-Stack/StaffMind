/**
 * LogActivityModal — anchor-agnostic Log Activity dialog.
 *
 * Replaces what used to be inlined into Leads.tsx so the Account side panel,
 * Opportunity side panel, and Deal Detail page can all log activities against
 * their respective anchors without re-implementing the form. Pass ONE of
 * `leadId`, `accountId`, `opportunityId`, `contactId` (or several — backend
 * accepts cross-linked activities; at least one is required).
 *
 * `onLogged` fires on successful POST so the parent can bump a `refreshKey`
 * for ActivityTimeline + refetch the parent entity if needed (e.g. a Lead
 * status bump after first activity).
 */
import { useEffect, useState } from 'react';
import { MessageSquarePlus, Loader2 } from 'lucide-react';
import { toast } from 'sonner';
import { Dialog, DialogContent, DialogHeader, DialogTitle } from '@/components/ui/dialog';
import {
  Activities as ActivitiesApi, Staffing, type DocumentEntityType, type StaffingMeetingSource,
} from '@/lib/api/endpoints';
import { formatApiError } from '@/lib/api/formatError';
import { localInputToUtc } from '@/lib/format';
import { SupportingDocuments } from '@/components/shared/SupportingDocuments';
import { FieldError } from '@/components/shared/FieldError';
import { useFieldGuard } from '@/lib/forms/useFieldGuard';
import { cn } from '@/lib/utils';
import { useDivision } from '@/lib/division';
import { useAuth } from '@/contexts/AuthContext';
import { isStaffingManager } from '@/lib/roles';
import { StaffingLeadDialog } from '@/components/staffing/StaffingForms';

const DOC_ANCHOR_LABEL: Record<DocumentEntityType, string> = {
  opportunity: 'deal', lead: 'lead', contact: 'contact', account: 'account',
};

/** Talent Solutions meetings: where the meeting came from (0113). The keys are
 *  the server's; the AE ramp scorecard counts meetings by them. */
const MEETING_SOURCES: { value: StaffingMeetingSource; label: string }[] = [
  { value: 'net_new_lead_list', label: 'Net-new lead list' },
  { value: 'msa_new_manager', label: 'Existing MSA: new manager' },
  { value: 'msa_check_in', label: 'Existing MSA: check-in' },
];

type ActivityKind = 'call' | 'email' | 'meeting' | 'note' | 'task' | 'other';
type WhenPreset = 'now' | '1h' | '4h' | 'tomorrow' | 'next_week' | 'custom';

const resolveOccurredAt = (when: WhenPreset, custom: string): string | null => {
  if (when === 'custom') {
    // The typed value is a naive wall-clock in the USER's zone — interpret it
    // there and store UTC (input-in edge). Relative presets below are instants
    // (now + Nh), which are timezone-agnostic.
    return localInputToUtc(custom);
  }
  const d = new Date();
  if (when === '1h') d.setHours(d.getHours() + 1);
  else if (when === '4h') d.setHours(d.getHours() + 4);
  else if (when === 'tomorrow') { d.setDate(d.getDate() + 1); d.setHours(9, 0, 0, 0); }
  else if (when === 'next_week') d.setDate(d.getDate() + 7);
  return d.toISOString();
};

export const LogActivityModal = ({
  open,
  onClose,
  onLogged,
  leadId,
  accountId,
  opportunityId,
  contactId,
  requirementId,
  anchorLabel,
  initialType,
}: {
  open: boolean;
  onClose: () => void;
  /** Called after the activity is successfully posted. */
  onLogged?: () => void;
  leadId?: string;
  accountId?: string;
  opportunityId?: string;
  contactId?: string;
  /** Staffing: logged from a requirement page — the activity also shows in
   *  that requirement's Activity panel. */
  requirementId?: string;
  /** Human-readable label of the anchor entity (e.g. account name) for the
   *  "Logs an activity against …" hint at the top of the modal. */
  anchorLabel?: string;
  /** Preset the activity type on open — e.g. Quick Actions' "Add Note" /
   *  "Schedule Meeting" are this SAME modal, just opened with a different
   *  starting type (rule 12: one log-activity surface, not a parallel one
   *  per shortcut). Picking a future date+time still reads "Activity
   *  scheduled" on submit, which is what makes "Schedule Meeting" real. */
  initialType?: ActivityKind;
}) => {
  const [type, setType] = useState<ActivityKind>(initialType ?? 'call');
  // Re-apply the preset every time the modal opens (a prior close already
  // reset to 'call' after its exit animation — see handleClose below).
  useEffect(() => {
    if (open) setType(initialType ?? 'call');
  }, [open, initialType]);
  const [subject, setSubject] = useState('');
  const [body, setBody] = useState('');
  const [callOutcome, setCallOutcome] = useState('');
  const [when, setWhen] = useState<WhenPreset>('now');
  const [customAt, setCustomAt] = useState('');
  const [saving, setSaving] = useState(false);
  const guard = useFieldGuard<'subject' | 'customAt'>();
  const { user } = useAuth();

  // ── Talent Solutions meeting fields ─────────────────────────────────────
  // Only a Staffing viewer logging a MEETING sees (or sends) these; Services
  // and every other type render and post exactly what they always did.
  const { division } = useDivision();
  const staffingMeeting = division === 'staffing' && type === 'meeting';
  // 2026-12-10: the meeting source is SET BY THE SERVER for every Talent
  // Solutions meeting (from the account's MSA and whether we met this person
  // before) - the form shows it, with why. Only a Head of Operations or an
  // admin may override it (an MSA signed before the account was updated);
  // their choice is the only value this form ever sends.
  const canOverride = isStaffingManager(user?.role);
  const [override, setOverride] = useState<StaffingMeetingSource | ''>('');
  const [changing, setChanging] = useState(false);
  const [suggestion, setSuggestion] = useState<{ source: StaffingMeetingSource; label: string; why: string } | null>(null);
  const [suggestFailed, setSuggestFailed] = useState(false);
  const [painPoints, setPainPoints] = useState('');
  const [upcoming, setUpcoming] = useState('');
  const [leadFromMeeting, setLeadFromMeeting] = useState(false);

  // Ask the server which source this meeting will get, once per opening -
  // the SAME rule it applies when the meeting is saved.
  useEffect(() => {
    if (!open || !staffingMeeting || suggestion) return;
    let live = true;
    Staffing.suggestMeetingSource({
      account_id: accountId, contact_id: contactId, lead_id: leadId, requirement_id: requirementId,
    }).then((sg) => {
      if (!live || !sg?.source) return;
      setSuggestion({ source: sg.source, label: sg.label, why: sg.why });
    }).catch(() => { if (live) setSuggestFailed(true); });
    return () => { live = false; };
  }, [open, staffingMeeting, suggestion, accountId, contactId, leadId, requirementId]);

  // An Activity is not a document parent — documents hang off StaffMind RECORDS.
  // So proof attaches to the most specific anchor this activity carries, which
  // is also the record whose Documents tab the user is looking at.
  const docAnchor: { type: DocumentEntityType; id: string } | null =
    opportunityId ? { type: 'opportunity', id: opportunityId }
    : leadId ? { type: 'lead', id: leadId }
    : contactId ? { type: 'contact', id: contactId }
    : accountId ? { type: 'account', id: accountId }
    : null;

  const reset = () => {
    setCallOutcome('');
    setType('call');
    setSubject('');
    setBody('');
    setWhen('now');
    setCustomAt('');
    setOverride('');
    setChanging(false);
    setSuggestion(null);
    setSuggestFailed(false);
    setPainPoints('');
    setUpcoming('');
    setLeadFromMeeting(false);
  };

  const handleClose = () => {
    if (saving) return;
    onClose();
    // Defer reset so the form doesn't visually wipe before the exit anim.
    setTimeout(reset, 200);
  };

  const handleSubmit = async () => {
    if (!subject.trim()) {
      guard.block('subject', 'Subject is required.');
      return;
    }
    if (!leadId && !accountId && !opportunityId && !contactId) {
      toast.error('Activity needs an anchor (lead / account / opportunity / contact).');
      return;
    }
    const occurredAt = resolveOccurredAt(when, customAt);
    if (!occurredAt) {
      guard.block('customAt', 'Pick a date and time for the custom schedule.');
      return;
    }
    guard.clear();
    setSaving(true);
    try {
      const payload: Record<string, unknown> = {
        activity_type: type,
        occurred_at: occurredAt,
        subject: subject.trim(),
      };
      if (body.trim()) payload.body = body.trim();
      if (callOutcome && (type === 'call' || type === 'meeting')) {
        payload.call_outcome = callOutcome;
      }
      if (leadId) payload.lead_id = leadId;
      if (accountId) payload.account_id = accountId;
      if (opportunityId) payload.opportunity_id = opportunityId;
      if (contactId) payload.contact_id = contactId;
      if (requirementId) payload.requirement_id = requirementId;
      if (staffingMeeting) {
        // Only a manager's override is sent; otherwise the server sets it.
        if (canOverride && override) payload.meeting_source = override;
        if (painPoints.trim()) payload.pain_points = painPoints.trim();
        if (upcoming.trim()) payload.upcoming_projects = upcoming.trim();
      }
      await ActivitiesApi.create(payload);
      const isFuture = new Date(occurredAt).getTime() > Date.now() + 60_000;
      toast.success(isFuture ? 'Activity scheduled' : 'Activity logged');
      onLogged?.();
      onClose();
      setTimeout(reset, 200);
    } catch (err) {
      toast.error(formatApiError(err, 'Failed to log activity'));
    } finally {
      setSaving(false);
    }
  };

  return (
    <Dialog open={open} onOpenChange={(o) => { if (!o) handleClose(); }}>
      {/* Scroll-capped: with the documents section open and a file or two
          attached, the form is taller than a laptop viewport — without this it
          spills off the top and bottom and the Log button is unreachable. */}
      <DialogContent className="sm:max-w-md max-h-[85vh] overflow-y-auto">
        <DialogHeader>
          <DialogTitle className="text-lg font-bold flex items-center gap-2">
            <MessageSquarePlus className="h-4 w-4 text-primary" /> Log Activity
          </DialogTitle>
        </DialogHeader>
        <div className="space-y-3">
              {anchorLabel && (
                <p className="text-xs text-muted-foreground">
                  Logs an activity against <span className="font-medium text-foreground">{anchorLabel}</span>.
                </p>
              )}
              <div className="grid grid-cols-2 gap-3">
                <div>
                  <label className="text-xs font-medium text-muted-foreground mb-1 block">Type *</label>
                  <select
                    value={type}
                    onChange={(e) => setType(e.target.value as ActivityKind)}
                    className="w-full rounded-lg border border-border bg-background px-3 py-2 text-sm outline-none focus:border-primary"
                  >
                    <option value="call">Call</option>
                    <option value="email">Email</option>
                    <option value="meeting">Meeting</option>
                    <option value="note">Note</option>
                    <option value="task">Task</option>
                    <option value="other">Other</option>
                  </select>
                </div>
                <div>
                  <label className="text-xs font-medium text-muted-foreground mb-1 block">When</label>
                  <select
                    value={when}
                    onChange={(e) => setWhen(e.target.value as WhenPreset)}
                    className="w-full rounded-lg border border-border bg-background px-3 py-2 text-sm outline-none focus:border-primary"
                  >
                    <option value="now">Now</option>
                    <option value="1h">In 1 hour</option>
                    <option value="4h">In 4 hours</option>
                    <option value="tomorrow">Tomorrow 9:00 AM</option>
                    <option value="next_week">Next week</option>
                    <option value="custom">Custom date / time…</option>
                  </select>
                </div>
              </div>
              {when === 'custom' && (
                <div>
                  <label className="text-xs font-medium text-muted-foreground mb-1 block">Pick date &amp; time *</label>
                  <input
                    type="datetime-local"
                    value={customAt}
                    onChange={(e) => setCustomAt(e.target.value)}
                    {...guard.mark('customAt')}
                    className={cn('w-full rounded-lg border border-border bg-background px-3 py-2 text-sm outline-none focus:border-primary',
                                  guard.bad('customAt'))}
                  />
                  <FieldError guard={guard} field="customAt" />
                </div>
              )}
              <div>
                <label className="text-xs font-medium text-muted-foreground mb-1 block">Subject *</label>
                <input
                  value={subject}
                  onChange={(e) => setSubject(e.target.value)}
                  placeholder="e.g. Discovery call with VP of Eng"
                  {...guard.mark('subject')}
                  className={cn('w-full rounded-lg border border-border bg-background px-3 py-2 text-sm outline-none focus:border-primary',
                                guard.bad('subject'))}
                />
                <FieldError guard={guard} field="subject" />
              </div>
              {(type === 'call' || type === 'meeting') && (
                <div>
                  <label className="text-xs font-medium text-muted-foreground mb-1 block">Outcome (optional)</label>
                  <select
                    value={callOutcome}
                    onChange={(e) => setCallOutcome(e.target.value)}
                    className="w-full rounded-lg border border-border bg-background px-3 py-2 text-sm outline-none focus:border-primary"
                  >
                    <option value="">—</option>
                    <option value="connected">Connected</option>
                    <option value="voicemail">Voicemail</option>
                    <option value="left_message">Left message</option>
                    <option value="no_show">No-show</option>
                  </select>
                </div>
              )}
              {staffingMeeting && (
                <>
                  <div data-testid="meeting-source">
                    <div className="mb-1 flex items-center justify-between">
                      <span id="meeting-source-label" className="text-xs font-medium text-muted-foreground">Meeting source</span>
                      {canOverride && !changing && (
                        <button type="button" onClick={() => setChanging(true)} data-testid="meeting-source-change"
                          className="text-xs font-medium text-primary hover:underline">Change</button>
                      )}
                    </div>
                    {!changing ? (
                      <div className="rounded-lg border border-border bg-muted/40 px-3 py-2" data-testid="meeting-source-auto">
                        <span className="text-sm font-medium text-foreground">
                          {suggestion?.label ?? (suggestFailed ? 'Set automatically when saved' : 'Working it out…')}
                        </span>
                        {suggestion && (
                          <p className="mt-0.5 text-xs text-muted-foreground" data-testid="meeting-source-why">
                            Automatic: {suggestion.why}
                          </p>
                        )}
                      </div>
                    ) : (
                      <>
                        <div role="radiogroup" aria-labelledby="meeting-source-label"
                          className="grid grid-cols-3 gap-1 rounded-lg border border-border p-1">
                          {MEETING_SOURCES.map((o) => {
                            const on = (override || suggestion?.source) === o.value;
                            return (
                              <button key={o.value} type="button" role="radio" aria-checked={on}
                                onClick={() => setOverride(o.value)}
                                className={cn('rounded-md px-2 py-1.5 text-xs font-medium leading-tight',
                                  on ? 'bg-primary text-primary-foreground' : 'text-muted-foreground hover:bg-accent')}>
                                {o.label}
                              </button>
                            );
                          })}
                        </div>
                        <p className="mt-1 text-xs text-muted-foreground" data-testid="meeting-source-override-note">
                          Overrides the automatic source ({suggestion?.label ?? 'set by the account'}) - recorded in the
                          audit trail. Use it when the account&rsquo;s MSA status is out of date.
                        </p>
                      </>
                    )}
                  </div>
                  <div>
                    <label htmlFor="log-pain-points" className="text-xs font-medium text-muted-foreground mb-1 block">Pain points (optional)</label>
                    <textarea
                      id="log-pain-points"
                      value={painPoints}
                      onChange={(e) => setPainPoints(e.target.value)}
                      rows={2}
                      placeholder="What is hurting them: hiring speed, skills gaps, a vendor letting them down"
                      className="w-full rounded-lg border border-border bg-background px-3 py-2 text-sm outline-none focus:border-primary resize-none"
                    />
                  </div>
                  <div>
                    <label htmlFor="log-upcoming-projects" className="text-xs font-medium text-muted-foreground mb-1 block">Upcoming projects (optional)</label>
                    <textarea
                      id="log-upcoming-projects"
                      value={upcoming}
                      onChange={(e) => setUpcoming(e.target.value)}
                      rows={2}
                      placeholder="Work they mentioned that may need people"
                      className="w-full rounded-lg border border-border bg-background px-3 py-2 text-sm outline-none focus:border-primary resize-none"
                    />
                    {/* Opens the ONE Staffing lead form (rule 12), prefilled.
                        It logs nothing itself; the activity is still this form's. */}
                    <button
                      type="button"
                      onClick={() => setLeadFromMeeting(true)}
                      className="mt-1 text-xs font-medium text-primary hover:underline"
                    >
                      + Create lead from this
                    </button>
                  </div>
                </>
              )}
              <div>
                <label className="text-xs font-medium text-muted-foreground mb-1 block">Notes (optional)</label>
                <textarea
                  value={body}
                  onChange={(e) => setBody(e.target.value)}
                  rows={3}
                  placeholder="Key outcomes, next steps, customer concerns…"
                  className="w-full rounded-lg border border-border bg-background px-3 py-2 text-sm outline-none focus:border-primary resize-none"
                />
              </div>
              {/* Optional proof for what was logged — minutes, a signed note,
                  a quote the customer sent back. Attaches to the record this
                  activity is anchored to, so it lands in that record's
                  Documents tab; logging never depends on it. */}
              {docAnchor && (
                <SupportingDocuments
                  entityType={docAnchor.type}
                  entityId={docAnchor.id}
                  hint={`Saved to this ${DOC_ANCHOR_LABEL[docAnchor.type]}'s Documents as soon as they upload.`}
                />
              )}
            </div>
            <div className="flex justify-end gap-3 mt-6">
              <button
                onClick={handleClose}
                disabled={saving}
                className="rounded-lg border border-border px-4 py-2 text-sm hover:bg-accent disabled:opacity-50"
              >
                Cancel
              </button>
              <button
                onClick={handleSubmit}
                disabled={saving || !subject.trim() || (when === 'custom' && !customAt)}
                className="rounded-lg gradient-primary px-4 py-2 text-sm font-medium text-primary-foreground shadow-glow disabled:opacity-50 disabled:cursor-not-allowed inline-flex items-center gap-1.5"
              >
                {saving
                  ? <><Loader2 className="h-3.5 w-3.5 animate-spin" /> {when === 'now' ? 'Logging…' : 'Scheduling…'}</>
                  : (when === 'now' ? 'Log Activity' : 'Schedule Activity')}
              </button>
            </div>
        {division === 'staffing' && (
          <StaffingLeadDialog
            open={leadFromMeeting}
            onClose={() => setLeadFromMeeting(false)}
            onSaved={() => setLeadFromMeeting(false)}
            defaultAccountId={accountId}
            defaultHiringManagerId={contactId}
            defaultDescription={upcoming.trim() || undefined}
          />
        )}
      </DialogContent>
    </Dialog>
  );
};
