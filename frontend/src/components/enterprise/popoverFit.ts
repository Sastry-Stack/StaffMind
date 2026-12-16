/**
 * How every grid popover is placed — ONE definition, spread at each site.
 *
 * THE BUG THIS EXISTS FOR, three times over.
 *
 * A Radix popover with no `side` and no `collisionPadding` flips to whatever
 * side has room. A toolbar sitting low on the page therefore opens its menus
 * UPWARD, and with no viewport-relative height the list simply grows past the
 * top of the window: the first rows are off screen and unreachable, with no
 * scrollbar to tell you they are there.
 *
 * It was fixed on the Columns chooser, then again on the Filters menu when
 * added facets made that list taller, then again on the Owner checklist. Each
 * time as a local patch, so the next popover inherited nothing. Hence one
 * exported shape: a new popover spreads these and is correct by default.
 *
 * `--radix-popover-content-available-height` is what Radix measures for the
 * chosen side. Binding max-height to it makes the content scroll INSIDE the
 * popover instead of overflowing the window.
 */

/** Placement props. Spread onto `<PopoverContent {...POPOVER_FIT}>`. */
export const POPOVER_FIT = {
  side: 'bottom',
  sideOffset: 6,
  collisionPadding: 12,
} as const;

/**
 * Height cap for a popover's content.
 *
 * @param rem the preferred height; the popover takes the SMALLER of this and
 *            the space actually available, so it never exceeds the viewport.
 */
export const popoverMaxHeight = (rem = 24): { maxHeight: string } => ({
  maxHeight: `min(${rem}rem, var(--radix-popover-content-available-height, ${rem}rem))`,
});

/**
 * The same cap for a DROPDOWN MENU.
 *
 * Radix names its measurement per primitive, so a DropdownMenu exposes
 * `--radix-dropdown-menu-content-available-height` and never the popover one
 * above — spreading `popoverMaxHeight` on a menu silently falls back to the
 * fixed rem and stops adapting to the viewport.
 *
 * Added 2026-11-18 for the saved-view picker: sharing gave that menu a second
 * group ("Shared with me") and two more actions, and on a short window the
 * list ran off the bottom of the screen with no scrollbar to say so — the
 * exact failure this file was written for, in the one primitive it did not
 * yet cover.
 */
export const dropdownMaxHeight = (rem = 26): { maxHeight: string } => ({
  maxHeight:
    `min(${rem}rem, var(--radix-dropdown-menu-content-available-height, ${rem}rem))`,
});
