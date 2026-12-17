import { describe, it, expect } from 'vitest';
import { render, screen } from '@testing-library/react';
import { StatusBadge } from './StatusBadge';

describe('StatusBadge terminal lead statuses', () => {
  it('renders disqualified with the destructive tone', () => {
    render(<StatusBadge status="disqualified" />);
    expect(screen.getByText('Disqualified').className).toContain('text-destructive');
  });

  it('renders converted with the success tone (regression pin)', () => {
    render(<StatusBadge status="converted" />);
    expect(screen.getByText('Converted').className).toContain('text-success');
  });
});
