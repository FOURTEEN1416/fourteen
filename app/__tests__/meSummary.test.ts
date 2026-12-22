/**
 * 「我」页记忆摘要纯函数测试（2.0.0）。
 *
 * 覆盖：summarizeMemories 类别计数 + 最近 N 条预览；categoryLine 一行文案口径。
 * 不触网、不依赖原生模块；完整编辑 / 筛选在记忆库页，由其自身测试覆盖。
 */

import type { AppMemory } from '../src/shared/contracts';
import { summarizeMemories, categoryLine } from '../src/features/me';

function makeMemory(over: Partial<AppMemory> = {}): AppMemory {
  return {
    id: 'm1',
    fact: '喜欢喝咖啡',
    category: '偏好',
    created_at: 1700000000,
    confidence: 0.8,
    ...over,
  };
}

describe('summarizeMemories', () => {
  it('按类别计数，预览只取最近 N 条', () => {
    const items = [
      makeMemory({ id: 'a', category: '偏好', fact: 'A' }),
      makeMemory({ id: 'b', category: '习惯', fact: 'B' }),
      makeMemory({ id: 'c', category: '偏好', fact: 'C' }),
      makeMemory({ id: 'd', category: '关系', fact: 'D' }),
      makeMemory({ id: 'e', category: '约定', fact: 'E' }),
    ];
    const summary = summarizeMemories(items, 5, 3);
    expect(summary.total).toBe(5);
    expect(summary.byCategory).toEqual({ 偏好: 2, 习惯: 1, 关系: 1, 约定: 1 });
    expect(summary.latest.map((m) => m.id)).toEqual(['a', 'b', 'c']);
  });

  it('空类别归入「其他」；空列表 total 为 0、预览为空', () => {
    const blank = summarizeMemories([], 0);
    expect(blank.total).toBe(0);
    expect(blank.latest).toEqual([]);
    expect(blank.byCategory).toEqual({});

    const misc = summarizeMemories([makeMemory({ id: 'x', category: '', fact: 'X' })], 1);
    expect(misc.byCategory).toEqual({ 其他: 1 });
  });
});

describe('categoryLine', () => {
  it('最多展示前 3 类，用 · 拼接', () => {
    const summary = summarizeMemories(
      [
        makeMemory({ id: 'a', category: '偏好' }),
        makeMemory({ id: 'b', category: '习惯' }),
        makeMemory({ id: 'c', category: '关系' }),
        makeMemory({ id: 'd', category: '约定' }),
      ],
      4,
    );
    expect(categoryLine(summary)).toBe('偏好 1 · 习惯 1 · 关系 1');
  });

  it('空摘要返回空字符串', () => {
    expect(categoryLine(summarizeMemories([], 0))).toBe('');
  });
});
