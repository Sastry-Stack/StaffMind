declare global {
  interface Window {
    __RUNTIME_ENV__?: Record<string, string>;
  }
}

const runtime = (key: string): string | undefined =>
  typeof window !== 'undefined' ? window.__RUNTIME_ENV__?.[key] : undefined;

export const showDemoCredentials = (): boolean =>
  runtime('SHOW_DEMO_CREDENTIALS') === 'true' ||
  import.meta.env.VITE_SHOW_DEMO_CREDENTIALS === 'true';
