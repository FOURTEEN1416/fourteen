/**
 * 离线发送队列 + 本地状态映射纯逻辑测试（P1-2）。
 *
 * 覆盖：
 * - OfflineQueue：enqueue → flush 成功移除；send 抛错 attempts+1；达 MAX_ATTEMPTS 变 failed；
 *   retryFailed 重置 failed → pending；同 id 重复入队覆盖；
 * - offlineSendState：错误是否入队判定、状态文案、可重试判定、id 映射、条目 → 本地消息还原、线程过滤。
 * 不触网、不依赖原生模块；QueueStore 用内存实现注入。
 */

import { ApiError } from '../src/api/client';
import {
  MAX_ATTEMPTS,
  MemoryQueueStore,
  OfflineQueue,
  type QueuedMessage,
} from '../src/lib/offlineQueue';
import {
  isQueueItemRetryable,
  isQueueableError,
  matchesQueueId,
  messageStatusForQueue,
  queueIdForClient,
  queueItemsForThread,
  queueStatusLabel,
  queuedToChatMessage,
} from '../src/features/messages/offlineSendState';

function makeQueueItem(over: Partial<QueuedMessage> = {}): QueuedMessage {
  return {
    id: 'c_abc123',
    threadId: 't1',
    cid: 'shisi',
    text: '在干嘛',
    messageType: 'text',
    sessionId: '',
    replyTo: '',
    mediaId: '',
    status: 'pending',
    attempts: 0,
    createdAt: 1700000000000,
    lastError: null,
    payload: { text: '在干嘛', mentions: [] },
    ...over,
  };
}

describe('OfflineQueue flush 成功路径', () => {
  it('enqueue 后 flush：send 成功即从队列移除，条目字段原样回灌', async () => {
    const queue = new OfflineQueue(new MemoryQueueStore());
    await queue.enqueue(makeQueueItem());
    const received: QueuedMessage[] = [];
    const res = await queue.flush(async (msg) => {
      received.push(msg);
    });
    expect(res.sent).toBe(1);
    expect(res.failed).toBe(0);
    expect(received[0]?.id).toBe('c_abc123');
    expect(received[0]?.text).toBe('在干嘛');
    expect(await queue.list()).toEqual([]);
  });

  it('同 id 重复入队覆盖为新的 pending（不产生重复条目）', async () => {
    const queue = new OfflineQueue(new MemoryQueueStore());
    await queue.enqueue(makeQueueItem({ text: '第一条' }));
    await queue.enqueue(makeQueueItem({ text: '第二条' }));
    const list = await queue.list();
    expect(list).toHaveLength(1);
    expect(list[0].text).toBe('第二条');
    expect(list[0].status).toBe('pending');
  });
});

describe('OfflineQueue 失败计数与终态', () => {
  it('send 抛错 attempts+1，未达上限保持 pending', async () => {
    const queue = new OfflineQueue(new MemoryQueueStore());
    await queue.enqueue(makeQueueItem());
    const res = await queue.flush(async () => {
      throw new Error('network down');
    });
    expect(res.failed).toBe(1);
    const items = await queue.list();
    const item = items[0];
    expect(item.attempts).toBe(1);
    expect(item.status).toBe('pending');
    expect(item.lastError).toBe('network down');
  });

  it('连续失败达 MAX_ATTEMPTS 后标记 failed', async () => {
    const queue = new OfflineQueue(new MemoryQueueStore());
    await queue.enqueue(makeQueueItem());
    for (let i = 0; i < MAX_ATTEMPTS; i += 1) {
      await queue.flush(async () => {
        throw new Error('still down');
      });
    }
    const items = await queue.list();
    const item = items[0];
    expect(item.status).toBe('failed');
    expect(item.attempts).toBe(MAX_ATTEMPTS);
  });

  it('retryFailed 把 failed 条目重置为 pending、attempts 清零、清空 lastError', async () => {
    const store = new MemoryQueueStore();
    const queue = new OfflineQueue(store);
    await store.upsert(makeQueueItem({ status: 'failed', attempts: MAX_ATTEMPTS, lastError: 'x' }));
    const reset = await queue.retryFailed();
    expect(reset).toBe(1);
    const items = await queue.list();
    const item = items[0];
    expect(item.status).toBe('pending');
    expect(item.attempts).toBe(0);
    expect(item.lastError).toBeNull();
  });

  it('retryFailed 只重置 failed，pending / sent 条目不动', async () => {
    const store = new MemoryQueueStore();
    const queue = new OfflineQueue(store);
    await store.upsert(makeQueueItem({ id: 'p1', status: 'pending', attempts: 2 }));
    await store.upsert(makeQueueItem({ id: 'f1', status: 'failed', attempts: 3 }));
    await queue.retryFailed();
    const all = await queue.list();
    const p1 = all[0];
    const f1 = all[1];
    expect(p1.status).toBe('pending');
    expect(p1.attempts).toBe(2);
    expect(f1.status).toBe('pending');
    expect(f1.attempts).toBe(0);
  });
});

