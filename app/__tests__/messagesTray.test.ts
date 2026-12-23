/**
 * 消息页下拉托盘纯函数测试（不触网）。
 * 覆盖：松手阈值判定、网格截断、推荐候选去重、语义分桶、视觉解析、最近记录补齐。
 */

import {
  appVisualFor,
  panVelocityDpPerSec,
  pickRecommendations,
  recommendBucket,
  resolvePullRelease,
  revealTrayForOffset,
  TRAY_THRESHOLD_DP,
  visibleRecent,
  type RecommendBucket,
} from '../src/features/messages/tray';
import { enrichRecentFromIndex } from '../src/features/market/recentApps';
import type { MarketItem } from '../src/api/marketApi';
import { appVisualDistinct, classifyBucket } from '../src/features/market/vm';

describe('revealTrayForOffset（旧阈值入口，保留兼容）', () => {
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

describe('resolvePullRelease（松手判定）', () => {
  it('位移达到阈值展开', () => {
    expect(resolvePullRelease(80, 0)).toBe('open');
    expect(resolvePullRelease(120, -100)).toBe('open');
  });

  it('下拉速度足够快展开', () => {
    expect(resolvePullRelease(20, 420)).toBe('open');
    expect(resolvePullRelease(0, 600)).toBe('open');
  });

  it('位移与速度都不足则回弹收起', () => {
    expect(resolvePullRelease(30, 0)).toBe('close');
    expect(resolvePullRelease(10, -200)).toBe('close');
  });

  it('非有限输入安全回落为收起', () => {
    expect(resolvePullRelease(Number.NaN, 0)).toBe('close');
    expect(resolvePullRelease(20, Number.NaN)).toBe('close');
  });
});

describe('panVelocityDpPerSec（把手速度单位换算）', () => {
  it('PanResponder vy（dp/ms）换算为 dp/s 后用于上推速度收起判定', () => {
    const vyDpPerSec = panVelocityDpPerSec(0.6);
    expect(vyDpPerSec).toBeCloseTo(600);
    expect(panVelocityDpPerSec(Number.NaN)).toBe(0);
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

describe('pickRecommendations（推荐候选去重筛选）', () => {
  const item = (id: string, title: string, kind = 'tool'): MarketItem => ({ id, kind, title });

  it('排除最近使用、过滤空标题并保持顺序', () => {
    const items = [item('a', '早安'), item('b', '   '), item('c', '提醒'), item('d', '搜索')];
    expect(pickRecommendations(items, new Set(['a']), 4).map((x) => x.id)).toEqual(['c', 'd']);
  });

  it('截断到上限', () => {
    const items = [item('a', '一'), item('b', '二'), item('c', '三'), item('d', '四'), item('e', '五')];
    expect(pickRecommendations(items, new Set(), 4).map((x) => x.id)).toEqual(['a', 'b', 'c', 'd']);
  });

  it('不同语义桶优先入选，保证图标 / 颜色对互不相同', () => {
    const items: MarketItem[] = [
      { id: 'p1', kind: 'skill', title: '技能甲' },
      { id: 'p2', kind: 'mcp', title: 'MCP 乙' },
      { id: 'p3', kind: 'tool', title: '工具丙' },
      { id: 'p4', kind: 'skill', title: '技能丁' },
    ];
    const picked = pickRecommendations(items, new Set(), 4);
    const buckets = picked.map((x) => recommendBucket(x));
    expect(new Set(buckets).size).toBeGreaterThanOrEqual(3);
  });

  it('非数组安全回落，不抛错', () => {
    expect(pickRecommendations(null as unknown as MarketItem[], new Set(), 8)).toEqual([]);
    expect(pickRecommendations(undefined as unknown as MarketItem[], new Set(), 8)).toEqual([]);
  });
});

describe('recommendBucket（推荐条目语义分桶）', () => {
  const item = (id: string, title: string, kind = 'tool'): MarketItem => ({ id, kind, title });

  it('学习类归 study', () => {
    expect(recommendBucket(item('a', '学习助手', ''))).toBe<RecommendBucket>('study');
  });

  it('提醒类归 alarm', () => {
    expect(recommendBucket(item('b', '到点提醒', ''))).toBe<RecommendBucket>('alarm');
  });

  it('技能 / MCP 按 kind 归 skill / mcp', () => {
    expect(recommendBucket(item('c', '文档工具', 'skill'))).toBe<RecommendBucket>('skill');
    expect(recommendBucket(item('d', '数据库', 'mcp'))).toBe<RecommendBucket>('mcp');
  });

  it('链接 / 深链归 link', () => {
    expect(recommendBucket(item('e', '深链打开', ''))).toBe<RecommendBucket>('link');
  });

  it('官方精选归 star', () => {
    expect(recommendBucket(item('f', '官方精选', ''))).toBe<RecommendBucket>('star');
  });

  it('无法识别落 grid 兜底', () => {
    expect(recommendBucket(item('g', '天气', ''))).toBe<RecommendBucket>('grid');
  });
});

describe('appVisualFor（统一视觉解析）', () => {
  it('不同 kind 映射到不同图标', () => {
    const app = appVisualFor({ id: 'a', kind: 'app_link', title: '应用' });
    const mcp = appVisualFor({ id: 'b', kind: 'mcp', title: '数据库' });
    const persona = appVisualFor({ id: 'c', kind: 'persona_pack', title: '角色' });
    expect(app.icon).not.toBe(mcp.icon);
    expect(app.icon).not.toBe(persona.icon);
    expect(mcp.icon).not.toBe(persona.icon);
  });

  it('最近使用条目统一陶土浅底前景，与推荐颜色对区分', () => {
    const recent = appVisualFor({ id: 'x', kind: 'mcp', title: '数据库' }, { recent: true });
    const recommend = appVisualFor({ id: 'x', kind: 'mcp', title: '数据库' });
    expect(recent.bg).toBe('surfaceAlt');
    expect(recent.tint).toBe('her');
    expect(recommend.bg).not.toBe(recent.bg);
  });

  it('同一 id 解析结果稳定，不随调用漂移', () => {
    const first = appVisualFor({ id: 'stable-1', kind: 'tool', title: '工具' });
    const second = appVisualFor({ id: 'stable-1', kind: 'tool', title: '工具' });
    expect(first).toEqual(second);
  });
});

describe('enrichRecentFromIndex（存量最近记录补齐）', () => {
  it('按 id 补全缺省图标 / 拉起深链 / 类型，已有字段不覆盖', () => {
    const recent = [
      { id: 'p1', title: '旧标题', kind: '', icon: '', launch_uri: '', last_used_at: 1 },
      { id: 'missing', title: '找不到', kind: 'tool', last_used_at: 2 },
    ];
    const items: MarketItem[] = [
      {
        id: 'p1',
        kind: 'app_link',
        title: { zh: '通用测试应用' },
        icon: 'https://example.com/icon.png',
        install: { type: 'deep_link', scheme: 'aiy_test', host: 'open' },
      },
    ];
    const enriched = enrichRecentFromIndex(recent, items);
    expect(enriched[0].title).toBe('旧标题');
    expect(enriched[0].kind).toBe('app_link');
    expect(enriched[0].icon).toBe('https://example.com/icon.png');
    expect(enriched[0].launch_uri).toBe('aiy_test://open');
    expect(enriched[1].title).toBe('找不到');
  });
});

describe('托盘网格图标去重与提醒语义桶', () => {
  it('学习提醒即便 kind 为 persona_pack 也归入闹钟桶', () => {
    expect(classifyBucket({ id: 'study_reminder', kind: 'persona_pack', title: '学习提醒' })).toBe('alarm');
  });

  it('appVisualDistinct 在同网格顺延避开已用图标', () => {
    const items = [
      { id: 'm1', kind: 'mcp', title: 'MCP 甲' },
      { id: 'm2', kind: 'mcp', title: 'MCP 乙' },
      { id: 'm3', kind: 'mcp', title: 'MCP 丙' },
      { id: 'm4', kind: 'mcp', title: 'MCP 丁' },
    ];
    const used = new Set<string>();
    const icons = items.map((it) => {
      const v = appVisualDistinct(it, used);
      used.add(v.icon);
      return v.icon;
    });
    expect(new Set(icons).size).toBe(items.length);
  });
});
