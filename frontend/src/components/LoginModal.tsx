import { useEffect, useId, useState } from 'react';
import { motion, AnimatePresence } from 'framer-motion';
import {
  Lock, Mail, AlertCircle, CheckCircle2, ArrowLeft,
  User, Phone, Building, Briefcase, MapPin, IdCard, Check, Loader2,
  Eye, EyeOff, AlertTriangle, ChevronDown,
} from 'lucide-react';
import { Dialog, DialogContent, DialogTitle } from '@/components/ui/dialog';
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from '@/components/ui/collapsible';
import { useAuth } from '../contexts/AuthContext';
import { Auth, type RegisterBody } from '../lib/api/endpoints';
import { showDemoCredentials } from '../lib/runtimeEnv';
import { ThemeToggle } from './layout/ThemeToggle';
import { AuthShowcasePanel } from './auth/AuthShowcasePanel';
import { DemoCredentials } from './auth/DemoCredentials';
import { emailShapeError, isEmailComplete } from './auth/authValidation';
import { INVALID_FIELD } from '@/lib/forms/useFieldGuard';
import { BRAND_NAME } from '@/lib/brand';
import { cn } from '@/lib/utils';

interface LoginModalProps {
  open: boolean;
  onClose: () => void;
  onSuccess: () => void;
}

type ModalView = 'login' | 'register' | 'forgot';

// localStorage key for Remember-Me (email only — never the password).
const REMEMBER_KEY = 'staffmind_remember_email';

const SELECTABLE_ROLES: {
  value: string;
  label: string;
  note?: string;
  forbidden?: boolean;
}[] = [
  { value: 'sales_rep',          label: 'Sales Rep',                       note: 'Account Executives, individual sellers' },
  { value: 'pre_sales',          label: 'Pre-Sales / Solution Engineer',   note: 'Supports sellers on Developing+ opps' },
  { value: 'marketing_lead',     label: 'Marketing Lead',                  note: 'Reviews MQL recommendations; manages campaigns' },
  { value: 'sales_ops',          label: 'Sales Ops',                       note: 'RevOps, data hygiene, dedup, migration' },
  { value: 'sales_manager',      label: 'Sales Manager',                   note: 'First-line manager; owns team forecast' },
  { value: 'exec',               label: 'Executive',                       note: 'CRO/CEO; read-everything, no business writes' },
  { value: 'restricted_partner', label: 'Restricted Partner',              note: 'External partner — admin-review required' },
  { value: 'org_admin',          label: 'Org Admin',                       note: 'Manage users/roles/settings — admin-review required' },
  { value: 'delivery_pmo_user',  label: 'Delivery PMO',                    note: 'Delivery snapshot upload + hand-off — admin-review required' },
  { value: 'super_admin',        label: 'Super Admin',                     note: 'Vendor-only — cannot be self-requested', forbidden: true },
  { value: 'delivery_pmo_system',label: 'Delivery PMO (System)',           note: 'System actor — never assign to humans',   forbidden: true },
];

