/**
 * Tabs — the active tab must stay READABLE.
 *
 * The active fill is an absolutely-positioned overlay inside the trigger, so the
 * highlight can slide between tabs (org request 2026-08-25). That design has one
 * sharp edge, and it drew blood on 2026-08-27:
 *
 *   A caller cannot restyle the active state from the OUTSIDE. An override on
 *   the button reaches the label (which inherits `color`) but NOT the fill
 *   (which is a child painted over the button's own background). Settings set
 *   `bg-background` + `text-primary` on the active button; the background was
 *   silently dead and the text colour landed on the label, so the label was
 *   brand-purple on the brand-purple fill — contrast ratio 1.0, an apparently
 *   EMPTY blue pill.
 *
 * jsdom computes no cascade worth trusting for that, so these assert the two
 * source-level facts that made it possible. They are cheap and they fail loudly
 * the next time someone reaches past the component's API to recolour a tab.
 */
import { describe, it, expect } from 'vitest';
import fs from 'node:fs';
import path from 'node:path';

const read = (p: string) => fs.readFileSync(path.resolve(__dirname, p), 'utf8');
const strip = (s: string) =>
  s.replace(/\/\*[\s\S]*?\*\//g, '').replace(/^\s*\/\/.*$/gm, '').replace(/\{\/\*[\s\S]*?\*\/\}/g, '');

const TABS = strip(read('./tabs.tsx'));
const SETTINGS = strip(read('../../pages/Settings.tsx'));

describe('the active fill takes the shape of the trigger', () => {
  it('inherits its radius rather than hardcoding one', () => {
    // A fixed radius painted an 8px rectangle inside Settings' 9999px pill, so
    // the fill's corners protruded past the border. Inheriting means the fill
    // fits whatever shape a caller gives the trigger.
    expect(TABS).toMatch(/absolute inset-0 rounded-\[inherit\] bg-primary/);
    expect(TABS).not.toMatch(/absolute inset-0 rounded-sm bg-primary/);
  });
});

describe('no page recolours the active tab from outside', () => {
  it('the component still owns the active text colour', () => {
    // If this ever stops being true, the label colour has moved somewhere a
    // caller can fight it.
    expect(TABS).toMatch(/data-\[state=active\]:text-primary-foreground/);
  });

  it('Settings styles only the INACTIVE pill, never the active fill or label', () => {
    const active = SETTINGS.match(/\[&>button\[data-state=active\]\]:[\w-]+/g) ?? [];
    // A background is dead here (the overlay covers it) and a text colour is
    // actively harmful (it lands on the label but not the fill). Only the
    // border, which sits outside the overlay, is safe to set.
    expect(active).toEqual(['[&>button[data-state=active]]:border-primary']);
  });

  it('no OTHER page sets an active-tab background or text colour either', () => {
    // The bug was contained to Settings because it was the only strip
    // overriding the active state. Keep it that way: this is the sweep.
    const pages = path.resolve(__dirname, '../../');
    const offenders: string[] = [];
    const walk = (dir: string) => {
      for (const e of fs.readdirSync(dir, { withFileTypes: true })) {
        const full = path.join(dir, e.name);
        if (e.isDirectory()) {
          if (e.name !== 'node_modules' && e.name !== 'ui') walk(full);
        } else if (e.name.endsWith('.tsx') && !e.name.includes('.test.')) {
          const src = strip(fs.readFileSync(full, 'utf8'));
          for (const m of src.match(/\[&>button\[data-state=active\]\]:[\w-]+/g) ?? []) {
            if (/:(bg|text)-/.test(m)) offenders.push(`${path.relative(pages, full)} → ${m}`);
          }
        }
      }
    };
    walk(pages);
    expect(offenders).toEqual([]);
  });
});

describe('a count inside a tab stays legible on BOTH backgrounds', () => {
  /**
   * Reported 2026-12-09, from the Deleted records strip: the active tab showed
   * an all-but-blank pill where its count should be.
   *
   * Same root cause as the bug above, one level down. The active tab is a solid
   * brand fill with white text, so a badge that INHERITS colour renders white
   * on `bg-muted` (near-white on near-white), and `<Badge variant="default">`
   * is `bg-primary` on `bg-primary` — each disappears exactly when its tab is
   * the one being looked at. `TabsCount` states both states instead.
   */
  it('TabsCount names an active-state colour for its fill AND its text', () => {
    expect(TABS).toMatch(/group-data-\[state=active\]:bg-primary-foreground/);
    expect(TABS).toMatch(/group-data-\[state=active\]:text-primary-foreground/);
  });

  it('the trigger is a `group`, or no child could react to the active state', () => {
    // Without this, every `group-data-[state=active]:` class above is dead.
    expect(TABS).toMatch(/"group relative inline-flex/);
  });

  it('no page hand-rolls its own count pill inside a tab', () => {
    // The sweep. Two call sites each grew their own version and each got the
    // active state wrong in a different way; there is one component now.
    const pages = path.resolve(__dirname, '../../');
    const offenders: string[] = [];
    const walk = (dir: string) => {
      for (const e of fs.readdirSync(dir, { withFileTypes: true })) {
        const full = path.join(dir, e.name);
        if (e.isDirectory()) {
          if (e.name !== 'node_modules' && e.name !== 'ui') walk(full);
        } else if (e.name.endsWith('.tsx') && !e.name.includes('.test.')) {
          const src = strip(fs.readFileSync(full, 'utf8'));
          // Each <TabsTrigger>…</TabsTrigger> body, checked for a <Badge> or a
          // hand-built pill. Non-greedy so adjacent triggers stay separate.
          for (const m of src.match(/<TabsTrigger[\s\S]*?<\/TabsTrigger>/g) ?? []) {
            if (/<Badge/.test(m) || /rounded-full bg-/.test(m)) {
              offenders.push(path.relative(pages, full));
            }
          }
        }
      }
    };
    walk(pages);
    expect(offenders).toEqual([]);
  });
});
