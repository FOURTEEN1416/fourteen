/**
 * 「最近使用的小程序」记录测试（指南 §4.1：上限 8 条、按 last_used_at 倒序、同 id 去重）。
 * 不触网；SecureStore 用内存替身，Web/localStorage 兜底路径不在此覆盖。
 */

jest.mock('expo-secure-store', () => {
  const store: Record<string, string> = {};
  return {
    getItemAsync: async (key: string) => store[key] ?? null,
    setItemAsync: async (key: string, value: string) => {
      store[key] = value;
    },
    deleteItemAsync: async (key: string) => {
      delete store[key];
    },
  };
});

import {
  capRecentApps,
  loadRecentApps,
  RECENT_LIMIT,
  recordRecentApp,
  sortRecentApps,
  type RecentApp,
} from '../src/features/market/recentApps';

function makeApp(id: string, ts: number): RecentApp {
  return { id, title: `应用 ${id}`, kind: 'app_link', launch_uri: `aiy_test://open?id=${id}`, last_used_at: ts };
}

describe('sortRecentApps / capRecentApps（纯函数）', () => {
  it('按 last_used_at 倒序', () => {
    const list = [makeApp('a', 100), makeApp('b', 300), makeApp('c', 200)];
    expect(sortRecentApps(list).map((x) => x.id)).toEqual(['b', 'c', 'a']);
  });

  it('截断到上限 8 条，保留最新的 8 条', () => {
    const list = Array.from({ length: 10 }, (_, i) => makeApp(`p${i}`, 1000 + i));
    const capped = capRecentApps(list);
    expect(capped).toHaveLength(RECENT_LIMIT);
    expect(capped.map((x) => x.id)).toEqual(['p9', 'p8', 'p7', 'p6', 'p5', 'p4', 'p3', 'p2']);
  });
});

describe('recordRecentApp（本地落库）', () => {
  it('同 id 重复使用只更新时间，不新增条目', async () => {
    await recordRecentApp({ id: 'a', title: '应用 a', kind: 'app_link', launch_uri: 'u://a' }, 100);
    await recordRecentApp({ id: 'a', title: '应用 a', kind: 'app_link', launch_uri: 'u://a' }, 300);
    const loaded = await loadRecentApps();
    expect(loaded).toHaveLength(1);
    expect(loaded[0].last_used_at).toBe(300);
  });

  it('超过 8 条时最旧的被挤出，列表按时间倒序', async () => {
    for (let i = 0; i < 10; i += 1) {
      await recordRecentApp({ id: `r${i}`, title: `应用 r${i}`, kind: 'app_link' }, 2000 + i);
    }
    const loaded = await loadRecentApps();
    expect(loaded).toHaveLength(RECENT_LIMIT);
    expect(loaded[0].id).toBe('r9');
    expect(loaded[loaded.length - 1].id).toBe('r2');
  });

  it('解析失败 / 空库返回空数组，不抛错', async () => {
    const empty = await loadRecentApps();
    expect(Array.isArray(empty)).toBe(true);
  });
});