const LoginModal = ({ open, onClose, onSuccess }: LoginModalProps) => {
  const [view, setView] = useState<ModalView>('login');

  const close = () => { setView('login'); onClose(); };

  return (
    <Dialog open={open} onOpenChange={(o) => { if (!o) close(); }}>
      <DialogContent className="grid w-[calc(100%-2rem)] max-w-5xl max-h-[92vh] gap-0 overflow-hidden rounded-2xl sm:rounded-2xl border-border bg-card p-0 shadow-2xl lg:grid-cols-2">
        {/* Left — AI showcase (hidden < lg) */}
        <AuthShowcasePanel />

        {/* Right — auth card */}
        <div className="relative flex max-h-[92vh] flex-col overflow-y-auto p-6 sm:p-8">
          {/* Top bar: back (when nested) + theme toggle; close is the Dialog's built-in X */}
          <div className="mb-5 flex items-center justify-between">
            <div className="flex items-center gap-2 lg:hidden">
              <span className="text-sm font-bold tracking-tight">{BRAND_NAME}</span>
            </div>
            <div className="ml-auto flex items-center gap-1.5 pr-8">
              {view !== 'login' && (
                <button
                  onClick={() => setView('login')}
                  className="rounded-md p-1.5 hover:bg-accent text-muted-foreground"
                  aria-label="Back to sign in"
                >
                  <ArrowLeft className="h-4 w-4" />
                </button>
              )}
              <ThemeToggle />
            </div>
          </div>

          {/* `my-auto`, not `flex-1`.
              `flex-1` grew this wrapper to fill the column but left its
              contents pinned to the TOP of it, so the column's spare height
              showed up as dead space under the form. That went unnoticed while
              the sign-in view was tall; making SSO the only thing on it shrank
              the content and the gap became the whole bottom half.
              Auto margins absorb only FREE space: the block sits centred when
              the column is taller than it (the showcase panel sets the grid
              row height at lg), and the margins collapse to zero when it is
              not — so nothing is ever pushed above the scroll origin, which is
              what `justify-center` would do to the tall Register view. */}
          <div className="my-auto">
            <ViewHeader view={view} />
            <AnimatePresence mode="wait">
              <motion.div
                key={view}
                initial={{ opacity: 0, x: 12 }}
                animate={{ opacity: 1, x: 0 }}
                exit={{ opacity: 0, x: -12 }}
                transition={{ duration: 0.18 }}
              >
                {view === 'login' && (
                  <SignInView
                    onSuccess={onSuccess}
                    onGoRegister={() => setView('register')}
                    onGoForgot={() => setView('forgot')}
                  />
                )}
                {view === 'register' && <RegisterView onSuccess={() => setView('login')} />}
                {view === 'forgot' && <ForgotView onBack={() => setView('login')} />}
              </motion.div>
            </AnimatePresence>
          </div>
        </div>
      </DialogContent>
    </Dialog>
  );
};

export default LoginModal;

// ============================================================================
// Header
// ============================================================================

const VIEW_TITLES: Record<ModalView, { title: string; subtitle: string }> = {
  login:    { title: 'Welcome back',          subtitle: 'Sign in to your AI-native sales workspace' },
  register: { title: 'Create your account',   subtitle: 'Reviewed by your administrator before activation' },
  forgot:   { title: 'Reset your password',   subtitle: 'We’ll email a reset link to your work address' },
};

const ViewHeader = ({ view }: { view: ModalView }) => {
  const { title, subtitle } = VIEW_TITLES[view];
  return (
    <div className="mb-5">
      <DialogTitle className="text-2xl font-bold tracking-tight">{title}</DialogTitle>
      <p className="text-sm text-muted-foreground mt-1">{subtitle}</p>
    </div>
  );
};

// ============================================================================
// Sign In
// ============================================================================

// Microsoft's own four-square mark — no lucide equivalent, and swapping in a
// generic icon would make the button unrecognizable as the real SSO option.
const MicrosoftLogo = () => (
  <svg width="16" height="16" viewBox="0 0 21 21" aria-hidden="true">
    <rect x="1" y="1" width="9" height="9" fill="#f25022" />
    <rect x="11" y="1" width="9" height="9" fill="#7fba00" />
    <rect x="1" y="11" width="9" height="9" fill="#00a4ef" />
    <rect x="11" y="11" width="9" height="9" fill="#ffb900" />
  </svg>
);

