/** Small helpers for pointer interaction on charts. */

/** Index of the value in a sorted array closest to `target` (binary search); -1 for an empty array. */
export function nearestIndex(sorted: readonly number[], target: number): number {
  if (sorted.length === 0) return -1;
  const at = (i: number): number => sorted[i] ?? Number.NaN;
  let lo = 0;
  let hi = sorted.length - 1;
  while (lo < hi) {
    const mid = (lo + hi) >> 1;
    if (at(mid) < target) lo = mid + 1;
    else hi = mid;
  }
  if (lo > 0 && Math.abs(at(lo - 1) - target) <= Math.abs(at(lo) - target)) return lo - 1;
  return lo;
}

/** Clamp a number into [min, max]. */
export function clamp(value: number, min: number, max: number): number {
  return Math.min(max, Math.max(min, value));
}
