/**
 * The ONE opportunity-stage display vocabulary (CLAUDE.md rule 12).
 *
 * Four separate copies of `STAGE_LABEL` had grown — Opportunities.tsx (board),
 * OpportunitiesGrid (list), OppNeedsAttentionPanel, OpportunityPipeline — and
 * the list rendered stage as flat muted text while the board rendered a
 * coloured pill, so the same deal looked like a different thing depending on
 * where you saw it. Labels, hues and the open/closed test live here now.
 *
 * The hues are the ones the board already established, so a colour means the
 * same stage everywhere: qualifying=primary, developing=info, proposing=warning,
 * closing=success, won=green, lost=destructive.
 */

/** RD §C — the governed 4-stage machine plus the two closed states. */
export const STAGE_LABEL: Record<string, string> = {
  qualifying: 'Qualifying',
  developing: 'Developing',
  proposing: 'Proposing',
  closing: 'Closing',
  closed_won: 'Closed Won',
  closed_lost: 'Closed Lost',
};

/** Compact variant for funnel/column headers where the word "Closed" is noise. */
export const STAGE_LABEL_SHORT: Record<string, string> = {
  ...STAGE_LABEL,
  closed_won: 'Won',
  closed_lost: 'Lost',
};

/** Dot colour per stage — the calm treatment for OPEN deals in a list. */
export const STAGE_DOT: Record<string, string> = {
  qualifying: 'bg-primary',
  developing: 'bg-info',
  proposing: 'bg-warning',
  closing: 'bg-success',
  closed_won: 'bg-green-600',
  closed_lost: 'bg-destructive',
};

/** Pill classes per stage — the board/card treatment. */
export const STAGE_PILL: Record<string, string> = {
  qualifying: 'bg-primary/10 text-primary border-primary/20',
  developing: 'bg-info/10 text-info border-info/20',
  proposing: 'bg-warning/10 text-warning border-warning/20',
  closing: 'bg-success/10 text-success border-success/20',
  closed_won: 'bg-green-600/10 text-green-600 border-green-600/20',
  closed_lost: 'bg-destructive/10 text-destructive border-destructive/20',
};

export const isClosedStage = (stage: string) =>
  stage === 'closed_won' || stage === 'closed_lost';

export const stageLabel = (stage: string) => STAGE_LABEL[stage] ?? stage;

/**
 * What a list should CALL a closed deal. A provisional win is not a booked win
 * (H-8 / RD §C.2) — it must never read as one, so it says so.
 */
export const closedStageLabel = (stage: string, wonProvisional?: boolean) =>
  stage === 'closed_won' && wonProvisional ? 'Won (provisional)' : stageLabel(stage);