const SignInView = ({
  onSuccess, onGoRegister, onGoForgot,
}: {
  onSuccess: () => void;
  onGoRegister: () => void;
  onGoForgot: () => void;
}) => {
  const { login, error: authError, lastAuthError } = useAuth();
  // Dev convenience: pre-fill the Org Admin dev account so the demo stack
  // is one click to sign in. OPT-IN (CTO-REVIEW-V1 H-9): the flag must be
  // explicitly 'true' — a build that never sets it ships a BLANK form.
  // The old !== 'false' polarity failed OPEN: any prod build that forgot
  // the flag pre-filled admin credentials. Dev compose sets it true.
  const devPrefill = showDemoCredentials();
  const [email, setEmail] = useState(devPrefill ? 'org.admin.dev@pinacca.com' : '');
  const [password, setPassword] = useState(devPrefill ? 'dev' : '');
  const [remember, setRemember] = useState(false);
  // Is the local email/password section open? ALWAYS closed on open — no demo
  // exception, no returning-user exception. The modal has one job on arrival:
  // show one obvious way in. A section that is sometimes already expanded is
  // the same ambiguity this UAT was raised about, just less often. Demo builds
  // still prefill the fields (visible the moment it is expanded) and the
  // one-click demo panel sits outside this section, so nothing is buried.
  const [localOpen, setLocalOpen] = useState(false);
  const [error, setError] = useState('');
  const [loading, setLoading] = useState(false);
  const [ssoLoading, setSsoLoading] = useState(false);
  // Has the Microsoft button revealed its email field yet? The domain of
  // that email selects the organization, and therefore which Entra app
  // registration to redirect to (Phase 8). Starts closed so the modal still
  // opens on a single, obvious action.
  const [ssoPrompt, setSsoPrompt] = useState(false);

  // Hydrate Remember-Me on mount. It restores the EMAIL, not the open state:
  // the section stays shut so every visitor meets the same modal.
  useEffect(() => {
    const saved = localStorage.getItem(REMEMBER_KEY);
    if (saved) { setEmail(saved); setRemember(true); }
  }, []);

  const emailErr = emailShapeError(email);
  const emailOk = isEmailComplete(email);

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError('');
    if (emailErr) { setError(emailErr); return; }
    setLoading(true);
    try {
      if (remember) localStorage.setItem(REMEMBER_KEY, email.trim());
      else localStorage.removeItem(REMEMBER_KEY);
      const ok = await login(email, password);
      if (ok) onSuccess();
      // The REASON the server gave — "Invalid email or password." — not a
      // guess about the API being down.
      else setError(lastAuthError() ?? authError ?? 'Login failed. Check that the API is running.');
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Login failed');
    } finally {
      setLoading(false);
    }
  };

  // Organization SSO: get the Microsoft authorize URL, then navigate the
  // whole page there — this is a full OIDC redirect, not an API call the
  // app stays mounted through. The callback lands back on /sso/complete.
  const startSso = async () => {
    setError('');

    // THE EMAIL IS NOW REQUIRED, AND IT IS NOT A CREDENTIAL.
    //
    // Entra app registrations are per organization (Phase 8), so the
    // authority and client id differ per tenant and there is no single
    // directory left to redirect to. The DOMAIN picks the organization;
    // nothing else about the address is trusted, and the directory still
    // decides who the person is.
    //
    // It reuses the `email` state the password form already owns rather than
    // adding a second field — one email input on this screen, not two that
    // can disagree (rule 12). The state lives in this component, so the value
    // survives the collapsible unmounting its contents.
    const addr = email.trim();
    if (!addr) {
      // Reveal the field rather than refuse. Nothing has gone wrong yet —
      // this is the first half of a two-step action, not a validation
      // failure, so it must not render as an error.
      setSsoPrompt(true);
      return;
    }

    setSsoLoading(true);
    try {
      const { authorize_url } = await Auth.ssoStart(addr);
      window.location.href = authorize_url;
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not start Microsoft sign-in.');
      setSsoLoading(false);
    }
  };

  // One-click demo sign-in: same auth path as the form, no typing. Returns
  // true on success so DemoCredentials knows the parent is navigating away.
  const instantLogin = async (em: string, pw: string): Promise<boolean> => {
    setError('');
    try {
      const ok = await login(em, pw);
      if (ok) { onSuccess(); return true; }
      setError(lastAuthError() ?? authError ?? 'Login failed. Check that the API is running.');
      return false;
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Login failed');
      return false;
    }
  };

  return (
    <div className="space-y-4">
      {/* Errors live OUTSIDE the collapsible, deliberately. `startSso` writes
          into this same `error` state, and with the email section collapsed an
          SSO failure — an unreachable API, a 503 from Entra — would otherwise
          render inside a hidden region: the user clicks the only button on the
          modal and watches nothing happen. */}
      <ErrorBanner error={error} />

      {/* SSO is THE way in, so it carries the primary treatment the local
          submit button used to have. It sits outside the <form> below because
          choosing it is not a submission of that form.

          IT OWNS ITS OWN EMAIL STEP. Entra app registrations are per
          organization (Phase 8), so the email's DOMAIN is what selects which
          directory to redirect to — the button cannot build a URL without it.

          An earlier cut asked for that email by EXPANDING the password
          section below, which was wrong twice over: it answered "sign in with
          Microsoft" by opening a password form, and it surfaced a red error
          for something the user had not got wrong. The field belongs here,
          with the button that needs it, and appearing is not a failure. */}
      {ssoPrompt && (
        <div className="space-y-1.5">
          <label htmlFor="sso-email" className="text-sm font-medium">
            Work email
          </label>
          <input
            id="sso-email"
            type="email"
            autoFocus
            value={email}
            onChange={(e) => setEmail(e.target.value)}
            onKeyDown={(e) => { if (e.key === 'Enter') void startSso(); }}
            placeholder="you@company.com"
            className="w-full rounded-lg border border-input bg-background px-3 py-2 text-sm outline-none focus:ring-2 focus:ring-ring"
          />
          <p className="text-xs text-muted-foreground">
            We&apos;ll send you to your organization&apos;s sign-in page.
          </p>
        </div>
      )}

      <button
        type="button"
        onClick={startSso}
        disabled={ssoLoading}
        className="flex w-full items-center justify-center gap-2 rounded-lg gradient-primary px-4 py-2.5 text-sm font-medium text-primary-foreground shadow-glow transition-all hover:opacity-90 disabled:opacity-50 disabled:cursor-not-allowed"
      >
        {ssoLoading ? <Loader2 className="h-4 w-4 animate-spin" /> : <MicrosoftLogo />}
        {ssoPrompt ? 'Continue' : 'Sign in with Microsoft'}
      </button>

      <div className="relative flex items-center py-1">
        <div className="flex-1 border-t border-border" />
        <span className="px-2 text-[11px] uppercase tracking-wide text-muted-foreground">or</span>
        <div className="flex-1 border-t border-border" />
      </div>

      {/* Local sign-in — still here, one deliberate click away rather than
          competing with Microsoft for the same glance (UAT 2026-09-17).
          Radix unmounts the content while closed, which is what lets the email
          field keep its `autoFocus`: nothing is focused when the modal opens on
          SSO, and the field takes focus the moment someone expands this. */}
      {/* A bordered card, not a line of text with a chevron. Centred quiet text
          reads as a caption — people did not know it could be clicked. A framed
          row with an icon, a right-aligned chevron and a hover state is the
          shape everything else expandable in this product already uses. */}
      <Collapsible
        open={localOpen}
        onOpenChange={setLocalOpen}
        className="overflow-hidden rounded-lg border border-border"
      >
        <CollapsibleTrigger className="flex w-full items-center justify-between gap-2 px-4 py-3 text-sm font-medium transition-colors hover:bg-accent">
          <span className="flex items-center gap-2">
            <Mail className="h-4 w-4 text-muted-foreground" />
            Sign in with email
          </span>
          <ChevronDown className={`h-4 w-4 shrink-0 text-muted-foreground transition-transform ${localOpen ? 'rotate-180' : ''}`} />
        </CollapsibleTrigger>

        <CollapsibleContent className="space-y-4 border-t border-border px-4 py-4">
          <form onSubmit={submit} className="space-y-4" autoComplete="on">
            <ValidatedEmailField
              value={email} onChange={setEmail} autoFocus
              autoComplete="username" error={emailErr} valid={emailOk}
            />
            <TextField
              label="Password" type="password" icon={Lock} value={password}
              onChange={(v) => { setPassword(v); if (error) setError(''); }}
              placeholder="Enter password"
              autoComplete="current-password"
              invalid={!!error}
            />

            <div className="flex items-center justify-between">
              <label className="flex cursor-pointer items-center gap-2 text-xs text-muted-foreground">
                <button
                  type="button"
                  role="checkbox"
                  aria-checked={remember}
                  onClick={() => setRemember((r) => !r)}
                  className={`flex h-4 w-4 items-center justify-center rounded border transition-colors ${
                    remember ? 'border-primary bg-primary text-primary-foreground' : 'border-input bg-background'
                  }`}
                >
                  {remember && <Check className="h-3 w-3" />}
                </button>
                Remember me
              </label>
              <button type="button" onClick={onGoForgot} className="text-xs text-primary hover:underline">
                Forgot password?
              </button>
            </div>

            {/* The outline treatment Microsoft vacated: this is the secondary
                path now, and the two buttons must not both read as primary. */}
            <button
              type="submit"
              disabled={loading || !emailOk || !password}
              className="flex w-full items-center justify-center gap-2 rounded-lg border border-border px-4 py-2.5 text-sm font-medium hover:bg-accent disabled:opacity-50 disabled:cursor-not-allowed"
            >
              {loading ? (<><Loader2 className="h-4 w-4 animate-spin" /> Authenticating…</>) : 'Sign In'}
            </button>
          </form>

          {/* Registration lives in here too: it creates a LOCAL account, so it
              belongs with the local path. In production a self-registrant lands
              in the approval queue and still cannot get in, which is the same
              confusion this UAT is about — someone who deliberately opens this
              section finds both, and the default view offers only Microsoft. */}
          <p className="text-center text-xs text-muted-foreground">
            New to {BRAND_NAME}?{' '}
            <button type="button" onClick={onGoRegister} className="font-medium text-primary hover:underline">
              Create an account
            </button>
          </p>
        </CollapsibleContent>
      </Collapsible>

      {/* Outside the collapsible: it self-gates to null unless the demo flag is
          on, so production sees nothing and a demo build keeps its one-click
          buttons exactly where they have always been. */}
      <DemoCredentials onInstantLogin={instantLogin} />
    </div>
  );
};

