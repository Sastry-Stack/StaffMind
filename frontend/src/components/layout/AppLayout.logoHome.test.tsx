import { describe, it, expect } from 'vitest';
import { readFileSync } from 'node:fs';
import { join } from 'node:path';

const SRC = readFileSync(join(process.cwd(), 'src/components/layout/AppLayout.tsx'), 'utf8');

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
    expect(block).not.toMatch(/\bdisabled\b/);
  });

  it('carries an accessible name naming the destination', () => {
    expect(logoLink()).toMatch(/aria-label=\{?[`"][^`"]*Today[^`"]*[`"]\}?/i);
  });

  it('shows the product name as text inside the one link, with no logo image', () => {
    const block = logoLink();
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
    expect(block).not.toMatch(/<AnimatePresence[\s>]/);
    expect(block).not.toContain('{!collapsed && (');
    expect(block).toMatch(/max-w-0 opacity-0/);
    expect(block).toMatch(/opacity-100/);
  });

  it('transitions max-width, not width — there is nothing to measure', () => {
    const block = logoLink();
    expect(block).toMatch(/transition-\[max-width,opacity\]/);
    expect(block).not.toMatch(/width: 'auto'/);
  });

  it('hides the clipped wordmark from assistive tech while collapsed', () => {
    expect(logoLink()).toContain('aria-hidden={collapsed}');
  });
});
