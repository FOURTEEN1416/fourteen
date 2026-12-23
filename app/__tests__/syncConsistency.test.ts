/**
 * wave9 多端一致性测试：outbox 持久化补偿、指数退避、代际竞态守卫、
 * dirty 本地编辑保护、墓碑合并、头像 dirty 保护。
 * 网络层用 jest.mock 替换，不打真实接口；outbox 用内存实现注入。
 */

import {
  MemoryOutboxStore,
  OUTBOX_MAX_ATTEMPTS,
  SyncOutbox,
  backoffDelayMs,
  bumpGeneration,
  currentGeneration,
} from '../src/lib/syncEngine';
import {
  mergeLWW,
  pullAndMergeAvatars,
  pullAndMergePrefs,
  pushAvatar,
  type LocalPrefRow,
} from '../src/lib/syncPrefs';
import { request } from '../src/api/client';

jest.mock('../src/api/client', () => ({
  request: jest.fn(),
  getBaseUrl: () => 'http://localhost:8000',
}));

const mockedRequest = jest.mocked(request);

const baseRow = (over: Partial<LocalPrefRow>): LocalPrefRow => ({
  pinned: false,
  muted: false,
  draft: '',
  alert: true,
  background: '',
  updated_at: 0,
  version: 0,
  dirty: false,
  baseVersion: 0,
  ...over,
});

beforeEach(() => {
  mockedRequest.mockReset();
});

describe('outbox 成功补偿', () => {
  it('pref 入队后 flush 成功移除，sendPref 收到 patch 与基线版本', async () => {
    const store = new MemoryOutboxStore();
    const outbox = new SyncOutbox(store);
    await outbox.enqueuePref('t1', { draft: '补偿草稿' }, 1);

    const sendPref = jest.fn().mockResolvedValue(undefined);
    const sendDelete = jest.fn().mockResolvedValue(undefined);
    const res = await outbox.flush(sendPref, sendDelete, async () => undefined);

    expect(res.sent).toBe(1);
    expect(res.failed).toBe(0);
    expect(sendPref).toHaveBeenCalledWith('t1', { draft: '补偿草稿' }, 1);
    expect(await store.list()).toHaveLength(0);
  });

  it('delete 入队后 flush 调用 sendDelete 并移除条目', async () => {
    const store = new MemoryOutboxStore();
    const outbox = new SyncOutbox(store);
    await outbox.enqueueDelete('t2');

    const sendDelete = jest.fn().mockResolvedValue(undefined);
    const res = await outbox.flush(jest.fn(), sendDelete, async () => undefined);

    expect(res.sent).toBe(1);
    expect(sendDelete).toHaveBeenCalledWith('t2');
    expect(await store.list()).toHaveLength(0);
  });
});

describe('outbox 失败重试与退避', () => {
  it('失败记一次失败，保持 pending，按指数退避等待', async () => {
    const store = new MemoryOutboxStore();
    const outbox = new SyncOutbox(store);
    await outbox.enqueuePref('t1', { draft: 'x' }, 0);

    const sleeps: number[] = [];
    const res = await outbox.flush(
      jest.fn().mockRejectedValue(new Error('down')),
      jest.fn(),
      async (ms) => {
        sleeps.push(ms);
      },
    );

    expect(res.failed).toBe(1);
    const items = await store.list();
    expect(items[0].attempts).toBe(1);
    expect(items[0].status).toBe('pending');
    expect(sleeps[0]).toBeGreaterThan(0);
  });

  it('连续失败达上限置 failed，不再阻塞后续条目', async () => {
    const store = new MemoryOutboxStore();
    const outbox = new SyncOutbox(store);
    await store.upsert({
      key: 't1',
      kind: 'pref',
      patch: { draft: 'x' },
      baseVersion: 0,
      attempts: OUTBOX_MAX_ATTEMPTS - 1,
      status: 'pending',
      createdAt: 1,
      lastError: null,
    });

    const res = await outbox.flush(
      jest.fn().mockRejectedValue(new Error('down')),
      jest.fn(),
      async () => undefined,
    );

    expect(res.failed).toBe(1);
    const items = await store.list();
    expect(items[0].status).toBe('failed');
    expect(items[0].attempts).toBe(OUTBOX_MAX_ATTEMPTS);
  });

  it('退避延迟指数增长并封顶', () => {
    expect(backoffDelayMs(1)).toBe(1000);
    expect(backoffDelayMs(2)).toBe(2000);
    expect(backoffDelayMs(3)).toBe(4000);
    expect(backoffDelayMs(20)).toBe(30_000);
  });
});

describe('代际竞态守卫', () => {
  it('bumpGeneration 自增，currentGeneration 跟随', () => {
    const g1 = bumpGeneration();
    expect(currentGeneration()).toBe(g1);
    const g2 = bumpGeneration();
    expect(g2).toBe(g1 + 1);
    expect(currentGeneration()).toBe(g2);
  });

  it('慢 pull 返回时代际已变，结果丢弃不覆盖本地', async () => {
    mockedRequest.mockImplementation(async () => {
      // 等待期间又发生了一次新的拉取 / push，代际被顶高。
      bumpGeneration();
      return [{ thread_id: 't1', pinned: true, updated_at: 999, version: 9 }];
    });

    const merged = await pullAndMergePrefs();
    // 远端结果被代际守卫丢弃，本地镜像为空（未被远端写入）。
    expect(merged).toEqual({});
    expect(mockedRequest).toHaveBeenCalled();
  });
});

describe('dirty 本地编辑保护', () => {
  it('本地未上行（dirty）条目不被基线版本相同的远端旧值覆盖', () => {
    const local = {
      t1: baseRow({ dirty: true, baseVersion: 2, version: 2, draft: '本地新稿' }),
    };
    const remote = [
      { thread_id: 't1', draft: '远端旧稿', version: 2, updated_at: 1 },
    ];
    const out = mergeLWW(local, remote);
    expect(out.t1.draft).toBe('本地新稿');
  });

  it('远端版本更新时覆盖本地', () => {
    const local = {
      t1: baseRow({ dirty: true, baseVersion: 2, version: 2, draft: '本地新稿' }),
    };
    const remote = [
      { thread_id: 't1', draft: '远端新稿', version: 3, updated_at: 2 },
    ];
    const out = mergeLWW(local, remote);
    expect(out.t1.draft).toBe('远端新稿');
    expect(out.t1.dirty).toBe(false);
  });
});

describe('头像 dirty 保护', () => {
  it('本机尚未上传成功的新头像不被远端旧映射覆盖', async () => {
    // 第一次上行失败：本地保留 dirty 新头像。
    mockedRequest.mockRejectedValueOnce(new Error('offline'));
    await pushAvatar('cid-1', 'local-new-media');

    // 远端只有旧映射；合并后仍应返回本机 dirty 的新头像。
    mockedRequest.mockResolvedValue({
      avatars: [{ character_id: 'cid-1', media_id: 'remote-old-media', version: 5 }],
    });
    const out = await pullAndMergeAvatars();
    expect(out['cid-1']).toBe('local-new-media');
  });
});
