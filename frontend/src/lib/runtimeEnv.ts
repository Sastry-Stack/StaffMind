/**
 * Runtime env flags for the SPA.
 *
 * Values are injected at CONTAINER START into `/env-config.js`
 * (`window.__RUNTIME_ENV__`) by `docker/frontend/40-runtime-env.sh`, so a
 * deploy-time env var can flip behaviour WITHOUT rebuilding the bundle. Falls
 * back to the build-time Vite value (`import.meta.env.VITE_*`) for `npm run dev`
 * where no `env-config.js` is served. A flag is ON if EITHER source says
 * 'true' — opt-in, defaults OFF in both.
 */
declare global {
  interface Window {
    __RUNTIME_ENV__?: Record<string, string>;
  }
}

const runtime = (key: string): string | undefined =>
  typeof window !== 'undefined' ? window.__RUNTIME_ENV__?.[key] : undefined;

/**
 * Show the demo-credentials panel / login pre-fill. Opt-in via a RUNTIME env
 * var (`SHOW_DEMO_CREDENTIALS=true` on the frontend container) OR the build arg
 * (`VITE_SHOW_DEMO_CREDENTIALS=true`). Fails closed — hidden unless explicitly
 * enabled, so it never ships to prod by accident.
 */
export const showDemoCredentials = (): boolean =>
  runtime('SHOW_DEMO_CREDENTIALS') === 'true' ||
  import.meta.env.VITE_SHOW_DEMO_CREDENTIALS === 'true';
