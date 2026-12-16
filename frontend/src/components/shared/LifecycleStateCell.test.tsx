/**
 * LifecycleStateCell + the shared stage vocabulary.
 *
 * The Opportunities list used to render stage as flat muted text while the
 * board rendered a coloured pill, so the same deal read differently depending
 * on where you saw it — and a $0-risk detail like a PROVISIONAL win was
 * indistinguishable from a booked one. These pin the shared treatment.
 */
import { describe, it, expect } from 'vitest';
import { render, screen } from '@testing-library/react';

import { LifecycleStateCell } from './LifecycleStateCell';
import {
  STAGE_DOT, STAGE_LABEL, STAGE_LABEL_SHORT, closedStageLabel, isClosedStage,
} from '@/lib/opportunityStages';

describe('LifecycleStateCell', () => {
  it('renders an OPEN state as a coloured dot + label, not a pill', () => {
    const { container } = render(
      <LifecycleStateCell state="developing" label={STAGE_LABEL.developing} dotClass={STAGE_DOT.developing} />,
    );
    expect(screen.getByText('Developing')).toBeInTheDocument();
    // The colour is carried by the dot — that is what makes the stage scannable.
    expect(container.querySelector('.bg-info')).toBeTruthy();
    expect(container.querySelector('.rounded-full.border')).toBeNull();
  });

  it('renders a TERMINAL state as the shared pill so an outcome is unmistakable', () => {
    const { container } = render(
      <LifecycleStateCell state="closed_won" label={STAGE_LABEL.closed_won} terminal />,
    );
    expect(screen.getByText('Closed Won')).toBeInTheDocument();
    expect(container.querySelector('.rounded-full.border')).toBeTruthy();
  });

  it('falls back to the raw state when no label is supplied', () => {
    render(<LifecycleStateCell state="qualifying" />);
    expect(screen.getByText('qualifying')).toBeInTheDocument();
  });
});

describe('opportunity stage vocabulary', () => {
  it('never lets a provisional win read as a booked win (H-8)', () => {
    expect(closedStageLabel('closed_won', true)).toBe('Won (provisional)');
    expect(closedStageLabel('closed_won', false)).toBe('Closed Won');
    expect(closedStageLabel('closed_lost')).toBe('Closed Lost');
  });

  it('knows which stages are closed', () => {
    expect(isClosedStage('closed_won')).toBe(true);
    expect(isClosedStage('closed_lost')).toBe(true);
    expect(isClosedStage('closing')).toBe(false);
  });

  it('gives every governed stage a label, a dot hue and a short form', () => {
    for (const stage of ['qualifying', 'developing', 'proposing', 'closing', 'closed_won', 'closed_lost']) {
      expect(STAGE_LABEL[stage]).toBeTruthy();
      expect(STAGE_DOT[stage]).toBeTruthy();
      expect(STAGE_LABEL_SHORT[stage]).toBeTruthy();
    }
    // The compact form drops "Closed" for funnel headers, keeps the rest.
    expect(STAGE_LABEL_SHORT.closed_won).toBe('Won');
    expect(STAGE_LABEL_SHORT.qualifying).toBe('Qualifying');
  });
});
