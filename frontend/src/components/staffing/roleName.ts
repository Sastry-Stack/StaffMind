/**
 * What the FIRST role is called before anyone names it.
 *
 * A requirement is the engagement ("Mainframe modernization"); the roles
 * beneath it are the people it needs ("Mainframe Developer", "QA Engineer").
 * Two names, two levels — but one role is the ordinary case, and there
 * "Mainframe Developer" is a perfectly good name for both. Making you type it
 * twice is friction with nothing behind it.
 *
 * So the first role's field MIRRORS the requirement name until it is typed.
 * It mirrors VISIBLY, in a field the user can see and change, which is the
 * whole difference from what this replaced: the server used to copy the one
 * name you gave onto both levels, so every converted lead produced a
 * requirement and a role with identical names and nothing on screen said so.
 *
 * It lives here rather than inline because BOTH create paths need it — the
 * Close Won dialog and the "Add requirement" form — and a rule copied into
 * two dialogs is a rule that will be fixed in one of them (rule 12).
 */

/** The first role's name is only mirrored while it is the ONLY role. */
export const mirrorsRequirementName = (
  roleIndex: number,
  roleTouched: boolean,
  roleCount: number,
): boolean => roleIndex === 0 && !roleTouched && roleCount === 1;

/**
 * The name to SHOW in a role's name field.
 *
 * `typed` is what the field holds; `requirementName` is what it falls back to.
 */
export const roleNameFor = (
  roleIndex: number,
  typed: string,
  requirementName: string,
  roleTouched: boolean,
  roleCount: number,
): string =>
  mirrorsRequirementName(roleIndex, roleTouched, roleCount) ? requirementName : typed;
