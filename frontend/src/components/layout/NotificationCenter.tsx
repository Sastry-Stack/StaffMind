import { useEffect, useRef, useState } from 'react';
import { motion, AnimatePresence } from 'framer-motion';
import { Bell, Mail, MessagesSquare, AlertTriangle, Check, X } from 'lucide-react';
import { toast } from 'sonner';
import { useNavigate } from 'react-router-dom';
import { useRemoteData } from '@/lib/api/useRemoteData';
import { formatDate } from '@/lib/format';
import { Notifications as NotificationsApi, type NotificationRecord } from '@/lib/api/endpoints';

function notificationHref(n: NotificationRecord): string {
  const { linked_entity_type: type, linked_entity_id: id, title } = n;
  if (type?.startsWith('saved_views:')) {
    const grid = type.slice('saved_views:'.length);
    if (['opportunities', 'leads', 'accounts', 'contacts'].includes(grid)) {
      return `/${grid}`;
    }
  }
  if (type && id) {
    switch (type) {
      case 'opportunities': return `/deals/${id}`;
      case 'accounts': return `/accounts?account_id=${id}`;
      case 'contacts': return `/contacts?contact_id=${id}`;
      case 'leads': return `/leads?lead_id=${id}`;
      case 'users': return '/settings/users?tab=pending';
    }
  }
  const t = (title ?? '').toLowerCase();
  if (t.startsWith('[ops]')) return '/revenue-attainment';
  if (t.includes('approval')) return '/approvals';
  if (t.includes('forecast')) return '/forecasting';
  return '/today';
}


const channelConfig: Record<string, { icon: typeof Bell; color: string }> = {
  teams: { icon: MessagesSquare, color: 'text-info bg-info/10' },
  email: { icon: Mail, color: 'text-chart-5 bg-chart-5/10' },
  in_app: { icon: Bell, color: 'text-primary bg-primary/10' },
};

const relativeTime = (iso: string | null): string => {
  if (!iso) return '—';
  const t = Date.parse(iso);
  if (!Number.isFinite(t)) return '—';
  const diffMs = Date.now() - t;
  const minutes = Math.floor(diffMs / 60_000);
  if (minutes < 1) return 'just now';
  if (minutes < 60) return `${minutes}m ago`;
  const hours = Math.floor(minutes / 60);
  if (hours < 24) return `${hours}h ago`;
  const days = Math.floor(hours / 24);
  if (days < 7) return `${days}d ago`;
  return formatDate(iso);
};

const isUnread = (n: NotificationRecord) => n.status !== 'read';

const NO_ITEMS: NotificationRecord[] = [];

export const OPEN_NOTIFICATION_CENTER_EVENT = 'staffmind:open-notification-center';