// ============================================================================
// Register
// ============================================================================

const RegisterView = ({ onSuccess }: { onSuccess: () => void }) => {
  const [form, setForm] = useState<RegisterBody>({
    full_name: '', email: '', username: '', password: '', confirm_password: '',
    mobile_number: '', department: '', job_title: '', requested_role: 'sales_rep',
    work_location: '',
  });
  const [error, setError] = useState('');
  const [submitted, setSubmitted] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);

  const setField = <K extends keyof RegisterBody>(k: K, v: RegisterBody[K]) =>
    setForm(prev => ({ ...prev, [k]: v }));

  const emailErr = emailShapeError(form.email);

  const clientValidate = (): string | null => {
    if (!form.full_name?.trim()) return 'Full name is required.';
    if (emailErr) return emailErr;
    // NO domain rule here. Which domains are permitted depends on which
    // organization owns them — a fact only the server has (org_email_domains).
    // The hard-coded check this replaces made it impossible for any other
    // tenant's staff to even SUBMIT this form.
    if (!form.username || form.username.length < 3)
      return 'Username must be at least 3 characters.';
    if (!/^[a-zA-Z0-9._-]+$/.test(form.username))
      return 'Username may only contain letters, digits, dot, underscore, hyphen.';
    if (form.password.length < 12)
      return 'Password must be at least 12 characters long.';
    if (!/[A-Za-z]/.test(form.password) || !/\d/.test(form.password) || !/[!@#$%^&*()_+\-=[\]{};:'",.<>/?\\|`~]/.test(form.password))
      return 'Password must include letters, digits, and at least one special character.';
    if (form.password !== form.confirm_password)
      return 'Passwords do not match.';
    return null;
  };

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError('');
    const bad = clientValidate();
    if (bad) { setError(bad); return; }
    setLoading(true);
    try {
      const r = await Auth.register(form);
      setSubmitted(r.message);
      setTimeout(onSuccess, 4500);
    } catch (err) {
      const e = err as { response?: { data?: { error?: { message?: string; details?: { fields?: Array<{ msg?: string }> } } } }; message?: string };
      const detail = e?.response?.data?.error;
      const field0 = detail?.details?.fields?.[0]?.msg;
      setError(field0 ?? detail?.message ?? e?.message ?? 'Registration failed.');
    } finally {
      setLoading(false);
    }
  };

  if (submitted) {
    return (
      <div className="flex flex-col items-center gap-3 py-6 text-center">
        <CheckCircle2 className="h-10 w-10 text-emerald-500" />
        <h3 className="text-base font-semibold">Registration received</h3>
        <p className="text-sm text-muted-foreground max-w-sm">{submitted}</p>
        <p className="text-xs text-muted-foreground">Returning to sign in…</p>
      </div>
    );
  }

  return (
    <form onSubmit={submit} className="space-y-3" autoComplete="off">
      <TextField label="Full name *" icon={User} value={form.full_name}
        onChange={v => setField('full_name', v)} placeholder="e.g. Jane Doe" autoFocus autoComplete="off" />
      <ValidatedEmailField
        label="Work email *"
        value={form.email} onChange={v => setField('email', v)}
        autoComplete="off" error={emailErr} valid={isEmailComplete(form.email)}
        placeholder="e.g. you@company.com"
      />
      <TextField label="Username *" icon={IdCard} value={form.username}
        onChange={v => setField('username', v)} placeholder="e.g. jdoe" autoComplete="off" />
      <div className="grid grid-cols-2 gap-3">
        <TextField label="Password *" type="password" icon={Lock} value={form.password}
          onChange={v => setField('password', v)} placeholder="12+ chars, mix" autoComplete="new-password" />
        <TextField label="Confirm password *" type="password" icon={Lock} value={form.confirm_password}
          onChange={v => setField('confirm_password', v)} placeholder="Re-enter" autoComplete="new-password" />
      </div>
      <TextField label="Mobile number" icon={Phone} value={form.mobile_number ?? ''}
        onChange={v => setField('mobile_number', v)} placeholder="e.g. +1 555 123 4567" autoComplete="off" />
      <div className="grid grid-cols-2 gap-3">
        <TextField label="Department" icon={Building} value={form.department ?? ''}
          onChange={v => setField('department', v)} placeholder="e.g. Sales" autoComplete="off" />
        <TextField label="Job title" icon={Briefcase} value={form.job_title ?? ''}
          onChange={v => setField('job_title', v)} placeholder="e.g. Account Executive" autoComplete="off" />
      </div>
      <div>
        <label className="mb-1.5 block text-xs font-medium text-muted-foreground">Role you're requesting *</label>
        <select
          className="h-10 w-full rounded-lg border border-input bg-background px-3 text-sm outline-none focus:ring-2 focus:ring-ring"
          value={form.requested_role}
          onChange={e => setField('requested_role', e.target.value)}
        >
          {SELECTABLE_ROLES.map(r => (
            <option key={r.value} value={r.value} disabled={r.forbidden}>
              {r.label}{r.note ? ` — ${r.note}` : ''}{r.forbidden ? '  (not allowed)' : ''}
            </option>
          ))}
        </select>
        {(() => {
          const def = SELECTABLE_ROLES.find(r => r.value === form.requested_role);
          if (!def) return null;
          if (def.forbidden) {
            return <p className="mt-1 text-xs text-amber-700"><AlertTriangle className="inline h-3 w-3 mr-1" />{def.note}. The server will downgrade this to Sales Rep.</p>;
          }
          return (
            <p className="mt-1 text-xs text-muted-foreground">
              {def.note}. {(['org_admin', 'restricted_partner'].includes(def.value))
                ? 'An administrator must approve this elevated request.'
                : 'Admins may adjust your role on approval.'}
            </p>
          );
        })()}
      </div>
      <TextField label="Work location" icon={MapPin} value={form.work_location ?? ''}
        onChange={v => setField('work_location', v)} placeholder="e.g. Bengaluru, IN" autoComplete="off" />
      <ErrorBanner error={error} />
      <button
        type="submit"
        disabled={loading}
        className="flex w-full items-center justify-center gap-2 rounded-lg gradient-primary px-4 py-2.5 text-sm font-medium text-primary-foreground shadow-glow transition-all hover:opacity-90 disabled:opacity-50 disabled:cursor-not-allowed"
      >
        {loading ? (<><Loader2 className="h-4 w-4 animate-spin" /> Creating account…</>) : 'Create account'}
      </button>
      <p className="text-xs text-muted-foreground">
        After submission your account will be in <strong>pending</strong> until an administrator approves it.
        You'll receive an email when it's been reviewed.
      </p>
    </form>
  );
};

