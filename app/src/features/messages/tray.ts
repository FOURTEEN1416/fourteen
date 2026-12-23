/**
 * 消息页下拉托盘纯函数层（可脱离 RN 单测）。
 *
 * 包含：下拉 / 上拉松手判定、最近使用与推荐条目的语义分桶、推荐候选去重筛选。
 * 图标视觉解析统一放在市场 vm.ts，本层按需再导出，保持调用方单点引用。
 * 所有颜色取值留在组件侧的 theme tokens，本层不碰色值。
 */

import type { MarketItem } from '../../api/marketApi';
import { localizedText } from '../market/filter';
import { appVisualFor, classifyBucket, type VisualInput, type VisualSpec } from '../market/vm';

export { appVisualFor };
export type { VisualInput, VisualSpec };

/** 旧阈值常量（dp）：保留兼容，松手判定改走 resolvePullRelease。 */
export const TRAY_THRESHOLD_DP = 64;

/** 下拉展开位移阈值（dp）：松手时位移达到即展开。 */
export const PULL_OPEN_THRESHOLD = 80;

/** 上拉收起位移阈值（dp）：展开后面板被下拉达到即收起。 */
export const PULL_CLOSE_THRESHOLD = 56;

/** 下拉甩动速度阈值（dp/s）：速度足够快直接展开。 */
export const FLING_OPEN_VELOCITY = 420;

/**
 * 依据滚动负偏移判定是否展开托盘（旧入口，保留兼容）。
 * 正偏移 / 未达到阈值返回 false；负偏移达到或超过阈值返回 true。
 */
export function revealTrayForOffset(contentOffsetY: number, threshold: number = TRAY_THRESHOLD_DP): boolean {
  return Number.isFinite(contentOffsetY) && contentOffsetY <= -threshold;
}

/**
 * 松手判定：返回 `'open'` 展开 / `'close'` 收起。
 *
 * @param dy 拖拽位移（dp，向下为正）。已展开时面板被下拉，同样向下为正。
 * @param velocityY 松手瞬时速度（dp/s，向下为正）。
 * @param opts 覆盖阈值 / 速度；缺省取本文件常量。
 *
 * 判定口径：位移达到展开阈值，或下拉速度足够快 → 展开；否则回弹收起。
 */
export function resolvePullRelease(
  dy: number,
  velocityY: number,
  opts: { openThreshold?: number; closeThreshold?: number; openVelocity?: number } = {},
): 'open' | 'close' {
  const openThreshold = opts.openThreshold ?? PULL_OPEN_THRESHOLD;
  const openVelocity = opts.openVelocity ?? FLING_OPEN_VELOCITY;
  if (!Number.isFinite(dy) || !Number.isFinite(velocityY)) return 'close';
  if (dy >= openThreshold || velocityY >= openVelocity) return 'open';
  return 'close';
}

/** RN PanResponder 的 `vy` 单位为逻辑像素/毫秒（dp/ms），乘 1000 转为 dp/s 供松手判定使用。 */
export function panVelocityDpPerSec(vy: number): number {
  return Number.isFinite(vy) ? vy * 1000 : 0;
}

/**
 * 是否由外层容器接管下拉手势（Android ScrollView 原生 offset 最低钳到 0，不能靠负偏移）。
 * 仅在列表已到顶部（offsetY ≤ 1）、向下位移 ≥10dp 且纵向位移明显大于横向时接管，
 * 从而不抢横向滑动、不抢向上翻历史消息。
 */
export function shouldCaptureTopPull(dy: number, dx: number, offsetY: number): boolean {
  if (!Number.isFinite(dy) || !Number.isFinite(dx) || !Number.isFinite(offsetY)) return false;
  return offsetY <= 1 && dy >= 10 && dy > Math.abs(dx) * 1.2;
}

/**
 * 托盘网格可见条目：截断到上限，保持入参顺序。
 * 上限由调用方传入；非数组 / 非法上限安全回落。
 */
export function visibleRecent<T>(items: T[], limit: number): T[] {
  if (!Array.isArray(items)) return [];
  const safe = Math.max(0, Math.floor(limit));
  return items.slice(0, safe);
}

/** 推荐条目语义分桶：决定图标 / 纸感底色映射，纯函数可单测。 */
export type RecommendBucket =
  | 'app'
  | 'tool'
  | 'skill'
  | 'mcp'
  | 'persona'
  | 'runtime'
  | 'alarm'
  | 'study'
  | 'link'
  | 'star'
  | 'grid';

/**
 * 按 kind / 标题 / id 把条目归入语义桶；无法识别落 `grid` 兜底。
 * 不在此处取色，颜色映射留在组件侧的 theme tokens。
 */
export function recommendBucket(item: MarketItem): RecommendBucket {
  return classifyBucket({
    id: item.id,
    kind: item.kind,
    title: localizedText(item.title),
  }) as RecommendBucket;
}

/**
 * 「推荐小程序」候选：标题非空、排除最近使用；先按语义桶去重挑选，
 * 桶用尽后再按原顺序补齐，保证接口条目足够时图标 / 颜色对互不相同。
 * 不编造假数据；接口失败 / 为空时由界面降级为引导卡。
 */
export function pickRecommendations(
  items: MarketItem[],
  excludeIds: ReadonlySet<string>,
  limit: number,
): MarketItem[] {
  if (!Array.isArray(items)) return [];
  const safe = Math.max(0, Math.floor(limit));
  const valid = items.filter(
    (item) => item && !excludeIds.has(item.id) && localizedText(item.title).trim().length > 0,
  );

  const usedBuckets = new Set<RecommendBucket>();
  const picked: MarketItem[] = [];
  const rest: MarketItem[] = [];

  for (const item of valid) {
    const bucket = recommendBucket(item);
    if (!usedBuckets.has(bucket)) {
      usedBuckets.add(bucket);
      picked.push(item);
    } else {
      rest.push(item);
    }
  }
  return [...picked, ...rest].slice(0, safe);
}
