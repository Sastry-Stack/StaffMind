import { useEffect, useRef, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { AlertCircle } from 'lucide-react';
import { useAuth } from '@/contexts/AuthContext';

// Destination of the Entra SSO redirect (src/routers/auth.py::sso_callback).
// The access token rides the URL FRAGMENT, never a query param — fragments
// never reach the server, request logs, or a Referer header; only this
// client-side effect ever reads it, and it's stripped from the URL bar the
// moment it's captured, whether or not a token was actually found.
const SsoComplete = () => {
  const { completeSso } = useAuth();
  const navigate = useNavigate();
  const [error, setError] = useState<string | null>(null);
  const ran = useRef(false);

  useEffect(() => {
    if (ran.current) return; // a token is single-use — guard StrictMode's double-invoke
    ran.current = true;

    const match = /token=([^&]+)/.exec(window.location.hash);
    const token = match ? decodeURIComponent(match[1]) : null;
    window.history.replaceState(null, '', window.location.pathname);

    if (!token) {
      setError('No sign-in token was returned. Please try again.');
      return;
    }
    (async () => {
      const ok = await completeSso(token);
      if (ok) navigate('/today', { replace: true });
      else setError('Microsoft sign-in succeeded but the session could not be started. Please try again.');
    })();
  }, [completeSso, navigate]);

  return (
    <div className="flex h-screen w-screen items-center justify-center bg-background">
      <div className="flex flex-col items-center gap-3 text-center text-muted-foreground">
        {error ? (
          <>
            <AlertCircle className="h-8 w-8 text-destructive" />
            <p className="max-w-sm text-sm">{error}</p>
            <a href="/" className="text-sm font-medium text-primary hover:underline">Back to sign in</a>
          </>
        ) : (
          <>
            <div className="h-8 w-8 animate-spin rounded-full border-2 border-primary border-t-transparent" />
            <span className="text-sm">Completing sign-in…</span>
          </>
        )}
      </div>
    </div>
  );
};

export default SsoComplete;