// ============================================================================
// Forgot Password
// ============================================================================

const ForgotView = ({ onBack }: { onBack: () => void }) => {
  const [email, setEmail] = useState('');
  const [message, setMessage] = useState<string | null>(null);
  const [devToken, setDevToken] = useState<string | null>(null);
  const [error, setError] = useState('');
  const [loading, setLoading] = useState(false);

  const emailErr = emailShapeError(email);
  const emailOk = isEmailComplete(email);

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError('');
    if (emailErr) { setError(emailErr); return; }
    setLoading(true);
    try {
      const r = await Auth.forgotPassword(email);
      setMessage(r.message);
      if (r.dev_token) setDevToken(r.dev_token);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Request failed.');
    } finally {
      setLoading(false);
    }
  };

  if (message) {
    const resetUrl = devToken ? `${window.location.origin}/reset-password?token=${devToken}` : null;
    return (
      <div className="space-y-4">
        <div className="flex flex-col items-center gap-3 py-4 text-center">
          <CheckCircle2 className="h-10 w-10 text-emerald-500" />
          <p className="text-sm text-muted-foreground max-w-sm">{message}</p>
        </div>
        {devToken && (
          <div className="rounded-md border border-amber-500/40 bg-amber-500/10 p-3 text-xs">
            <p className="font-semibold text-amber-700 mb-1">Dev mode — token below (SMTP not configured)</p>
            <p className="text-muted-foreground mb-2">Click the link to set a new password:</p>
            <a href={resetUrl ?? '#'} className="break-all text-primary hover:underline">{resetUrl}</a>
          </div>
        )}
        <button type="button" onClick={onBack}
          className="w-full rounded-lg border border-border px-4 py-2 text-sm hover:bg-accent">
          Back to sign in
        </button>
      </div>
    );
  }

  return (
    <form onSubmit={submit} className="space-y-4" autoComplete="off">
      <ValidatedEmailField
        value={email} onChange={setEmail} autoFocus
        autoComplete="off" error={emailErr} valid={emailOk}
      />
      <ErrorBanner error={error} />
      <button
        type="submit"
        disabled={loading || !emailOk}
        className="flex w-full items-center justify-center gap-2 rounded-lg gradient-primary px-4 py-2.5 text-sm font-medium text-primary-foreground shadow-glow transition-all hover:opacity-90 disabled:opacity-50 disabled:cursor-not-allowed"
      >
        {loading ? (<><Loader2 className="h-4 w-4 animate-spin" /> Sending…</>) : 'Send reset link'}
      </button>
    </form>
  );
};

