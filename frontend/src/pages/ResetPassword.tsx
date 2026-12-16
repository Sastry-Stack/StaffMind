/**
 * Standalone password-reset page.
 *
 * Lives at /reset-password and is the landing page for the link emailed by
 * POST /auth/forgot-password. The token is in the query string; this page
 * collects a new password and POSTs to /auth/reset-password, then redirects
 * to / so the user can sign in with the new credentials.
 *
 * Not gated by ProtectedRoute — the whole point is that the user can't
 * authenticate yet. Token validity is enforced server-side.
 */

import { useEffect, useState } from 'react';
import { useNavigate, useSearchParams } from 'react-router-dom';
import { motion } from 'framer-motion';
import { Lock, AlertCircle, CheckCircle2 } from 'lucide-react';
import { Auth } from '../lib/api/endpoints';
import { Button } from '../components/ui/button';
import { BRAND_NAME } from '@/lib/brand';

const ResetPassword = () => {
  const [params] = useSearchParams();
  const navigate = useNavigate();
  const token = params.get('token') ?? '';

  const [pw, setPw] = useState('');
  const [confirm, setConfirm] = useState('');
  const [error, setError] = useState('');
  const [done, setDone] = useState(false);
  const [loading, setLoading] = useState(false);

  // If the user lands here without a token in the URL, send them back to /
  // — there's nothing useful this page can do otherwise.
  useEffect(() => {
    if (!token) {
      const t = setTimeout(() => navigate('/', { replace: true }), 1200);
      return () => clearTimeout(t);
    }
  }, [token, navigate]);

  // Mirror server-side rules so the user gets immediate feedback.
  const validate = (): string | null => {
    if (pw.length < 12) return 'Password must be at least 12 characters.';
    if (!/[A-Za-z]/.test(pw) || !/\d/.test(pw) || !/[!@#$%^&*()_+\-=\[\]{};:'",.<>/?\\|`~]/.test(pw))
      return 'Password must include letters, digits, and at least one special character.';
    if (pw !== confirm) return 'Passwords do not match.';
    return null;
  };

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError('');
    const bad = validate();
    if (bad) { setError(bad); return; }
    setLoading(true);
    try {
      await Auth.resetPassword({ token, new_password: pw, confirm_password: confirm });
      setDone(true);
      // Linger long enough for the user to read the success banner, then
      // bounce to the landing page so they can sign in fresh.
      setTimeout(() => navigate('/', { replace: true }), 2500);
    } catch (err) {
      const e = err as { response?: { data?: { error?: { message?: string } } }; message?: string };
      setError(e?.response?.data?.error?.message ?? e?.message ?? 'Reset failed. Please request a new link.');
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="min-h-screen flex items-center justify-center bg-background p-4">
      <motion.div
        initial={{ opacity: 0, scale: 0.95, y: 20 }}
        animate={{ opacity: 1, scale: 1, y: 0 }}
        transition={{ type: 'spring', damping: 25, stiffness: 300 }}
        className="w-full max-w-sm rounded-2xl border border-border bg-card p-8 shadow-2xl"
      >
        <div className="flex items-center gap-2 mb-6">
          <span className="text-lg font-bold tracking-tight">{BRAND_NAME}</span>
        </div>

        {!token ? (
          <p className="text-sm text-muted-foreground">
            No token in URL — redirecting to sign in…
          </p>
        ) : done ? (
          <div className="flex flex-col items-center gap-3 py-4 text-center">
            <CheckCircle2 className="h-10 w-10 text-emerald-500" />
            <h2 className="text-lg font-semibold">Password updated</h2>
            <p className="text-sm text-muted-foreground">
              You may now sign in with your new password. Redirecting…
            </p>
          </div>
        ) : (
          <>
            <h2 className="text-xl font-bold mb-1">Set a new password</h2>
            <p className="text-sm text-muted-foreground mb-5">
              Choose a strong password. You'll be signed back in once it's saved.
            </p>
            <form onSubmit={submit} className="space-y-4">
              <PwInput label="New password" value={pw} onChange={setPw} autoFocus />
              <PwInput label="Confirm new password" value={confirm} onChange={setConfirm} />
              {error && (
                <div className="flex items-center gap-2 rounded-lg bg-destructive/10 border border-destructive/20 px-3 py-2 text-xs text-destructive">
                  <AlertCircle className="h-3.5 w-3.5 shrink-0" />
                  {error}
                </div>
              )}
              <Button
                type="submit"
                disabled={loading || !pw || !confirm}
                className="w-full"
              >
                {loading ? 'Saving…' : 'Update password'}
              </Button>
            </form>
          </>
        )}
      </motion.div>
    </div>
  );
};

const PwInput = ({
  label, value, onChange, autoFocus,
}: {
  label: string; value: string; onChange: (v: string) => void; autoFocus?: boolean;
}) => (
  <div>
    <label className="mb-1.5 block text-xs font-medium text-muted-foreground">{label}</label>
    <div className="relative">
      <Lock className="absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-muted-foreground" />
      <input
        type="password"
        value={value}
        autoFocus={autoFocus}
        onChange={e => onChange(e.target.value)}
        className="h-10 w-full rounded-lg border border-input bg-background pl-9 pr-3 text-sm outline-none focus:ring-2 focus:ring-ring"
      />
    </div>
  </div>
);

export default ResetPassword;
