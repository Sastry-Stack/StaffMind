/**
 * FR-R-17 — Scheduled email digest preferences.
 *
 * Per-user toggle for the weekly sales-leader digest. Captures day-of-week
 * + local hour + IANA timezone; the backend beat task fires at the right
 * time in the user's local clock.
 */

import { useEffect, useMemo, useState } from 'react';
import { motion } from 'framer-motion';
import { toast } from 'sonner';
import { FieldError } from '@/components/shared/FieldError';
import { useFieldGuard } from '@/lib/forms/useFieldGuard';
import { cn } from '@/lib/utils';
import { formatApiError } from '@/lib/api/formatError';
import { formatDateTime } from '@/lib/format';
import { Mail, Send, Clock, Calendar, AlertTriangle, BellOff, Users as UsersIcon, Search } from 'lucide-react';
import {
  Digests as DigestsApi,
  Users as UsersApi,
  type DigestSubscription,
  type UserDirectoryItem,
} from '@/lib/api/endpoints';
import { ConfirmDialog } from '@/components/ui/ConfirmDialog';
import { useAuth } from '@/contexts/AuthContext';

const DAYS = ['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday'];

// Curated short list — the backend accepts any IANA TZ; this is just the
// pick-list. Users in other zones can be added later.
const TZ_OPTIONS = [
  'UTC',
  'America/New_York',
  'America/Los_Angeles',
  'America/Chicago',
  'Europe/London',
  'Europe/Berlin',
  'Asia/Kolkata',
  'Asia/Dubai',
  'Asia/Singapore',
  'Australia/Sydney',
];

