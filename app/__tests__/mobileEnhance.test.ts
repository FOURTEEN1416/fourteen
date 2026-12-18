/**
 * 1.8.0 移动增强纯逻辑：PIN 校验、离线队列（入队 / 顺序 / 失败标记）、
 * 角标汇总、无障碍 helper、震动三档不抛异常。
 * 不依赖 RN 运行时与网络，jest 直跑。
 */

import { isValidPin } from '../src/lib/appLock';
import { totalUnread } from '../src/lib/notifications';
import { a11yButton } from '../src/lib/a11y';
import { haptic } from '../src/lib/haptics';
import {
  MemoryQueueStore,
  OfflineQueue,
  MAX_ATTEMPTS,
  type QueuedMessage,
} from '../src/lib/offlineQueue';

function makeMsg(id: string, threadId: string, createdAt: number): QueuedMessage {
  return {
    id,
    threadId,
    cid: 'cid',
    text: `msg-${id}`,
    messageType: 'text',
    sessionId: '',
    replyTo: '',
    mediaId: '',
    status: 'pending',
    attempts: 0,
    createdAt,
    lastError: null,
    payload: {},
  };
}

describe('PIN 校验', () => {
  it('6 位数字通过', () => {
    expect(isValidPin('123456')).toBe(true);
  });
  it('位数不足 / 非数字 / 空串拒绝', () => {
    expect(isValidPin('12345')).toBe(false);
    expect(isValidPin('abcdef')).toBe(false);
    expect(isValidPin('12 456')).toBe(false);
    expect(isValidPin('')).toBe(false);
  });
});

describe('离线队列', () => {
  it('按入队顺序 FIFO 重发，成功后移出队列', async () => {
    const store = new MemoryQueueStore();
    const queue = new OfflineQueue(store);
    await queue.enqueue({ id: 'a', threadId: 't1', cid: 'cid', text: '一' });
    await queue.enqueue({ id: 'b', threadId: 't1', cid: 'cid', text: '二' });

    const sentOrder: string[] = [];
    const result = await queue.flush(async (msg) => {
      sentOrder.push(msg.id);
    });

    expect(result).toEqual({ sent: 2, failed: 0 });
    expect(sentOrder).toEqual(['a', 'b']);
    expect(await queue.list()).toEqual([]);
  });

  it('发送失败记一次尝试；连续失败达 MAX_ATTEMPTS 标记 failed', async () => {
    const store = new MemoryQueueStore();
    const queue = new OfflineQueue(store);
    await queue.enqueue({ id: 'x', threadId: 't1', cid: 'cid', text: '坏消息' });

    const fail = async () => {
      throw new Error('网络断开');
    };

    const first = await queue.flush(fail);
    expect(first.failed).toBe(1);
    let rows = await queue.list();
    expect(rows[0].attempts).toBe(1);
    expect(rows[0].status).toBe('pending');
    expect(rows[0].lastError).toBe('网络断开');

    // 再失败 MAX_ATTEMPTS - 1 次后进入 failed
    for (let i = 1; i < MAX_ATTEMPTS; i += 1) {
      await queue.flush(fail);
    }
    rows = await queue.list();
    expect(rows[0].attempts).toBe(MAX_ATTEMPTS);
    expect(rows[0].status).toBe('failed');
  });

  it('retryFailed 把 failed 重置为 pending 等待下一轮重发', async () => {
    const store = new MemoryQueueStore();
    const queue = new OfflineQueue(store);
    await queue.enqueue({ id: 'y', threadId: 't1', cid: 'cid', text: '待重试' });
    for (let i = 0; i < MAX_ATTEMPTS; i += 1) {
      await queue.flush(async () => {
        throw new Error('err');
      });
    }
    const reset = await queue.retryFailed();
    expect(reset).toBe(1);
    const rows = await queue.list();
    expect(rows[0].status).toBe('pending');
    expect(rows[0].attempts).toBe(0);
  });
});

describe('角标汇总', () => {
  it('按线程未读数求和', () => {
    expect(totalUnread({ t1: 3, t2: 5, t3: 0 })).toBe(8);
  });
  it('空 / 缺省返回 0，脏值按 0 计', () => {
    expect(totalUnread(null)).toBe(0);
    expect(totalUnread(undefined)).toBe(0);
    expect(totalUnread({ t1: NaN, t2: -2 })).toBe(0);
  });
});

describe('无障碍 helper', () => {
  it('a11yButton 带标签与角色', () => {
    expect(a11yButton('发送')).toEqual({ accessibilityLabel: '发送', accessibilityRole: 'button' });
    expect(a11yButton('返回', 'imagebutton').accessibilityRole).toBe('imagebutton');
  });
});

describe('震动三档', () => {
  it('success / light / warn 均不抛异常', async () => {
    await expect(haptic('success')).resolves.toBeUndefined();
    await expect(haptic('light')).resolves.toBeUndefined();
    await expect(haptic('warn')).resolves.toBeUndefined();
  });
});
