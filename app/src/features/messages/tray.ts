/**
 * 消息页下拉托盘阈值判定与展示数据截断（纯函数，可脱离 RN 单测）。
 *
 * 指南 §4.1：下拉 ≥64dp 松手展开；部分 Android ROM 不回传负偏移，
 * 隐藏指示器 RefreshControl 作为兜底触发器。
 */

import type { MarketItem } from '../../api/marketApi';
import { localizedText } from '../market/filter';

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

/** 推荐条目语义分桶：决定图标 / 纸感底色映射，纯函数可单测。 */
export type RecommendBucket =
  | 'alarm'
  | 'study'
  | 'link'
  | 'doc'
  | 'star'
  | 'grid';

/**
 * 按标题 / id / kind 把推荐条目归入语义桶；无法识别落 `grid` 兜底。
 * 不在此处取色，颜色映射留在组件侧的 theme tokens。
 */
export function recommendBucket(item: MarketItem): RecommendBucket {
  const title = localizedText(item.title).toLowerCase();
  const hay = `${title} ${item.id} ${item.kind}`.toLowerCase();
  if (/提醒|闹钟|时间|alarm|remind|clock/.test(hay)) return 'alarm';
  if (/学习|学术|书|课|school|book|study|course/.test(title)) return 'study';
  if (/链接|link|http|scheme|深链/.test(hay)) return 'link';
  if (/技能|文档|skill|doc|mcp/.test(title) || ['skill', 'doc', 'mcp'].includes(item.kind)) {
    return 'doc';
  }
  if (/官方|精选|star|featured|推荐/.test(title)) return 'star';
  return 'grid';
}

/**
 * 「推荐小程序」候选：标题非空、排除最近使用，截断到上限。
 * 不编造假数据；接口失败 / 为空时由界面降级为引导卡。
 */
export function pickRecommendations(
  items: MarketItem[],
  excludeIds: ReadonlySet<string>,
  limit: number,
): MarketItem[] {
  if (!Array.isArray(items)) return [];
  const safe = Math.max(0, Math.floor(limit));
  return items
    .filter(
      (item) =>
        item && !excludeIds.has(item.id) && localizedText(item.title).trim().length > 0,
    )
    .slice(0, safe);
}
