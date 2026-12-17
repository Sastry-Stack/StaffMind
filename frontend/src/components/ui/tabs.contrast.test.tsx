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
    expect(TABS).toMatch(/absolute inset-0 rounded-\[inherit\] bg-primary/);
    expect(TABS).not.toMatch(/absolute inset-0 rounded-sm bg-primary/);
  });
});

describe('no page recolours the active tab from outside', () => {
  it('the component still owns the active text colour', () => {
    expect(TABS).toMatch(/data-\[state=active\]:text-primary-foreground/);
  });

  it('Settings styles only the INACTIVE pill, never the active fill or label', () => {
    const active = SETTINGS.match(/\[&>button\[data-state=active\]\]:[\w-]+/g) ?? [];
    expect(active).toEqual(['[&>button[data-state=active]]:border-primary']);
  });

  it('no OTHER page sets an active-tab background or text colour either', () => {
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
  it('TabsCount names an active-state colour for its fill AND its text', () => {
    expect(TABS).toMatch(/group-data-\[state=active\]:bg-primary-foreground/);
    expect(TABS).toMatch(/group-data-\[state=active\]:text-primary-foreground/);
  });

  it('the trigger is a `group`, or no child could react to the active state', () => {
    expect(TABS).toMatch(/"group relative inline-flex/);
  });

  it('no page hand-rolls its own count pill inside a tab', () => {
    const pages = path.resolve(__dirname, '../../');
    const offenders: string[] = [];
    const walk = (dir: string) => {
      for (const e of fs.readdirSync(dir, { withFileTypes: true })) {
        const full = path.join(dir, e.name);
        if (e.isDirectory()) {
          if (e.name !== 'node_modules' && e.name !== 'ui') walk(full);
        } else if (e.name.endsWith('.tsx') && !e.name.includes('.test.')) {
          const src = strip(fs.readFileSync(full, 'utf8'));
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
