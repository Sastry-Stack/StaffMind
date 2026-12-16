/**
 * The sidebar logo is a HOME LINK, and the rail has its own toggle.
 *
 * UAT 2026-08-25: "Clicking the application logo should redirect the user to
 * the Home/Dashboard page from anywhere within the application."
 *
 * Both halves of that UAT came from ONE defect: the logo slot was overloaded as
 * the sidebar's expand control, so it could never be a link. When expanded it
 * was a `disabled` button that did nothing; when collapsed it was the only way
 * to re-open the rail. These pin the shape that fixed it, because it is the
 * kind of thing a later "tidy the header" pass would happily undo:
 *
 *   1. the logo is a real <a href="/today"> in BOTH rail states,
 *   2. the wordmark is inside that link (clicking the words is not a miss),
 *   3. the toggle is a SEPARATE control that still exists when collapsed,
 *   4. the wordmark is never conditionally unmounted — it is always in the DOM
 *      and hidden with CSS, which is what removed the reveal lag on expand
 *      (a remount + Framer's `width: 0 -> auto` measure pass left the node
 *      absent from the DOM for ~60-90ms, so it popped in instead of fading).
 *
 * Asserted against the SOURCE rather than a render: AppLayout pulls in the
 * router, auth, tour, command palette, notifications and a dozen menus, so a
 * mount here would test the harness more than the header. The contract at risk
 * is structural, and these read it directly.
 */
import { describe, it, expect } from 'vitest';
import { readFileSync } from 'node:fs';
import { join } from 'node:path';

const SRC = readFileSync(join(process.cwd(), 'src/components/layout/AppLayout.tsx'), 'utf8');

/** The logo block: from the home Link's opening tag to its closing tag.
 *  Whitespace-tolerant on purpose — this file is CRLF on Windows checkouts and
 *  LF in CI, and a formatter may reflow the attributes at any time. The
 *  contract under test is the SHAPE, never the indentation. */
const logoLink = (): string => {
  const start = SRC.search(/<Link\s+to="\/today"/);
  expect(start, 'the sidebar logo must be a <Link to="/today">').toBeGreaterThan(-1);
  const end = SRC.indexOf('</Link>', start);
  expect(end).toBeGreaterThan(start);
  return SRC.slice(start, end);
};

describe('sidebar logo → Home', () => {
  it('is a link to /today, not a button', () => {
    const block = logoLink();
    expect(block).toContain('to="/today"');
    // The old shape. A `disabled` logo is the bug this UAT reported.
    expect(block).not.toMatch(/\bdisabled\b/);
  });

  it('carries an accessible name naming the destination', () => {
    // Tolerant of BOTH a string literal and a template literal: the brand half
    // of this label comes from `lib/brand` since the 2026-09 rebrand, so the
    // attribute is now `aria-label={`${BRAND_NAME} — go to Today`}`. What the
    // UAT actually asked for is that the name says where the link GOES, and
    // that survives either syntax.
    expect(logoLink()).toMatch(/aria-label=\{?[`"][^`"]*Today[^`"]*[`"]\}?/i);
  });

  it('shows the product name as text inside the one link, with no logo image', () => {
    const block = logoLink();
    // Logos were removed in the StaffMind rebrand: the link carries the name as text.
    expect(block).toContain('{BRAND_NAME}');
    expect(block).not.toMatch(/<img/);
  });

  it('closes the mobile drawer on click, so it cannot cover the page it opened', () => {
    expect(logoLink()).toContain('setMobileOpen(false)');
  });

  it('never routes the logo to the capability-frozen legacy dashboard', () => {
    expect(logoLink()).not.toContain('/dashboard');
  });
});

describe('sidebar toggle is its own control', () => {
  it('exists as a dedicated button', () => {
    expect(SRC).toContain('data-testid="sidebar-toggle"');
  });

  it('toggles BOTH ways from one control, so a collapsed rail can reopen', () => {
    // The defect: collapsed had no toggle at all — the logo absorbed the job.
    expect(SRC).toMatch(/setCollapsed\(\(c\) => !c\)/);
    expect(SRC).toMatch(/collapsed \? 'Expand sidebar' : 'Collapse sidebar'/);
  });

  it('shows the direction it will move in', () => {
    expect(SRC).toMatch(/collapsed \? <ChevronRight[\s\S]{0,120}<ChevronLeft/);
  });

  it('stays desktop-only, since mobile uses the drawer + overlay', () => {
    const btn = SRC.slice(SRC.indexOf('data-testid="sidebar-toggle"'));
    expect(btn.slice(0, 700)).toMatch(/\blg:flex\b/);
    expect(btn.slice(0, 700)).toMatch(/\bhidden\b/);
  });
});

describe('wordmark reveal has no mount delay', () => {
  it('is always rendered and hidden with CSS, never conditionally mounted', () => {
    const block = logoLink();
    // A remount is what produced the reported "slight lag to load the logo".
    // Match the JSX TAG, not the bare word — the comment in that block names
    // AnimatePresence to explain why it is deliberately absent.
    expect(block).not.toMatch(/<AnimatePresence[\s>]/);
    expect(block).not.toContain('{!collapsed && (');
    expect(block).toMatch(/max-w-0 opacity-0/);
    expect(block).toMatch(/opacity-100/);
  });

  it('transitions max-width, not width — there is nothing to measure', () => {
    // `width: 0 -> 'auto'` is the specific thing that cost a measure pass.
    const block = logoLink();
    expect(block).toMatch(/transition-\[max-width,opacity\]/);
    expect(block).not.toMatch(/width: 'auto'/);
  });

  it('hides the clipped wordmark from assistive tech while collapsed', () => {
    expect(logoLink()).toContain('aria-hidden={collapsed}');
  });
});