// Renders inside the Settings → Email Digests tab (System Settings owns the
// page-level header; this is the panel content only — no title of its own).
export const EmailDigestsPanel = () => {
  const { user } = useAuth();
  const isAdmin = !!user && [
    'sales_manager', 'exec', 'org_admin', 'super_admin',
  ].includes(user.role);

  const [subs, setSubs] = useState<DigestSubscription[]>([]);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [sending, setSending] = useState(false);
  const [lastPreview, setLastPreview] = useState<{ subject: string; smtp_status: string; to: string } | null>(null);

  // Working copy for the sales_leader_weekly subscription.
  const [enabled, setEnabled] = useState(true);
  const [dayOfWeek, setDayOfWeek] = useState(0);  // Monday
  const [localHour, setLocalHour] = useState(8);
  const [tz, setTz] = useState(
    Intl.DateTimeFormat().resolvedOptions().timeZone || 'UTC',
  );

  const reload = async () => {
    setLoading(true);
    try {
      const list = await DigestsApi.listMine();
      setSubs(list);
      // Pre-fill from existing subscription if any.
      const existing = list.find((s) => s.digest_type === 'sales_leader_weekly');
      if (existing) {
        setEnabled(existing.is_active);
        setDayOfWeek(existing.day_of_week ?? 0);
        setLocalHour(existing.local_hour);
        setTz(existing.user_timezone || 'UTC');
      }
    } catch (err) {
      const msg = err && typeof err === 'object' && 'message' in err
        ? String((err as { message?: string }).message ?? 'Failed to load')
        : 'Failed to load';
      toast.error(msg);
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => { void reload(); }, []);

  const handleSave = async () => {
    setSaving(true);
    try {
      await DigestsApi.upsert({
        digest_type: 'sales_leader_weekly',
        day_of_week: dayOfWeek,
        local_hour: localHour,
        user_timezone: tz,
        is_active: enabled,
      });
      toast.success(enabled ? 'Subscription saved' : 'Subscription paused');
      await reload();
    } catch (err) {
      const msg = err && typeof err === 'object' && 'message' in err
        ? String((err as { message?: string }).message ?? 'Save failed')
        : 'Save failed';
      toast.error(msg);
    } finally {
      setSaving(false);
    }
  };

  const handleSendNow = async () => {
    setSending(true);
    try {
      const result = await DigestsApi.sendNow('sales_leader_weekly');
      setLastPreview({
        subject: result.subject,
        smtp_status: result.smtp_status,
        to: result.to,
      });
      toast.success(`Digest dispatched → ${result.smtp_status}`);
    } catch (err) {
      const msg = err && typeof err === 'object' && 'message' in err
        ? String((err as { message?: string }).message ?? 'Send failed')
        : 'Send failed';
      toast.error(msg);
    } finally {
      setSending(false);
    }
  };

  // Unsubscribe confirmation — in-app ConfirmDialog (no native browser chrome).
  const [showUnsubscribeConfirm, setShowUnsubscribeConfirm] = useState(false);
  const [unsubscribing, setUnsubscribing] = useState(false);
  const doUnsubscribe = async () => {
    const existing = subs.find((s) => s.digest_type === 'sales_leader_weekly');
    if (!existing) return;
    setUnsubscribing(true);
    try {
      await DigestsApi.unsubscribe(existing.id);
      toast.success('Unsubscribed');
      await reload();
      setShowUnsubscribeConfirm(false);
    } catch (err) {
      const msg = err && typeof err === 'object' && 'message' in err
        ? String((err as { message?: string }).message ?? 'Unsubscribe failed')
        : 'Unsubscribe failed';
      toast.error(msg);
    } finally {
      setUnsubscribing(false);
    }
  };

  const formatHour = (h: number) => {
    const ampm = h < 12 ? 'AM' : 'PM';
    const display = h === 0 ? 12 : h > 12 ? h - 12 : h;
    return `${display}:00 ${ampm}`;
  };

  const existing = subs.find((s) => s.digest_type === 'sales_leader_weekly');

  return (
    <div className="space-y-6">
      {loading ? (
        <p className="text-sm text-muted-foreground">Loading…</p>
      ) : (
        <motion.div
          initial={{ opacity: 0, y: 10 }}
          animate={{ opacity: 1, y: 0 }}
          className="rounded-xl border border-border bg-card p-5 shadow-card"
        >
          <div className="flex items-center justify-between">
            <div className="flex items-center gap-3">
              <span className="flex h-10 w-10 items-center justify-center rounded-lg bg-primary/10 text-primary">
                <Mail className="h-5 w-5" />
              </span>
              <div>
                <h2 className="text-base font-semibold">Weekly pipeline digest</h2>
                <p className="text-xs text-muted-foreground">
                  Target, won-to-date, pipeline coverage. Sent {DAYS[dayOfWeek]}s at {formatHour(localHour)} ({tz}).
                </p>
              </div>
            </div>
            <label className="inline-flex cursor-pointer items-center gap-2">
              <span className="text-xs text-muted-foreground">
                {enabled ? 'Active' : 'Paused'}
              </span>
              <input
                type="checkbox"
                checked={enabled}
                onChange={(e) => setEnabled(e.target.checked)}
                className="h-4 w-4 accent-primary"
              />
            </label>
          </div>

          <div className="mt-5 grid grid-cols-1 gap-3 sm:grid-cols-3">
            <div>
              <label className="mb-1 block text-xs font-medium text-muted-foreground">
                <Calendar className="mr-1 inline h-3 w-3" /> Day of week
              </label>
              <select
                value={dayOfWeek}
                onChange={(e) => setDayOfWeek(Number(e.target.value))}
                disabled={!enabled}
                className="h-9 w-full rounded-md border border-input bg-background px-3 text-sm outline-none focus:ring-2 focus:ring-ring disabled:opacity-50"
              >
                {DAYS.map((d, i) => (
                  <option key={i} value={i}>{d}</option>
                ))}
              </select>
            </div>
            <div>
              <label className="mb-1 block text-xs font-medium text-muted-foreground">
                <Clock className="mr-1 inline h-3 w-3" /> Local hour
              </label>
              <select
                value={localHour}
                onChange={(e) => setLocalHour(Number(e.target.value))}
                disabled={!enabled}
                className="h-9 w-full rounded-md border border-input bg-background px-3 text-sm outline-none focus:ring-2 focus:ring-ring disabled:opacity-50"
              >
                {Array.from({ length: 24 }).map((_, h) => (
                  <option key={h} value={h}>{formatHour(h)}</option>
                ))}
              </select>
            </div>
            <div>
              <label className="mb-1 block text-xs font-medium text-muted-foreground">Timezone</label>
              <select
                value={tz}
                onChange={(e) => setTz(e.target.value)}
                disabled={!enabled}
                className="h-9 w-full rounded-md border border-input bg-background px-3 text-sm outline-none focus:ring-2 focus:ring-ring disabled:opacity-50"
              >
                {[...new Set([tz, ...TZ_OPTIONS])].map((z) => (
                  <option key={z} value={z}>{z}</option>
                ))}
              </select>
            </div>
          </div>

          {existing?.last_sent_at && (
            <p className="mt-3 text-xs text-muted-foreground">
              Last sent: {formatDateTime(existing.last_sent_at)}
            </p>
          )}

          <div className="mt-5 flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-2">
              <button
                onClick={handleSave}
                disabled={saving}
                className="rounded-md bg-primary px-4 py-2 text-sm font-semibold text-primary-foreground hover:bg-primary/90 disabled:opacity-40"
              >
                {saving ? 'Saving…' : 'Save preferences'}
              </button>
              <button
                onClick={handleSendNow}
                disabled={sending}
                className="inline-flex items-center gap-1.5 rounded-md border border-input bg-background px-3 py-2 text-sm hover:bg-accent disabled:opacity-40"
              >
                <Send className="h-3.5 w-3.5" />
                {sending ? 'Sending…' : 'Send test now'}
              </button>
            </div>
            {existing && (
              <button
                onClick={() => setShowUnsubscribeConfirm(true)}
                className="text-xs text-muted-foreground hover:text-destructive"
              >
                Unsubscribe entirely
              </button>
            )}
          </div>
        </motion.div>
      )}

      {/* Last preview / status */}
      {lastPreview && (
        <div className="rounded-md border border-border bg-card p-4 text-xs">
          <p className="font-medium">{lastPreview.subject}</p>
          <p className="mt-1 text-muted-foreground">
            To: <span className="font-mono">{lastPreview.to}</span>
          </p>
          <p className="mt-1">
            SMTP status: <span className="font-mono">{lastPreview.smtp_status}</span>
            {lastPreview.smtp_status === 'skipped_no_config' && (
              <span className="ml-2 inline-flex items-center gap-1 text-warning">
                <AlertTriangle className="h-3 w-3" /> Configure org email integration to enable real sends.
              </span>
            )}
            {lastPreview.smtp_status === 'logged_dev' && (
              <span className="ml-2 text-muted-foreground">(rendered + logged; production wires SMTP)</span>
            )}
          </p>
        </div>
      )}

      {/* Admin-only: bulk subscribe / org overview. Hidden for sales_rep,
          pre_sales, etc. The backend enforces the same role gate. */}
      {isAdmin && <AdminSubscribePanel />}

      <ConfirmDialog
        open={showUnsubscribeConfirm}
        title="Unsubscribe entirely"
        message="Remove the weekly digest subscription? You can re-subscribe later from this page."
        confirmLabel="Unsubscribe"
        destructive
        busy={unsubscribing}
        onConfirm={doUnsubscribe}
        onClose={() => { if (!unsubscribing) setShowUnsubscribeConfirm(false); }}
      />
    </div>
  );
};

// ─── Admin subscribe panel ──────────────────────────────────────────────
//
// Sales_manager+ can subscribe many users at once (e.g., the whole team to
// the Monday digest). Each selected user receives the digest at the same
// time + timezone — for per-user schedules they'd self-serve via this page.
// Existing subscriptions are surfaced so admins know who's already opted-in.

const ADMIN_DAYS = ['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday'];
const ADMIN_TZ_OPTIONS = [
  'UTC', 'America/New_York', 'America/Los_Angeles', 'Europe/London',
  'Europe/Berlin', 'Asia/Kolkata', 'Asia/Dubai', 'Asia/Singapore', 'Australia/Sydney',
];

const AdminSubscribePanel = () => {
  const [users, setUsers] = useState<UserDirectoryItem[]>([]);
  const [orgSubs, setOrgSubs] = useState<DigestSubscription[]>([]);
  const [selectedIds, setSelectedIds] = useState<Set<string>>(new Set());
  const [query, setQuery] = useState('');
  const [day, setDay] = useState(0);
  const [hour, setHour] = useState(8);
  const [tz, setTz] = useState(
    Intl.DateTimeFormat().resolvedOptions().timeZone || 'UTC',
  );
  const [submitting, setSubmitting] = useState(false);
  const [loading, setLoading] = useState(true);

  const reload = async () => {
    setLoading(true);
    try {
      const [u, s] = await Promise.all([
        UsersApi.directory(),
        DigestsApi.listOrg('sales_leader_weekly'),
      ]);
      setUsers(u ?? []);
      setOrgSubs(s ?? []);
    } catch (err) {
      const msg = err && typeof err === 'object' && 'message' in err
        ? String((err as { message?: string }).message ?? 'Load failed')
        : 'Load failed';
      toast.error(msg);
    } finally {
      setLoading(false);
    }
  };
  useEffect(() => { void reload(); }, []);

  const subbedUserIds = useMemo(
    () => new Set(orgSubs.map((s) => s.user_id)),
    [orgSubs],
  );

  const filteredUsers = useMemo(() => {
    const q = query.trim().toLowerCase();
    return [...users]
      .filter((u) => u.is_active)
      .filter((u) => !q || `${u.full_name} ${u.email} ${u.role}`.toLowerCase().includes(q))
      .sort((a, b) => a.full_name.localeCompare(b.full_name));
  }, [users, query]);

  const toggleUser = (id: string) => {
    setSelectedIds((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id); else next.add(id);
      return next;
    });
  };
  const toggleAllFiltered = () => {
    const ids = filteredUsers.map((u) => u.id);
    const allSelected = ids.every((id) => selectedIds.has(id));
    setSelectedIds((prev) => {
      const next = new Set(prev);
      ids.forEach((id) => { if (allSelected) next.delete(id); else next.add(id); });
      return next;
    });
  };

  /** Subscriptions of the currently-selected users, so the card can undo what
   *  it just did. Subscribing a team without being able to unsubscribe them is
   *  a one-way door: the only escape was each user removing their own, and a
   *  digest nobody can stop is what teaches people to filter the sender. */
  const selectedSubs = useMemo(
    () => orgSubs.filter((sub) => selectedIds.has(sub.user_id)),
    [orgSubs, selectedIds],
  );

  const handleUnsubscribe = async () => {
    if (selectedSubs.length === 0) return;
    setSubmitting(true);
    try {
      // No bulk endpoint: DELETE per subscription, and a failure part-way
      // through must not be reported as a clean sweep.
      const results = await Promise.allSettled(
        selectedSubs.map((sub) => DigestsApi.unsubscribe(sub.id)),
      );
      const removed = results.filter((r) => r.status === 'fulfilled').length;
      const failed = results.length - removed;
      if (failed) {
        toast.error(`Unsubscribed ${removed}, ${failed} failed — try again.`);
      } else {
        toast.success(`Unsubscribed ${removed} user${removed === 1 ? '' : 's'}`);
      }
      setSelectedIds(new Set());
      await reload();
    } catch (err) {
      toast.error(formatApiError(err, 'Unsubscribe failed'));
    } finally {
      setSubmitting(false);
    }
  };

  const handleSubmit = async () => {
    if (selectedIds.size === 0) {
      toast.error('Pick at least one user.');
      return;
    }
    setSubmitting(true);
    try {
      const result = await DigestsApi.bulkSubscribe({
        target_user_ids: Array.from(selectedIds),
        digest_type: 'sales_leader_weekly',
        day_of_week: day,
        local_hour: hour,
        user_timezone: tz,
      });
      const parts: string[] = [];
      if (result.created) parts.push(`${result.created} created`);
      if (result.updated) parts.push(`${result.updated} updated`);
      if (result.skipped) parts.push(`${result.skipped} skipped`);
      toast.success(`Subscribed: ${parts.join(' · ') || 'no changes'}`);
      setSelectedIds(new Set());
      await reload();
    } catch (err) {
      const msg = err && typeof err === 'object' && 'message' in err
        ? String((err as { message?: string }).message ?? 'Bulk subscribe failed')
        : 'Bulk subscribe failed';
      toast.error(msg);
    } finally {
      setSubmitting(false);
    }
  };

  const allFilteredSelected = filteredUsers.length > 0
    && filteredUsers.every((u) => selectedIds.has(u.id));

  const formatHour = (h: number) => {
    const ampm = h < 12 ? 'AM' : 'PM';
    const display = h === 0 ? 12 : h > 12 ? h - 12 : h;
    return `${display}:00 ${ampm}`;
  };

  return (
    <motion.div
      initial={{ opacity: 0, y: 10 }}
      animate={{ opacity: 1, y: 0 }}
      className="rounded-xl border border-border bg-card p-5 shadow-card"
    >
      <div className="flex items-center gap-3">
        <span className="flex h-10 w-10 items-center justify-center rounded-lg bg-primary/10 text-primary">
          <UsersIcon className="h-5 w-5" />
        </span>
        <div>
          <h2 className="text-base font-semibold">Subscribe team to digest</h2>
          <p className="text-xs text-muted-foreground">
            Sales manager+ only. Pick users, choose schedule, save. Existing subscriptions are flagged.
          </p>
        </div>
      </div>

      {/* Schedule controls — applied to every selected user */}
      <div className="mt-4 grid grid-cols-1 gap-3 sm:grid-cols-3">
        <div>
          <label className="mb-1 block text-xs font-medium text-muted-foreground">
            <Calendar className="mr-1 inline h-3 w-3" /> Day
          </label>
          <select
            value={day}
            onChange={(e) => setDay(Number(e.target.value))}
            className="h-9 w-full rounded-md border border-input bg-background px-3 text-sm outline-none focus:ring-2 focus:ring-ring"
          >
            {ADMIN_DAYS.map((d, i) => <option key={i} value={i}>{d}</option>)}
          </select>
        </div>
        <div>
          <label className="mb-1 block text-xs font-medium text-muted-foreground">
            <Clock className="mr-1 inline h-3 w-3" /> Hour (local)
          </label>
          <select
            value={hour}
            onChange={(e) => setHour(Number(e.target.value))}
            className="h-9 w-full rounded-md border border-input bg-background px-3 text-sm outline-none focus:ring-2 focus:ring-ring"
          >
            {Array.from({ length: 24 }).map((_, h) => (
              <option key={h} value={h}>{formatHour(h)}</option>
            ))}
          </select>
        </div>
        <div>
          <label className="mb-1 block text-xs font-medium text-muted-foreground">Timezone</label>
          <select
            value={tz}
            onChange={(e) => setTz(e.target.value)}
            className="h-9 w-full rounded-md border border-input bg-background px-3 text-sm outline-none focus:ring-2 focus:ring-ring"
          >
            {[...new Set([tz, ...ADMIN_TZ_OPTIONS])].map((z) => <option key={z} value={z}>{z}</option>)}
          </select>
        </div>
      </div>

      {/* User picker */}
      <div className="mt-4">
        <div className="mb-2 flex items-center gap-2">
          <div className="relative flex-1">
            <Search className="absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-muted-foreground" />
            <input
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder="Search by name, email, role…"
              className="h-9 w-full rounded-md border border-input bg-background pl-8 pr-2 text-sm outline-none focus:ring-2 focus:ring-ring"
            />
          </div>
          <button
            onClick={toggleAllFiltered}
            className="rounded-md border border-input bg-background px-3 py-1.5 text-xs hover:bg-accent"
            disabled={filteredUsers.length === 0}
          >
            {allFilteredSelected ? 'Deselect all' : 'Select all'}
          </button>
        </div>

        <div className="max-h-72 overflow-y-auto rounded-md border border-border">
          {loading ? (
            <p className="px-3 py-4 text-xs text-muted-foreground">Loading users…</p>
          ) : filteredUsers.length === 0 ? (
            <p className="px-3 py-4 text-xs text-muted-foreground">No users match.</p>
          ) : (
            <ul className="divide-y divide-border">
              {filteredUsers.map((u) => {
                const checked = selectedIds.has(u.id);
                const alreadySubbed = subbedUserIds.has(u.id);
                return (
                  <li key={u.id}>
                    <label className="flex cursor-pointer items-center gap-3 px-3 py-2 hover:bg-accent/30">
                      <input
                        type="checkbox"
                        checked={checked}
                        onChange={() => toggleUser(u.id)}
                        className="h-4 w-4 accent-primary"
                      />
                      <div className="flex-1 min-w-0">
                        <p className="truncate text-sm font-medium">{u.full_name}</p>
                        <p className="truncate text-xs text-muted-foreground">
                          {u.role} · {u.email}
                        </p>
                      </div>
                      {alreadySubbed && (
                        <span className="rounded-full bg-success/10 px-2 py-0.5 text-xs font-medium text-success">
                          Subscribed
                        </span>
                      )}
                    </label>
                  </li>
                );
              })}
            </ul>
          )}
        </div>

        <div className="mt-3 flex items-center justify-between">
          <p className="text-xs text-muted-foreground">
            {selectedIds.size} selected · {subbedUserIds.size} currently subscribed in org
          </p>
          <div className="flex items-center gap-2">
            {/* Only offered when the selection actually contains someone to
                remove — a disabled button that is always there reads as
                broken. */}
            {selectedSubs.length > 0 && (
              <button
                onClick={handleUnsubscribe}
                disabled={submitting}
                className="inline-flex items-center gap-1.5 rounded-md border border-destructive/40 px-4 py-2 text-sm font-semibold text-destructive hover:bg-destructive/10 disabled:opacity-40"
              >
                <BellOff className="h-4 w-4" />
                {submitting
                  ? 'Saving…'
                  : `Unsubscribe ${selectedSubs.length}`}
              </button>
            )}
            <button
              onClick={handleSubmit}
              disabled={submitting || selectedIds.size === 0}
              className="inline-flex items-center gap-1.5 rounded-md bg-primary px-4 py-2 text-sm font-semibold text-primary-foreground hover:bg-primary/90 disabled:opacity-40"
            >
              <Send className="h-4 w-4" />
              {submitting ? 'Saving…' : `Subscribe ${selectedIds.size} user${selectedIds.size === 1 ? '' : 's'}`}
            </button>
          </div>
        </div>
      </div>

      {/* Admin verify controls — separate from the bulk-subscribe form so
          admins can prove "did this user actually receive the digest?"
          without logging in as them, and "will the scheduler dispatch
          tonight?" without waiting for the next beat tick. */}
      <AdminVerifyControls users={users} subscriptions={orgSubs} />
    </motion.div>
  );
};