// ============================================================================
// Shared widgets
// ============================================================================

const TextField = ({
  label, type = 'text', icon: Icon, value, onChange, placeholder, autoFocus, autoComplete,
  invalid = false,
}: {
  label: string;
  type?: string;
  icon: typeof Mail;
  value: string;
  onChange: (v: string) => void;
  placeholder?: string;
  autoFocus?: boolean;
  autoComplete?: string;
  /** Mark the field itself when it caused the refusal — a message floating
   *  above the button says WHAT went wrong but never WHERE. */
  invalid?: boolean;
}) => {
  // Password fields get a show/hide toggle. Reveal flips the input to
  // type=text; the eye icon sits on the right and never overlaps the value
  // (input has pr-9 to reserve space).
  const isPassword = type === 'password';
  const [reveal, setReveal] = useState(false);
  const effectiveType = isPassword && reveal ? 'text' : type;
  return (
    <div>
      <label className="mb-1.5 block text-xs font-medium text-muted-foreground">{label}</label>
      <div className="relative">
        <Icon className="absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-muted-foreground" />
        <input
          type={effectiveType}
          value={value}
          onChange={e => onChange(e.target.value)}
          placeholder={placeholder}
          autoFocus={autoFocus}
          autoComplete={autoComplete}
          aria-invalid={invalid}
          className={cn(
            'h-10 w-full rounded-lg border bg-background pl-9 text-sm outline-none',
            // Correct before this change only by accident -- the invalid branch
            // dropped `focus:ring-*` altogether, so nothing competed with the
            // red ring. Routed through the shared constant so that stays true
            // if someone moves the focus styling into the base.
            invalid ? INVALID_FIELD : 'border-input focus:ring-2 focus:ring-ring',
            isPassword ? 'pr-9' : 'pr-3',
          )}
        />
        {isPassword && value.length > 0 && (
          <button
            type="button"
            onClick={() => setReveal(r => !r)}
            className="absolute right-2.5 top-1/2 -translate-y-1/2 rounded p-0.5 text-muted-foreground hover:text-foreground"
            aria-label={reveal ? 'Hide password' : 'Show password'}
            tabIndex={-1}
          >
            {reveal ? <EyeOff className="h-4 w-4" /> : <Eye className="h-4 w-4" />}
          </button>
        )}
      </div>
    </div>
  );
};

