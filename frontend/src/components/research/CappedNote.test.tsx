import { describe, expect, it } from 'vitest';
import { render, screen } from '@testing-library/react';

import { CappedNote } from './CappedNote';

describe('CappedNote', () => {
  it('says the cap is reached in the service\'s own words', () => {
    render(<CappedNote capped={{ scope: 'subject', message: "This month's research cap for this company is reached; it is researched again next month." }} />);
    expect(screen.getByRole('status')).toHaveTextContent("This month's research cap for this company is reached");
  });
});
