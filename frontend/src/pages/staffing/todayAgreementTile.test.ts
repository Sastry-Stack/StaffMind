/**
 * The Today "With agreement" card opens the SAME list it counts.
 *
 * It used to open `/accounts?agreement=msa_active` — the stored status only —
 * which kept MSAs past their end date, so the card said 1 and its click showed
 * 2 (2026-12-03). It now opens the Accounts page's own "agreement" view
 * (`has_agreement`, expired excluded), the rule the count uses.
 * Server half: test_the_agreement_card_counts_what_its_click_opens.
 */
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';

import { describe, expect, it } from 'vitest';

const today = readFileSync(resolve(__dirname, 'StaffingToday.tsx'), 'utf8');

describe('Today agreement card', () => {
  it('opens the agreement view, not the raw status filter', () => {
    expect(today).toMatch(/tile\('\/accounts\?drill=agreement'\)/);
    expect(today).not.toMatch(/agreement=msa_active/);
  });
});
