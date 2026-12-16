import { useState } from 'react';
import { showDemoCredentials } from '@/lib/runtimeEnv';
import {
  ArrowRight, Loader2, Briefcase, Users, Trophy, Wrench, Megaphone, Database,
  ShieldCheck, Workflow,
} from 'lucide-react';

/**
 * DemoCredentials — one-click sign-in for the seeded dev accounts.
 *
 * In dev mock (ENTRA_DEV_MOCK=true) these seeded users have a NULL
 * password_hash, so any password authenticates — we pass 'dev'. Clicking a
 * role signs in IMMEDIATELY via onInstantLogin (the same AuthContext.login
 * path the form uses), so a demo is a single click with no typing.
 *
 * Sales Manager is featured as the recommended walkthrough persona.
 * super_admin / restricted_partner aren't seeded as dev-mock logins, so
 * they're omitted.
 */

export type DemoAccount = {
  role: string;
  email: string;
  password: string;
  icon: React.ComponentType<{ className?: string }>;
  blurb: string;
};

const FEATURED: DemoAccount = {
  role: 'Sales Manager',
  email: 'sales.manager.dev@pinacca.com',
  password: 'dev',
  icon: Users,
  blurb: 'The full walkthrough — Today · Revenue Attainment · Mission Control',
};

const OTHERS: DemoAccount[] = [
  { role: 'Sales Rep',      email: 'sales.rep.dev@pinacca.com',         password: 'dev', icon: Briefcase,   blurb: 'A rep’s pipeline' },
  { role: 'Executive',      email: 'exec.dev@pinacca.com',              password: 'dev', icon: Trophy,      blurb: 'Strategic overview' },
  { role: 'Pre-Sales',      email: 'pre.sales.dev@pinacca.com',         password: 'dev', icon: Wrench,      blurb: 'Solutioning' },
  { role: 'Marketing Lead', email: 'marketing.lead.dev@pinacca.com',    password: 'dev', icon: Megaphone,   blurb: 'MQL + campaigns' },
  { role: 'Sales Ops',      email: 'sales.ops.dev@pinacca.com',         password: 'dev', icon: Database,     blurb: 'RevOps' },
  { role: 'Delivery PMO',   email: 'delivery.pmo.user.dev@pinacca.com', password: 'dev', icon: Workflow,    blurb: 'Delivery hand-off' },
  { role: 'Org Admin',      email: 'org.admin.dev@pinacca.com',         password: 'dev', icon: ShieldCheck,  blurb: 'Users + settings' },
];

// Staffing division (2026-11-25) — seeded by scripts/seed_staffing.py.
const STAFFING: DemoAccount[] = [
  { role: 'Head of Operations', email: 'staffing.head.dev@pinacca.com',   password: 'dev', icon: Trophy,    blurb: 'Leaderboard + whole team' },
  { role: 'Account Executive', email: 'account.manager.dev@pinacca.com', password: 'dev', icon: Briefcase, blurb: 'Accounts, leads, opportunities' },
  { role: 'Recruiter',       email: 'recruiter.dev@pinacca.com',       password: 'dev', icon: Users,     blurb: 'Fill positions' },
];

type Props = {
  /** Sign in immediately. Returns true on success (parent then navigates away). */
  onInstantLogin: (email: string, password: string) => Promise<boolean>;
};