export const NotificationCenter = () => {
  const [isOpen, setIsOpen] = useState(false);
  const navigate = useNavigate();
  const rootRef = useRef<HTMLDivElement>(null);

  const state = useRemoteData(
    ['notifications', 'feed'],
    () => NotificationsApi.list({ limit: 20 }),
  );
  const remoteItems =
    state.status === 'ok' || state.status === 'partial' ? state.data.items : NO_ITEMS;
  const remoteUnread =
    state.status === 'ok' || state.status === 'partial' ? state.data.unread_count : 0;

  const [items, setItems] = useState<NotificationRecord[]>(remoteItems);
  const [unreadCount, setUnreadCount] = useState(remoteUnread);
  useEffect(() => {
    setItems(remoteItems);
    setUnreadCount(remoteUnread);
  }, [remoteItems, remoteUnread]);

  const toggleOpen = () => {
    const next = !isOpen;
    setIsOpen(next);
    if (next) state.retry();
  };

  const retryRef = useRef(state.retry);
  retryRef.current = state.retry;
  useEffect(() => {
    const openFromEvent = () => {
      setIsOpen(true);
      retryRef.current();
    };
    window.addEventListener(OPEN_NOTIFICATION_CENTER_EVENT, openFromEvent);
    return () => window.removeEventListener(OPEN_NOTIFICATION_CENTER_EVENT, openFromEvent);
  }, []);

  useEffect(() => {
    if (!isOpen) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setIsOpen(false);
    };
    const onPointerDown = (e: MouseEvent) => {
      if (!rootRef.current?.contains(e.target as Node)) setIsOpen(false);
    };
    window.addEventListener('keydown', onKey);
    document.addEventListener('mousedown', onPointerDown);
    return () => {
      window.removeEventListener('keydown', onKey);
      document.removeEventListener('mousedown', onPointerDown);
    };
  }, [isOpen]);

  const markRead = async (n: NotificationRecord) => {
    if (!isUnread(n)) return;
    setItems(prev => prev.map(i =>
      i.id === n.id ? { ...i, status: 'read', read_at: new Date().toISOString() } : i,
    ));
    setUnreadCount(c => Math.max(0, c - 1));
    try {
      await NotificationsApi.markRead(n.id);
    } catch {
      setItems(prev => prev.map(i =>
        i.id === n.id ? { ...i, status: n.status, read_at: n.read_at } : i,
      ));
      setUnreadCount(c => c + 1);
      toast.error("Couldn't mark notification as read");
    }
  };

  const dismiss = async (n: NotificationRecord) => {
    const index = items.findIndex(i => i.id === n.id);
    const wasUnread = isUnread(n);
    setItems(prev => prev.filter(i => i.id !== n.id));
    if (wasUnread) setUnreadCount(c => Math.max(0, c - 1));
    try {
      await NotificationsApi.dismiss(n.id);
    } catch {
      setItems(prev => {
        const next = [...prev];
        next.splice(Math.max(0, index), 0, n);
        return next;
      });
      if (wasUnread) setUnreadCount(c => c + 1);
      toast.error("Couldn't clear that notification");
    }
  };

  const markAllRead = async () => {
    const prevItems = items;
    const prevUnread = unreadCount;
    setItems(prev => prev.map(i =>
      isUnread(i) ? { ...i, status: 'read', read_at: new Date().toISOString() } : i,
    ));
    setUnreadCount(0);
    try {
      await NotificationsApi.markAllRead();
    } catch {
      setItems(prevItems);
      setUnreadCount(prevUnread);
      toast.error("Couldn't mark notifications as read");
    }
  };

  return (
    <div className="relative" ref={rootRef}>
      <button
        onClick={toggleOpen}
        aria-label={unreadCount > 0 ? `Notifications — ${unreadCount} unread` : 'Notifications'}
        className="relative rounded-lg p-2 text-muted-foreground transition-colors hover:bg-accent"
      >
        <Bell className="h-5 w-5" />
        {unreadCount > 0 && (
          <span className="absolute right-1 top-1 flex h-4 w-4 items-center justify-center rounded-full bg-destructive text-xs font-bold text-destructive-foreground">
            {unreadCount}
          </span>
        )}
      </button>

      <AnimatePresence>
        {isOpen && (
          <>
            <motion.div
              initial={{ opacity: 0, y: -10, scale: 0.95 }}
              animate={{ opacity: 1, y: 0, scale: 1 }}
              exit={{ opacity: 0, y: -10, scale: 0.95 }}
              className="absolute right-0 top-full mt-2 z-50 w-96 rounded-xl border border-border bg-card shadow-lg overflow-hidden"
            >
              <div className="flex items-center justify-between border-b border-border p-4">
                <div>
                  <h3 className="text-sm font-semibold">Notifications</h3>
                  <p className="text-xs text-muted-foreground">{unreadCount} unread</p>
                </div>
                {unreadCount > 0 && (
                  <button onClick={markAllRead} className="text-xs text-primary hover:underline">
                    Mark all read
                  </button>
                )}
              </div>
              <div className="max-h-96 overflow-y-auto">
                {state.status === 'loading' && (
                  <p className="p-6 text-center text-xs text-muted-foreground">Loading notifications…</p>
                )}
                {(state.status === 'down' || state.status === 'forbidden') && (
                  <div className="p-6 text-center">
                    <AlertTriangle className="mx-auto mb-2 h-4 w-4 text-destructive" />
                    <p className="text-xs text-muted-foreground">Couldn't load notifications</p>
                    <button
                      onClick={state.retry}
                      className="mt-2 text-xs font-medium text-primary hover:underline"
                    >
                      Retry
                    </button>
                  </div>
                )}
                {state.status === 'empty' && (
                  <p className="p-6 text-center text-xs text-muted-foreground">
                    No notifications yet — approvals and agent activity will land here.
                  </p>
                )}
                {(state.status === 'ok' || state.status === 'partial') && items.map((notif) => {
                  const config = channelConfig[notif.channel] ?? channelConfig.in_app;
                  const Icon = config.icon;
                  const unread = isUnread(notif);
                  const href = notificationHref(notif);
                  return (
                    <div
                      key={notif.id}
                      className={`group/notif flex items-start gap-1 border-b border-border transition-colors hover:bg-accent/50 ${
                        unread ? 'bg-primary/5' : ''
                      }`}
                    >
                      <button
                        onClick={() => {
                          void markRead(notif);
                          if (href) { setIsOpen(false); navigate(href); }
                        }}
                        className={`flex min-w-0 flex-1 items-start gap-3 p-3 text-left ${
                          href ? 'cursor-pointer' : ''
                        }`}
                      >
                        <div className={`mt-0.5 rounded-lg p-1.5 shrink-0 ${config.color}`}>
                          <Icon className="h-3.5 w-3.5" />
                        </div>
                        <div className="min-w-0 flex-1">
                          <div className="flex items-center gap-2">
                            <p className="text-xs font-semibold">{notif.title}</p>
                            {unread && <span className="h-1.5 w-1.5 shrink-0 rounded-full bg-primary" />}
                          </div>
                          <p className="mt-0.5 text-xs text-muted-foreground line-clamp-2">{notif.body}</p>
                          <p className="mt-1 text-xs text-muted-foreground/60">{relativeTime(notif.created_at)}</p>
                        </div>
                      </button>

                      <div className="flex shrink-0 items-center gap-0.5 p-2 opacity-0 transition-opacity focus-within:opacity-100 group-hover/notif:opacity-100">
                        {unread && (
                          <button
                            onClick={() => void markRead(notif)}
                            aria-label={`Mark "${notif.title}" as read`}
                            title="Mark as read"
                            className="rounded p-1 text-muted-foreground transition-colors hover:bg-accent hover:text-foreground"
                          >
                            <Check className="h-3.5 w-3.5" />
                          </button>
                        )}
                        <button
                          onClick={() => void dismiss(notif)}
                          aria-label={`Clear "${notif.title}"`}
                          title="Clear"
                          className="rounded p-1 text-muted-foreground transition-colors hover:bg-destructive/10 hover:text-destructive"
                        >
                          <X className="h-3.5 w-3.5" />
                        </button>
                      </div>
                    </div>
                  );
                })}
              </div>
            </motion.div>
          </>
        )}
      </AnimatePresence>
    </div>
  );
};