// ─── Admin verify controls (Send-to-user + Dispatch-all-due-now) ────────

const AdminVerifyControls = ({
  users,
  subscriptions,
}: {
  users: UserDirectoryItem[];
  subscriptions: DigestSubscription[];
}) => {
  // "Send digest to user" — admin-only test send to any user in the org.
  const subscribedIds = useMemo(
    () => new Set(subscriptions.map((s) => s.user_id)),
    [subscriptions],
  );
  const sortedUsers = useMemo(
    () => [...users].filter((u) => u.is_active).sort((a, b) => a.full_name.localeCompare(b.full_name)),
    [users],
  );

  const [targetUserId, setTargetUserId] = useState<string>('');
  const sendGuard = useFieldGuard<'user'>();
  const [sending, setSending] = useState(false);
  const [lastSendResult, setLastSendResult] = useState<{
    to: string; smtp_status: string; subject: string;
  } | null>(null);

  const handleSendToUser = async () => {
    if (!targetUserId) {
      sendGuard.block('user', 'Pick a user first.');
      return;
    }
    sendGuard.clear();
    const target = users.find((u) => u.id === targetUserId);
    if (!target) return;
    setSending(true);
    try {
      const result = await DigestsApi.sendNow('sales_leader_weekly', target.email);
      setLastSendResult({
        to: result.to,
        smtp_status: result.smtp_status,
        subject: result.subject,
      });
      toast.success(`Sent to ${target.email} (${result.smtp_status})`);
    } catch (err) {
      const msg = err && typeof err === 'object' && 'message' in err
        ? String((err as { message?: string }).message ?? 'Send failed')
        : 'Send failed';
      toast.error(msg);
    } finally {
      setSending(false);
    }
  };

  // "Dispatch all due now" — runs the same logic the beat task does.
  const [dispatching, setDispatching] = useState(false);
  const [lastDispatch, setLastDispatch] = useState<{
    considered: number; sent: number; skipped: number; errors: number;
  } | null>(null);

  const handleDispatchAll = async () => {
    setDispatching(true);
    try {
      const counts = await DigestsApi.dispatchNow();
      setLastDispatch(counts);
      if (counts.sent > 0) {
        toast.success(`Dispatched ${counts.sent} digest${counts.sent === 1 ? '' : 's'}`);
      } else {
        toast.info(`No digests due — ${counts.considered} subscriber${counts.considered === 1 ? '' : 's'} considered, ${counts.skipped} outside their schedule window.`);
      }
    } catch (err) {
      const msg = err && typeof err === 'object' && 'message' in err
        ? String((err as { message?: string }).message ?? 'Dispatch failed')
        : 'Dispatch failed';
      toast.error(msg);
    } finally {
      setDispatching(false);
    }
  };

  return (
    <div className="mt-6 grid grid-cols-1 gap-3 sm:grid-cols-2">
      {/* Card A — Send to specific user */}
      <div className="rounded-md border border-border bg-muted/20 p-4">
        <h3 className="text-sm font-semibold">Send digest to user</h3>
        <p className="mt-1 text-xs text-muted-foreground">
          One-off verification send. Uses the same renderer + SMTP path as the scheduler.
        </p>
        <div className="mt-3 flex flex-wrap items-end gap-2">
          <div className="flex-1 min-w-[200px]">
            <label className="mb-1 block text-xs font-medium text-muted-foreground">User</label>
            <select
              value={targetUserId}
              onChange={(e) => setTargetUserId(e.target.value)}
              {...sendGuard.mark('user')}
              className={cn('h-9 w-full rounded-md border border-input bg-background px-3 text-sm outline-none focus:ring-2 focus:ring-ring',
                            sendGuard.bad('user'))}
            >
              <option value="">— pick a user —</option>
              {sortedUsers.map((u) => (
                <option key={u.id} value={u.id}>
                  {u.full_name} ({u.email}){subscribedIds.has(u.id) ? ' · subscribed' : ''}
                </option>
              ))}
            </select>
          </div>
          <button
            onClick={handleSendToUser}
            disabled={sending || !targetUserId}
            className="inline-flex items-center gap-1.5 rounded-md border border-input bg-background px-3 py-2 text-sm hover:bg-accent disabled:opacity-40"
          >
            <Send className="h-3.5 w-3.5" />
            {sending ? 'Sending…' : 'Send'}
          </button>
        </div>
        {lastSendResult && (
          <p className="mt-2 text-xs text-muted-foreground">
            Last: <span className="font-mono">{lastSendResult.to}</span> · status:{' '}
            <span className="font-mono">{lastSendResult.smtp_status}</span>
          </p>
        )}
      </div>

      {/* Card B — Dispatch all due now */}
      <div className="rounded-md border border-border bg-muted/20 p-4">
        <h3 className="text-sm font-semibold">Dispatch all due now</h3>
        <p className="mt-1 text-xs text-muted-foreground">
          Forces the hourly scheduler to run immediately for this org. Only sends to subscribers whose
          day/hour window matches now.
        </p>
        <div className="mt-3">
          <button
            onClick={handleDispatchAll}
            disabled={dispatching}
            className="inline-flex items-center gap-1.5 rounded-md border border-input bg-background px-3 py-2 text-sm hover:bg-accent disabled:opacity-40"
          >
            <Send className="h-3.5 w-3.5" />
            {dispatching ? 'Dispatching…' : 'Run scheduler now'}
          </button>
        </div>
        {lastDispatch && (
          <p className="mt-2 text-xs text-muted-foreground">
            Last run: <span className="font-mono">considered={lastDispatch.considered}</span>{' '}
            <span className="font-mono text-success">sent={lastDispatch.sent}</span>{' '}
            <span className="font-mono">skipped={lastDispatch.skipped}</span>{' '}
            {lastDispatch.errors > 0 && (
              <span className="font-mono text-destructive">errors={lastDispatch.errors}</span>
            )}
          </p>
        )}
      </div>
    </div>
  );
};

export default EmailDigestsPanel;
