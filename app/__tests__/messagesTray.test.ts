/**
 * 消息页下拉托盘阈值判定测试（纯函数，不触网）。
 * 指南 §4.1：下拉 ≥64dp 展开；负偏移达标才触发，正偏移 / 未达标不展开。
 */

import {
  pickRecommendations,
  recommendBucket,
  revealTrayForOffset,
  TRAY_THRESHOLD_DP,
  visibleRecent,
  type RecommendBucket,
} from '../src/features/messages/tray';
import type { MarketItem } from '../src/api/marketApi';

describe('revealTrayForOffset', () => {
  it('阈值为 64dp', () => {
    expect(TRAY_THRESHOLD_DP).toBe(64);
  });

  it('负偏移达到阈值展开托盘', () => {
    expect(revealTrayForOffset(-64)).toBe(true);
    expect(revealTrayForOffset(-120)).toBe(true);
  });

  it('未达到阈值 / 正偏移不展开', () => {
    expect(revealTrayForOffset(-30)).toBe(false);
    expect(revealTrayForOffset(0)).toBe(false);
    expect(revealTrayForOffset(12)).toBe(false);
  });

  it('非有限偏移返回 false，不抛错', () => {
    expect(revealTrayForOffset(Number.NaN)).toBe(false);
  });
});

describe('visibleRecent（托盘网格截断）', () => {
  it('截断到上限并保持入参顺序', () => {
    const items = ['a', 'b', 'c', 'd', 'e', 'f', 'g', 'h', 'i', 'j'];
    expect(visibleRecent(items, 8)).toEqual(['a', 'b', 'c', 'd', 'e', 'f', 'g', 'h']);
  });

  it('条目不足上限时原样返回', () => {
    expect(visibleRecent(['x', 'y'], 8)).toEqual(['x', 'y']);
  });

  it('上限为 0 / 负值返回空数组', () => {
    expect(visibleRecent(['a'], 0)).toEqual([]);
    expect(visibleRecent(['a'], -3)).toEqual([]);
  });

  it('非数组安全回落，不抛错', () => {
    expect(visibleRecent(null as unknown as [], 8)).toEqual([]);
    expect(visibleRecent(undefined as unknown as [], 8)).toEqual([]);
  });
});

describe('pickRecommendations（推荐条目筛选）', () => {
  const item = (id: string, title: string): MarketItem => ({ id, kind: 'tool', title });

  it('排除最近使用、过滤空标题并保持顺序', () => {
    const items = [item('a', '早安'), item('b', '   '), item('c', '提醒'), item('d', '搜索')];
    expect(pickRecommendations(items, new Set(['a']), 4).map((x) => x.id)).toEqual(['c', 'd']);
  });

  it('截断到上限', () => {
    const items = [item('a', '一'), item('b', '二'), item('c', '三'), item('d', '四'), item('e', '五')];
    expect(pickRecommendations(items, new Set(), 4).map((x) => x.id)).toEqual(['a', 'b', 'c', 'd']);
  });

  it('非数组安全回落，不抛错', () => {
    expect(pickRecommendations(null as unknown as MarketItem[], new Set(), 8)).toEqual([]);
    expect(pickRecommendations(undefined as unknown as MarketItem[], new Set(), 8)).toEqual([]);
  });
});

describe('recommendBucket（推荐条目语义分桶）', () => {
  const item = (id: string, title: string, kind = 'tool'): MarketItem => ({ id, kind, title });

  it('学习类归 study', () => {
    expect(recommendBucket(item('a', '学习助手'))).toBe<RecommendBucket>('study');
  });

  it('提醒类归 alarm', () => {
    expect(recommendBucket(item('b', '到点提醒'))).toBe<RecommendBucket>('alarm');
  });

  it('技能 / 文档 / MCP 归 doc', () => {
    expect(recommendBucket(item('c', '文档工具', 'skill'))).toBe<RecommendBucket>('doc');
    expect(recommendBucket(item('d', '数据库', 'mcp'))).toBe<RecommendBucket>('doc');
  });

  it('链接 / 深链归 link', () => {
    expect(recommendBucket(item('e', '深链打开'))).toBe<RecommendBucket>('link');
  });

  it('官方精选归 star', () => {
    expect(recommendBucket(item('f', '官方精选'))).toBe<RecommendBucket>('star');
  });

  it('无法识别落 grid 兜底', () => {
    expect(recommendBucket(item('g', '天气'))).toBe<RecommendBucket>('grid');
  });
});