describe('isQueueableError 错误入队判定', () => {
  it('断网 / 超时 / TypeError 等无法细分的网络异常 → 入队', () => {
    expect(isQueueableError(new Error('Network request failed'))).toBe(true);
    expect(isQueueableError(new TypeError('Failed to fetch'))).toBe(true);
    expect(isQueueableError('offline')).toBe(true);
    expect(isQueueableError(null)).toBe(true);
  });

  it('status 0（连不上）/ ≥500（服务端故障）→ 入队', () => {
    expect(isQueueableError(new ApiError(0, { detail: '连不上' }))).toBe(true);
    expect(isQueueableError(new ApiError(500, { detail: '故障' }))).toBe(true);
    expect(isQueueableError(new ApiError(503, { detail: '过载' }))).toBe(true);
  });

  it('429 等 retryable=true 的可重试错误 → 入队', () => {
    expect(isQueueableError(new ApiError(429, { detail: '频繁', retryable: true }))).toBe(true);
  });

  it('业务 4xx 校验失败（401 / 422，retryable=false）→ 不入队', () => {
    expect(isQueueableError(new ApiError(401, { detail: '登录过期', retryable: false }))).toBe(false);
    expect(isQueueableError(new ApiError(422, { detail: '参数校验失败', retryable: false }))).toBe(false);
  });
});

describe('队列状态文案与可重试判定', () => {
  it('pending → 待发送；failed → 发送失败，点此重试；sent → 空串', () => {
    expect(queueStatusLabel('pending')).toBe('待发送');
    expect(queueStatusLabel('failed')).toBe('发送失败，点此重试');
    expect(queueStatusLabel('sent')).toBe('');
  });

  it('pending / failed 可重试；sent 不可重试', () => {
    expect(isQueueItemRetryable('pending')).toBe(true);
    expect(isQueueItemRetryable('failed')).toBe(true);
    expect(isQueueItemRetryable('sent')).toBe(false);
  });
});

describe('id 映射与本地消息还原', () => {
  it('队列 id 直接复用本地 client_msg_id（幂等键不改名）', () => {
    expect(queueIdForClient('c_x1')).toBe('c_x1');
    expect(matchesQueueId('c_x1', 'c_x1')).toBe(true);
    expect(matchesQueueId('c_x1', 'c_y2')).toBe(false);
  });

  it('queuedToChatMessage：还原为本人本地消息，状态 / 字段与条目一致', () => {
    const msg = queuedToChatMessage(makeQueueItem(), '我');
    expect(msg.key).toBe('c_abc123');
    expect(msg.clientMsgId).toBe('c_abc123');
    expect(msg.messageId).toBeNull();
    expect(msg.sender).toBe('user');
    expect(msg.bubbles).toEqual(['在干嘛']);
    expect(msg.status).toBe('pending');
    expect(msg.offline).toBe(true);
    expect(msg.replyTo).toBeNull();
    expect(msg.messageType).toBe('text');
  });

  it('条目 failed 时还原为 failed 本地态（保留 offline 标记）；mentions 从 payload 带回', () => {
    const msg = queuedToChatMessage(
      makeQueueItem({ status: 'failed', payload: { text: '在干嘛', mentions: ['小漫'] } }),
      '我',
    );
    expect(msg.status).toBe('failed');
    expect(msg.offline).toBe(true);
    expect(msg.mentions).toEqual(['小漫']);
  });

  it('messageStatusForQueue：pending / failed 一律映射成带 offline 标记的本地气泡态', () => {
    expect(messageStatusForQueue('pending')).toEqual({ status: 'pending', offline: true });
    expect(messageStatusForQueue('failed')).toEqual({ status: 'failed', offline: true });
    expect(messageStatusForQueue('sent')).toEqual({ status: 'pending', offline: true });
  });

  it('queueItemsForThread：只保留归属指定线程的条目', () => {
    const all = [
      makeQueueItem({ id: 'a', threadId: 't1' }),
      makeQueueItem({ id: 'b', threadId: 't2' }),
      makeQueueItem({ id: 'c', threadId: 't1' }),
    ];
    expect(queueItemsForThread(all, 't1').map((m) => m.id)).toEqual(['a', 'c']);
  });
});