/**
 * Email field with real-time SHAPE validation. Shows a green
 * check when valid, a red ring + inline message when the entered value
 * is non-empty but not a plausible address. Domain acceptance is the
 * server's call, not this field's.
 */
const ValidatedEmailField = ({
  label = 'Email', value, onChange, autoFocus, autoComplete, error, valid, placeholder = 'you@company.com',
}: {
  label?: string;
  value: string;
  onChange: (v: string) => void;
  autoFocus?: boolean;
  autoComplete?: string;
  error: string | null;
  valid: boolean;
  placeholder?: string;
}) => {
  const showError = !!error;
  // The label was not ASSOCIATED with the input — no htmlFor, not wrapping it
  // — so a screen reader announced an unnamed edit box, and nothing could
  // find the field by its name. That second consequence is why the test for
  // this form located it by PLACEHOLDER, matching `@pinacca.com`: a vendor's
  // domain hard-coded into the test of a product that is not vendor-specific.
  // When the placeholder was de-branded to `you@company.com` the test broke,
  // and the field had no other handle to grab.
  const inputId = useId();
  return (
    <div>
      <label
        htmlFor={inputId}
        className="mb-1.5 block text-xs font-medium text-muted-foreground"
      >
        {label}
      </label>
      <div className="relative">
        <Mail className={`absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 ${showError ? 'text-destructive' : valid ? 'text-emerald-500' : 'text-muted-foreground'}`} />
        <input
          id={inputId}
          type="email"
          value={value}
          onChange={e => onChange(e.target.value)}
          placeholder={placeholder}
          autoFocus={autoFocus}
          autoComplete={autoComplete}
          className={`h-10 w-full rounded-lg border bg-background pl-9 pr-9 text-sm outline-none transition-colors focus:ring-2 ${
            showError
              ? 'border-destructive/50 focus:ring-destructive/30'
              : valid
                ? 'border-emerald-500/50 focus:ring-emerald-500/30'
                : 'border-input focus:ring-ring'
          }`}
        />
        {valid && !showError && (
          <Check className="absolute right-3 top-1/2 h-4 w-4 -translate-y-1/2 text-emerald-500" />
        )}
      </div>
      <AnimatePresence>
        {showError && (
          <motion.p
            initial={{ opacity: 0, height: 0 }}
            animate={{ opacity: 1, height: 'auto' }}
            exit={{ opacity: 0, height: 0 }}
            className="mt-1 flex items-center gap-1 text-xs text-destructive"
          >
            <AlertCircle className="h-3 w-3 shrink-0" /> {error}
          </motion.p>
        )}
      </AnimatePresence>
    </div>
  );
};

const ErrorBanner = ({ error }: { error: string }) => (
  <AnimatePresence>
    {error && (
      <motion.div
        initial={{ opacity: 0, height: 0 }}
        animate={{ opacity: 1, height: 'auto' }}
        exit={{ opacity: 0, height: 0 }}
        className="flex items-center gap-2 rounded-lg bg-destructive/10 border border-destructive/20 px-3 py-2 text-xs text-destructive"
      >
        <AlertCircle className="h-3.5 w-3.5 shrink-0" />
        {error}
      </motion.div>
    )}
  </AnimatePresence>
);
