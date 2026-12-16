/**
 * ProductTour — the spotlight walkthrough engine + its provider.
 *
 * WHY NOT a shadcn Dialog (005 §10 wants overlays to be Dialog/Sheet): a tour's
 * entire job is to point at LIVE page chrome. A Dialog traps focus and renders
 * its own content above an opaque scrim, so the thing being explained would be
 * unreachable and invisible. This is the documented exception — a scrim with a
 * cut-out plus a card anchored to the target — and it stays the ONE tour
 * implementation in the app (rule 12) rather than a per-page variant.
 *
 * Behaviour that matters:
 *  • Steps whose target is absent are SKIPPED, never shown pointing at nothing
 *    (role-gating and empty states legitimately remove targets).
 *  • If nothing resolves, the tour reports that honestly instead of opening an
 *    empty overlay.
 *  • Esc / Skip end it; ← → and Enter navigate; the card takes focus so
 *    keyboard users are not stranded behind the scrim.
 *  • Completing or skipping marks the tour seen (localStorage, the `staffmind.*`
 *    convention from Day0Checklist), so the first-run tour never nags.
 */
import {
  createContext, useCallback, useContext, useEffect, useLayoutEffect,
  useMemo, useRef, useState,
} from 'react';
import { createPortal } from 'react-dom';
import { useLocation, useNavigate } from 'react-router-dom';
import { ArrowLeft, ArrowRight, X } from 'lucide-react';

import { seenKey, resolveSteps, type Tour, type TourStep } from './tourSteps';

const selectorFor = (target: string) => `[data-tour="${CSS.escape(target)}"]`;
const targetExists = (target: string) => !!document.querySelector(selectorFor(target));

type Ctx = {
  /** Start a tour. Returns false when nothing in it is on screen. */
  start: (tour: Tour) => boolean;
  /** Start it only if this user has never seen it. */
  startOnce: (tour: Tour) => void;
  active: string | null;
};

const TourContext = createContext<Ctx | null>(null);

export const useProductTour = (): Ctx => {
  const ctx = useContext(TourContext);
  if (!ctx) throw new Error('useProductTour must be used inside <ProductTourProvider>');
  return ctx;
};

const hasSeen = (id: string) => {
  try { return localStorage.getItem(seenKey(id)) === '1'; } catch { return false; }
};
const markSeen = (id: string) => {
  try { localStorage.setItem(seenKey(id), '1'); } catch { /* private mode — tour just repeats */ }
};

const CARD_W = 340;
const GAP = 12;

type Rect = { top: number; left: number; width: number; height: number };

/** Where to put the card so it stays on screen next to the target. */
function placeCard(
  rect: Rect, placement: TourStep['placement'], vw: number, vh: number,
): { top: number; left: number } {
  const wantBelow = placement !== 'top';
  const roomBelow = vh - (rect.top + rect.height);
  const below = wantBelow ? roomBelow > 200 : roomBelow > vh; // force above when 'top'
  let top = below ? rect.top + rect.height + GAP : rect.top - GAP - 200;
  let left = rect.left;

  if (placement === 'right') { left = rect.left + rect.width + GAP; top = rect.top; }
  if (placement === 'left') { left = rect.left - CARD_W - GAP; top = rect.top; }

  // Clamp inside the viewport — a card half off-screen explains nothing.
  left = Math.max(GAP, Math.min(left, vw - CARD_W - GAP));
  top = Math.max(GAP, Math.min(top, vh - 220));
  return { top, left };
}

