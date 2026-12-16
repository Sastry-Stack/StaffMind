import { Component, type ErrorInfo, type ReactNode } from 'react';
import { AlertTriangle } from 'lucide-react';

/**
 * Route-level error boundary. Without one, a single page's render error
 * propagates to the root and blanks the ENTIRE app (you lose the nav and can't
 * recover) — which is exactly how a missing import on one Agent Ops page took
 * down everything. This contains a page crash to the content area: the sidebar
 * + header shell stay usable, and the user can retry or navigate away.
 *
 * `resetKey` (the route path) clears the error on navigation, so leaving the
 * broken page recovers automatically.
 */
interface Props {
  children: ReactNode;
  resetKey?: string;
}
interface State {
  error: Error | null;
}

export class RouteErrorBoundary extends Component<Props, State> {
  state: State = { error: null };

  static getDerivedStateFromError(error: Error): State {
    return { error };
  }

  componentDidUpdate(prev: Props) {
    // Recover when the route changes (navigating away from the broken page).
    if (prev.resetKey !== this.props.resetKey && this.state.error) {
      this.setState({ error: null });
    }
  }

  componentDidCatch(error: Error, info: ErrorInfo) {
    // Surface it for debugging; the boundary already keeps the app alive.
    console.error('Route render error:', error, info.componentStack);
  }

  render() {
    if (this.state.error) {
      return (
        <div className="flex min-h-[60vh] items-center justify-center p-6">
          <div className="max-w-md rounded-xl border border-border bg-card p-6 text-center shadow-sm">
            <div className="mx-auto mb-3 flex h-10 w-10 items-center justify-center rounded-lg bg-destructive/10 text-destructive">
              <AlertTriangle className="h-5 w-5" />
            </div>
            <h2 className="text-sm font-semibold">This page hit an error</h2>
            <p className="mt-1 text-xs text-muted-foreground">
              The rest of the app is unaffected — use the navigation to continue, or reload to try again.
            </p>
            <pre className="mt-3 max-h-32 overflow-auto whitespace-pre-wrap rounded-lg bg-muted/50 p-2 text-left text-[11px] text-muted-foreground">
              {this.state.error.message}
            </pre>
            <button
              onClick={() => window.location.reload()}
              className="mt-4 rounded-lg bg-primary px-3 py-1.5 text-xs font-medium text-primary-foreground transition-opacity hover:opacity-90"
            >
              Reload
            </button>
          </div>
        </div>
      );
    }
    return this.props.children;
  }
}

export default RouteErrorBoundary;
