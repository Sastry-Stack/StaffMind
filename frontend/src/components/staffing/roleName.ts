
export const mirrorsRequirementName = (
  roleIndex: number,
  roleTouched: boolean,
  roleCount: number,
): boolean => roleIndex === 0 && !roleTouched && roleCount === 1;

export const roleNameFor = (
  roleIndex: number,
  typed: string,
  requirementName: string,
  roleTouched: boolean,
  roleCount: number,
): string =>
  mirrorsRequirementName(roleIndex, roleTouched, roleCount) ? requirementName : typed;
