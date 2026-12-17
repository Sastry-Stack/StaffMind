import { useState } from 'react';
import { Link } from 'react-router-dom';
import { ArrowRight, CheckCircle2, Circle, Rocket, X } from 'lucide-react';

import { useAuth } from '@/contexts/AuthContext';
import { useRemoteData } from '@/lib/api/useRemoteData';
import { Onboarding, type OnboardingChecklist } from '@/lib/api/endpoints';

const ADMIN_ROLES = new Set(['org_admin', 'super_admin']);

export const Day0Checklist = ({ onDismiss }: { onDismiss?: () => void } = {}) => {
  const { user } = useAuth();
  const isAdmin = !!user && ADMIN_ROLES.has(user.role);
  const [dismissed, setDismissed] = useState(false);

  const state = useRemoteData<OnboardingChecklist>(
    ['onboarding', 'checklist'],
    Onboarding.checklist,
    { enabled: isAdmin && !dismissed },
  );
  const data =
    state.status === 'ok' || state.status === 'partial' ? state.data : null;

  if (!isAdmin || dismissed || !data || data.complete) return null;

  const pending = data.items.filter((i) => !i.done);
  const pct = Math.round((data.done_count / data.total) * 100);

  const dismiss = () => {
    setDismissed(true);
    onDismiss?.();
  };

  return (
    <div className="rounded-xl border border-primary/30 bg-card p-5 shadow-card">
      <div className="flex items-start justify-between gap-3">
        <div className="flex items-center gap-3">
          <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-lg bg-primary/10 text-primary">
            <Rocket className="h-5 w-5" />
          </div>
          <div>
            <h2 className="text-base font-semibold leading-tight">
              Finish setting up your workspace
            </h2>
            <p className="text-sm text-muted-foreground">
              {data.done_count} of {data.total} done · {pending.length} step
              {pending.length === 1 ? '' : 's'} left
            </p>
          </div>
        </div>
        <button
          onClick={dismiss}
          aria-label="Dismiss setup checklist"
          className="rounded-md p-1 text-muted-foreground transition-colors hover:bg-accent hover:text-foreground"
        >
          <X className="h-4 w-4" />
        </button>
      </div>

      <div className="mt-3 h-1.5 w-full overflow-hidden rounded-full bg-secondary/60">
        <div
          className="h-full bg-primary transition-[width] duration-500"
          style={{ width: `${pct}%` }}
        />
      </div>

      <ul className="mt-4 space-y-1">
        {data.items.map((item) => (
          <li
            key={item.key}
            className="flex items-center justify-between gap-3 rounded-lg px-2 py-1.5 transition-colors hover:bg-accent/50"
          >
            <div className="flex min-w-0 items-center gap-2.5">
              {item.done ? (
                <CheckCircle2 className="h-4 w-4 shrink-0 text-success" />
              ) : (
                <Circle className="h-4 w-4 shrink-0 text-muted-foreground" />
              )}
              <span
                className={`truncate text-sm ${
                  item.done ? 'text-muted-foreground' : 'font-medium text-foreground'
                }`}
              >
                {item.label}
              </span>
              <span className="hidden shrink-0 text-xs text-muted-foreground sm:inline">
                · {item.detail}
              </span>
            </div>
            <Link
              to={item.href}
              className={`inline-flex shrink-0 items-center gap-1 rounded-md px-2 py-1 text-xs font-medium transition-colors ${
                item.done
                  ? 'text-muted-foreground hover:bg-accent hover:text-foreground'
                  : 'bg-primary/10 text-primary hover:bg-primary/20'
              }`}
            >
              {item.done && item.auto ? 'Review' : item.action}
              <ArrowRight className="h-3 w-3" />
            </Link>
          </li>
        ))}
      </ul>
    </div>
  );
};
