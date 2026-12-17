
export const POPOVER_FIT = {
  side: 'bottom',
  sideOffset: 6,
  collisionPadding: 12,
} as const;

export const popoverMaxHeight = (rem = 24): { maxHeight: string } => ({
  maxHeight: `min(${rem}rem, var(--radix-popover-content-available-height, ${rem}rem))`,
});

export const dropdownMaxHeight = (rem = 26): { maxHeight: string } => ({
  maxHeight:
    `min(${rem}rem, var(--radix-dropdown-menu-content-available-height, ${rem}rem))`,
});