export const DemoCredentials = ({ onInstantLogin }: Props) => {
  const [busy, setBusy] = useState<string | null>(null);

  // Production safety (H-9): these seeded logins only authenticate while the
  // backend runs in dev-mock (ENTRA_DEV_MOCK=true). Exposing them in a real
  // deployment is information disclosure, so the panel is OPT-IN — it renders
  // ONLY when enabled — via the runtime env var SHOW_DEMO_CREDENTIALS=true on
  // the frontend container, OR the build arg VITE_SHOW_DEMO_CREDENTIALS=true.
  // Forgetting both ships NO panel (fails closed).
  if (!showDemoCredentials()) return null;

  const go = async (a: DemoAccount) => {
    if (busy) return;
    setBusy(a.email);
    const ok = await onInstantLogin(a.email, a.password);
    if (!ok) setBusy(null); // on success the parent unmounts this via onSuccess
  };

  return (
    <div className="space-y-2.5">
      <div className="flex items-center gap-3">
        <span className="h-px flex-1 bg-border" />
        <span className="text-[11px] font-semibold uppercase tracking-wider text-muted-foreground">
          One-click demo sign-in
        </span>
        <span className="h-px flex-1 bg-border" />
      </div>

      {/* Featured — the recommended walkthrough persona */}
      <button
        type="button"
        onClick={() => go(FEATURED)}
        disabled={!!busy}
        className="group flex w-full items-center gap-3 rounded-xl border border-primary/30 bg-primary/5 px-3.5 py-3 text-left transition-all hover:border-primary/60 hover:bg-primary/10 hover:shadow-glow disabled:cursor-not-allowed disabled:opacity-60"
      >
        <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-lg gradient-primary text-primary-foreground shadow-glow">
          {busy === FEATURED.email ? <Loader2 className="h-5 w-5 animate-spin" /> : <FEATURED.icon className="h-5 w-5" />}
        </div>
        <div className="min-w-0 flex-1">
          <div className="flex items-center gap-2">
            <p className="text-sm font-semibold">{FEATURED.role}</p>
            <span className="rounded-full bg-primary/15 px-1.5 py-0.5 text-[10px] font-bold uppercase tracking-wide text-primary">
              Recommended
            </span>
          </div>
          <p className="truncate text-xs text-muted-foreground">{FEATURED.blurb}</p>
        </div>
        <ArrowRight className="h-4 w-4 shrink-0 text-primary transition-transform group-hover:translate-x-0.5" />
      </button>

      {/* The rest — one click each */}
      <div className="grid grid-cols-2 gap-1.5">
        {OTHERS.map((a) => {
          const Icon = a.icon;
          return (
            <button
              key={a.email}
              type="button"
              onClick={() => go(a)}
              disabled={!!busy}
              title={`${a.role} — ${a.blurb}`}
              className="group flex items-center gap-2 rounded-lg border border-border bg-card px-2.5 py-2 text-left transition-all hover:border-primary/40 hover:bg-accent disabled:cursor-not-allowed disabled:opacity-60"
            >
              <div className="flex h-7 w-7 shrink-0 items-center justify-center rounded-md bg-primary/10 text-primary transition-transform group-hover:scale-110">
                {busy === a.email ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Icon className="h-3.5 w-3.5" />}
              </div>
              <span className="truncate text-xs font-medium">{a.role}</span>
            </button>
          );
        })}
      </div>

      {/* Staffing division */}
      <div className="flex items-center gap-3 pt-1">
        <span className="h-px flex-1 bg-border" />
        <span className="text-xs font-semibold uppercase tracking-wider text-muted-foreground">Talent Solutions</span>
        <span className="h-px flex-1 bg-border" />
      </div>
      <div className="grid grid-cols-3 gap-1.5" data-testid="demo-staffing">
        {STAFFING.map((a) => {
          const Icon = a.icon;
          return (
            <button
              key={a.email}
              type="button"
              onClick={() => go(a)}
              disabled={!!busy}
              title={`${a.role} — ${a.blurb}`}
              className="group flex items-center gap-2 rounded-lg border border-border bg-card px-2.5 py-2 text-left transition-all hover:border-primary/40 hover:bg-accent disabled:cursor-not-allowed disabled:opacity-60"
            >
              <div className="flex h-7 w-7 shrink-0 items-center justify-center rounded-md bg-violet-500/10 text-violet-600 transition-transform group-hover:scale-110">
                {busy === a.email ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Icon className="h-3.5 w-3.5" />}
              </div>
              <span className="truncate text-xs font-medium">{a.role}</span>
            </button>
          );
        })}
      </div>

      <p className="text-center text-[11px] text-muted-foreground">
        Demo build · any password · one click signs you in.
      </p>
    </div>
  );
};

export default DemoCredentials;
