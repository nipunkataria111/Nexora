export const DRAWER_MIN_WIDTH = 360;
export const DRAWER_KEY_STEP = 32;
/** Shares of the window's width. What is left of the widest panel still closes it on a click. */
const DEFAULT_SHARE = 0.5;
const MAX_SHARE = 0.9;

export function maxDrawerWidth(viewportWidth = window.innerWidth): number {
  const share = Math.round(viewportWidth * MAX_SHARE);
  return Math.min(viewportWidth, Math.max(DRAWER_MIN_WIDTH, share));
}

/** Keeps a width within the limits; a window narrower than the minimum wins over it. */
export function clampDrawerWidth(width: number, viewportWidth = window.innerWidth): number {
  return Math.round(Math.min(Math.max(width, DRAWER_MIN_WIDTH), maxDrawerWidth(viewportWidth)));
}

export function defaultDrawerWidth(viewportWidth: number): number {
  return clampDrawerWidth(viewportWidth * DEFAULT_SHARE, viewportWidth);
}