export function ProductTourProvider({ children }: { children: React.ReactNode }) {
  const [tour, setTour] = useState<Tour | null>(null);
  const [steps, setSteps] = useState<TourStep[]>([]);
  const [i, setI] = useState(0);
  const [rect, setRect] = useState<Rect | null>(null);
  // True while a cross-page step's target has not mounted yet — the card is
  // held back so it can never point at the wrong element mid-navigation.
  const [waiting, setWaiting] = useState(false);
  const cardRef = useRef<HTMLDivElement>(null);
  const navigate = useNavigate();
  const location = useLocation();
  // `next` is defined below but the wait-timeout needs it; a ref keeps the
  // effect from depending on a not-yet-declared callback.
  const skipRef = useRef<() => void>(() => {});

  const end = useCallback(() => {
    setTour((t) => {
      // Skipping marks it seen too: a user who dismissed the tour does not want
      // it reappearing on every login.
      if (t) markSeen(t.id);
      return null;
    });
    setSteps([]);
    setI(0);
    setRect(null);
    setWaiting(false);
  }, []);

  const start = useCallback((t: Tour): boolean => {
    const usable = resolveSteps(t.steps, targetExists);
    if (usable.length === 0) return false;
    setTour(t);
    setSteps(usable);
    setI(0);
    return true;
  }, []);

  const startOnce = useCallback((t: Tour) => {
    if (hasSeen(t.id)) return;
    start(t);
  }, [start]);

  const step = tour ? steps[i] : undefined;

  // A step may live on another page. Navigate first; the wait-for-target effect
  // below then holds the step until that page has actually rendered.
  useEffect(() => {
    if (step?.route && location.pathname !== step.route) navigate(step.route);
  }, [step, location.pathname, navigate]);

  // Wait for the step's target to exist, then stop waiting. A target that never
  // arrives (page still loading, element role-gated away) auto-advances rather
  // than leaving the user stuck on a blank spotlight.
  useEffect(() => {
    if (!step) return;
    if (targetExists(step.target)) { setWaiting(false); return; }
    setWaiting(true);
    let tries = 0;
    const id = window.setInterval(() => {
      tries += 1;
      if (targetExists(step.target)) { setWaiting(false); window.clearInterval(id); }
      else if (tries > 40) { window.clearInterval(id); setWaiting(false); skipRef.current(); }
    }, 100);
    return () => window.clearInterval(id);
  }, [step]);

  // Measure the target (and follow it on scroll/resize).
  useLayoutEffect(() => {
    if (!step || waiting) return;
    const measure = () => {
      const el = document.querySelector(selectorFor(step.target));
      if (!el) { setRect(null); return; }
      const r = el.getBoundingClientRect();
      setRect({ top: r.top, left: r.left, width: r.width, height: r.height });
    };
    measure();
    const el = document.querySelector(selectorFor(step.target));
    // Optional enhancement — guarded because it is absent in jsdom and in
    // older embedded webviews, and a missing scroll must never break the tour.
    el?.scrollIntoView?.({ block: 'center', behavior: 'smooth' });
    window.addEventListener('resize', measure);
    window.addEventListener('scroll', measure, true);
    return () => {
      window.removeEventListener('resize', measure);
      window.removeEventListener('scroll', measure, true);
    };
  }, [step, waiting]);

  useEffect(() => { if (step) cardRef.current?.focus(); }, [step, i]);

  const next = useCallback(() => {
    setI((n) => {
      if (n + 1 >= steps.length) { end(); return n; }
      return n + 1;
    });
  }, [steps.length, end]);
  const back = useCallback(() => setI((n) => Math.max(0, n - 1)), []);
  skipRef.current = next;

  useEffect(() => {
    if (!step) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') { e.stopPropagation(); end(); }
      else if (e.key === 'ArrowRight' || e.key === 'Enter') next();
      else if (e.key === 'ArrowLeft') back();
    };
    window.addEventListener('keydown', onKey, true);
    return () => window.removeEventListener('keydown', onKey, true);
  }, [step, next, back, end]);

  const ctx = useMemo<Ctx>(
    () => ({ start, startOnce, active: tour?.id ?? null }),
    [start, startOnce, tour],
  );

  const card = step && !waiting ? (() => {
    const vw = window.innerWidth;
    const vh = window.innerHeight;
    const r = rect ?? { top: vh / 2 - 100, left: vw / 2 - CARD_W / 2, width: 0, height: 0 };
    const pos = placeCard(r, step.placement, vw, vh);
    return (
      <>
        {/* Scrim + cut-out. Four panels rather than one box-shadow so the
            highlighted element stays fully interactive and un-dimmed. */}
        <div className="pointer-events-none fixed inset-0 z-[95]" data-testid="tour-scrim">
          <div className="absolute inset-x-0 top-0 bg-black/55" style={{ height: Math.max(0, r.top) }} />
          <div className="absolute inset-x-0 bg-black/55" style={{ top: r.top + r.height, bottom: 0 }} />
          <div className="absolute bg-black/55" style={{ top: r.top, height: r.height, left: 0, width: Math.max(0, r.left) }} />
          <div className="absolute bg-black/55" style={{ top: r.top, height: r.height, left: r.left + r.width, right: 0 }} />
          <div
            className="absolute rounded-lg ring-2 ring-primary ring-offset-2 ring-offset-transparent"
            style={{ top: r.top, left: r.left, width: r.width, height: r.height }}
          />
        </div>

        <div
          ref={cardRef}
          tabIndex={-1}
          role="dialog"
          aria-modal="false"
          aria-label={`${tour!.label} — step ${i + 1} of ${steps.length}`}
          data-testid="tour-card"
          className="surface-overlay fixed z-[96] rounded-xl p-4 outline-none"
          style={{ top: pos.top, left: pos.left, width: CARD_W }}
        >
          <div className="mb-1 flex items-start justify-between gap-2">
            <p className="text-xs font-semibold uppercase tracking-wide text-primary">
              {tour!.label}
            </p>
            <button
              onClick={end}
              aria-label="End tour"
              className="rounded-md p-1 text-muted-foreground hover:bg-accent hover:text-foreground"
            >
              <X className="h-4 w-4" />
            </button>
          </div>
          <h3 className="text-sm font-semibold">{step.title}</h3>
          <p className="mt-1 text-xs leading-relaxed text-muted-foreground">{step.body}</p>
          <div className="mt-3 flex items-center justify-between gap-2">
            <span className="text-xs tabular-nums text-muted-foreground">
              {i + 1} / {steps.length}
            </span>
            <div className="flex items-center gap-1.5">
              {i > 0 && (
                <button
                  onClick={back}
                  className="inline-flex items-center gap-1 rounded-md border border-border px-2 py-1 text-xs hover:bg-accent"
                >
                  <ArrowLeft className="h-3 w-3" /> Back
                </button>
              )}
              <button
                onClick={end}
                className="rounded-md px-2 py-1 text-xs text-muted-foreground hover:bg-accent"
              >
                Skip
              </button>
              <button
                onClick={next}
                className="inline-flex items-center gap-1 rounded-md bg-primary px-2.5 py-1 text-xs font-medium text-primary-foreground hover:bg-primary/90"
              >
                {i + 1 === steps.length ? 'Done' : <>Next <ArrowRight className="h-3 w-3" /></>}
              </button>
            </div>
          </div>
        </div>
      </>
    );
  })() : null;

  return (
    <TourContext.Provider value={ctx}>
      {children}
      {card && createPortal(card, document.body)}
    </TourContext.Provider>
  );
}
