/**
 * 1.8.0 聊天记录管理 / 全局搜索 纯函数测试。
 * 不触网：防抖调度、批量结果聚合、清空门槛、全局分组渲染数据。
 */

import {
  aggregateBatch,
  createDebouncer,
  groupGlobalSearch,
  shouldClearMessages,
} from '../src/api/chatManageApi';

describe('createDebouncer 防抖', () => {
  beforeEach(() => jest.useFakeTimers());
  afterEach(() => jest.useRealTimers());

  it('waitMs 内重复 run 只执行最后一次', () => {
    const debouncer = createDebouncer(250);
    let calls = 0;
    debouncer.run(() => {
      calls += 1;
    });
    debouncer.run(() => {
      calls += 1;
    });
    expect(calls).toBe(0);
    jest.advanceTimersByTime(249);
    expect(calls).toBe(0);
    jest.advanceTimersByTime(1);
    expect(calls).toBe(1);
  });

  it('cancel 取消待执行的回调', () => {
    const debouncer = createDebouncer(250);
    let calls = 0;
    debouncer.run(() => {
      calls += 1;
    });
    debouncer.cancel();
    jest.advanceTimersByTime(500);
    expect(calls).toBe(0);
  });
});

describe('aggregateBatch 批量结果聚合', () => {
  it('按逐条结果重算成功 / 失败计数', () => {
    const agg = aggregateBatch([
      { id: '1', ok: true },
      { id: '2', ok: false, error: 'missing' },
      { id: '3', ok: true },
      { id: '4', ok: false, error: 'denied' },
    ]);
    expect(agg.ok_count).toBe(2);
    expect(agg.fail_count).toBe(2);
    expect(agg.results).toHaveLength(4);
  });

  it('全成功时失败计数为 0', () => {
    const agg = aggregateBatch([{ id: '1', ok: true }]);
    expect(agg.ok_count).toBe(1);
    expect(agg.fail_count).toBe(0);
  });
});

describe('shouldClearMessages 清空门槛', () => {
  it('未二次确认不放行', () => {
    expect(shouldClearMessages(false, 10)).toBe(false);
  });

  it('记录数为 0 不放行', () => {
    expect(shouldClearMessages(true, 0)).toBe(false);
  });

  it('已确认且有记录才放行', () => {
    expect(shouldClearMessages(true, 10)).toBe(true);
  });
});

describe('groupGlobalSearch 全局分组渲染数据', () => {
  it('丢弃空分组并保持服务端顺序', () => {
    const groups = groupGlobalSearch([
      { scope: 'messages', items: [{ id: 'm1', title: '你好', snippet: '…', path: '/chat/a' }] },
      { scope: 'characters', items: [] },
      { scope: 'knowledge', items: [{ id: 'k1', title: '人设', snippet: '…', path: '/settings/knowledge' }] },
      { scope: 'moments', items: [] },
    ]);
    expect(groups.map((g) => g.scope)).toEqual(['messages', 'knowledge']);
    expect(groups[0].items[0].id).toBe('m1');
  });

  it('全空时返回空数组', () => {
    expect(groupGlobalSearch([{ scope: 'moments', items: [] }])).toEqual([]);
  });
});
