
export const STAGE_LABEL: Record<string, string> = {
  qualifying: 'Qualifying',
  developing: 'Developing',
  proposing: 'Proposing',
  closing: 'Closing',
  closed_won: 'Closed Won',
  closed_lost: 'Closed Lost',
};

export const STAGE_LABEL_SHORT: Record<string, string> = {
  ...STAGE_LABEL,
  closed_won: 'Won',
  closed_lost: 'Lost',
};

export const STAGE_DOT: Record<string, string> = {
  qualifying: 'bg-primary',
  developing: 'bg-info',
  proposing: 'bg-warning',
  closing: 'bg-success',
  closed_won: 'bg-green-600',
  closed_lost: 'bg-destructive',
};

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

export const closedStageLabel = (stage: string, wonProvisional?: boolean) =>
  stage === 'closed_won' && wonProvisional ? 'Won (provisional)' : stageLabel(stage);
