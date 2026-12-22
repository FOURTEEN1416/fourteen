/**
 * 消息页下拉托盘阈值判定（纯函数，可脱离 RN 单测）。
 *
 * 指南 §4.1：下拉 ≥64dp 松手展开；部分 Android ROM 不回传负偏移，
 * 隐藏指示器 RefreshControl 作为兜底触发器。
 */

/** 托盘展开阈值（dp）。 */
export const TRAY_THRESHOLD_DP = 64;

/**
 * 依据滚动负偏移判定是否展开托盘。
 * 正偏移 / 未达到阈值返回 false；负偏移达到或超过阈值返回 true。
 */
export function revealTrayForOffset(contentOffsetY: number, threshold: number = TRAY_THRESHOLD_DP): boolean {
  return Number.isFinite(contentOffsetY) && contentOffsetY <= -threshold;
}

/**
 * 托盘网格可见条目：截断到上限，保持入参顺序。
 * 上限由调用方传入（市场侧保证 8 条）；非数组 / 非法上限安全回落。
 */
export function visibleRecent<T>(items: T[], limit: number): T[] {
  if (!Array.isArray(items)) return [];
  const safe = Math.max(0, Math.floor(limit));
  return items.slice(0, safe);
}
