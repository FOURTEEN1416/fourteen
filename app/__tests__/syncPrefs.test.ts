/**
 * 多端同步纯逻辑：LWW 合并、草稿 debounce 上行、头像上云、远端解包。
 * 网络层用 jest.mock 替换，不打真实接口。
 */

import {
  deleteThreadPrefs,
  fetchServerThreads,
  loadLocalMirror,
  mergeLWW,
  pushAvatar,
  queueThreadSync,
  type LocalPrefRow,
} from '../src/lib/syncPrefs';
import { clearPref, getPrefSync, setPref } from '../src/lib/threadPrefs';
import { request } from '../src/api/client';

jest.mock('../src/api/client', () => ({
  request: jest.fn(),
  getBaseUrl: () => 'http://localhost:8000',
}));

const mockedRequest = jest.mocked(request);

beforeEach(() => {
  mockedRequest.mockReset();
  jest.useFakeTimers();
});

afterEach(() => {
  jest.useRealTimers();
});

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

describe('mergeLWW', () => {
  it('远端时间戳更新时覆盖本地（含草稿）', () => {
    const local = {
      t1: baseRow({ pinned: true, draft: '本地草稿', updated_at: 100 }),
    };
    const remote = [
      { thread_id: 't1', pinned: false, muted: true, draft: '远端草稿', updated_at: 200 },
    ];
    const out = mergeLWW(local, remote);
    expect(out.t1).toEqual({
      pinned: false,
      muted: true,
      draft: '远端草稿',
      alert: true,
      background: '',
      updated_at: 200,
      version: 0,
      dirty: false,
      baseVersion: 0,
    });
  });

  it('本地更新的条目保留，不被远端旧值清掉', () => {
    const local = {
      t1: baseRow({ pinned: true, draft: '新草稿', updated_at: 300 }),
    };
    const remote = [
      { thread_id: 't1', pinned: false, muted: false, draft: '旧草稿', updated_at: 100 },
    ];
    const out = mergeLWW(local, remote);
    expect(out.t1.draft).toBe('新草稿');
    expect(out.t1.pinned).toBe(true);
  });

  it('远端缺失的本地条目不删除；空远端回退本地', () => {
    const local = {
      t1: baseRow({ muted: true, draft: '孤本条', updated_at: 50 }),
    };
    expect(mergeLWW(local, [])).toEqual(local);
  });

  it('远端墓碑删除本地镜像行', () => {
    const local = {
      t1: baseRow({ pinned: true, updated_at: 50 }),
    };
    const remote = [{ thread_id: 't1', pinned: false, updated_at: 60, deleted: true }];
    const out = mergeLWW(local, remote);
    expect(out.t1).toBeUndefined();
  });
});

describe('草稿 debounce 上行', () => {
  it('同一线程多次变更只在 1s 后发最后一次', async () => {
    mockedRequest.mockResolvedValue({});

    queueThreadSync('t1', { draft: '第一版' });
    queueThreadSync('t1', { draft: '第二版' });
    queueThreadSync('t1', { draft: '最终版' });

    expect(mockedRequest).not.toHaveBeenCalled();
    jest.advanceTimersByTime(1000);
    await Promise.resolve();

    expect(mockedRequest).toHaveBeenCalledTimes(1);
    const [path, opts] = mockedRequest.mock.calls[0];
    expect(path).toBe('/api/app/v1/sync/threads/t1');
    expect(opts?.method).toBe('PUT');
    expect((opts?.body as { draft: string }).draft).toBe('最终版');
  });

  it('上行失败不抛错，留待下次变更重试', async () => {
    mockedRequest.mockRejectedValue(new Error('offline'));
    queueThreadSync('t1', { draft: '断网草稿' });
    jest.advanceTimersByTime(1000);
    await Promise.resolve();
    expect(mockedRequest).toHaveBeenCalledTimes(1);
  });
});

describe('头像上云', () => {
  it('pushAvatar 发 PUT，body 带 character_id 与 media_id', async () => {
    mockedRequest.mockResolvedValue({});
    await pushAvatar('cid-1', 'media-9');
    expect(mockedRequest).toHaveBeenCalledWith('/api/app/v1/sync/avatars', {
      method: 'PUT',
      body: { character_id: 'cid-1', media_id: 'media-9' },
    });
  });

  it('空 character_id 不上行', async () => {
    mockedRequest.mockResolvedValue({});
    await pushAvatar('', 'media-9');
    expect(mockedRequest).not.toHaveBeenCalled();
  });
});

describe('远端解包', () => {
  it('兼容数组与 { items: [] } 两种返回', async () => {
    mockedRequest.mockResolvedValue([{ thread_id: 't1', pinned: true, muted: false, updated_at: 1 }]);
    expect((await fetchServerThreads())[0].thread_id).toBe('t1');

    mockedRequest.mockResolvedValue({ items: [{ thread_id: 't2', pinned: false, muted: true, updated_at: 2 }] });
    expect((await fetchServerThreads())[0].thread_id).toBe('t2');
  });
});

describe('删除会话偏好', () => {
  it('成功：DELETE 路径正确，本地镜像行移除，返回 true', async () => {
    mockedRequest.mockResolvedValue({ deleted: true });

    const ok = await deleteThreadPrefs('t1');

    expect(ok).toBe(true);
    expect(mockedRequest).toHaveBeenCalledWith('/api/app/v1/sync/threads/t1', { method: 'DELETE' });
    const mirror = await loadLocalMirror();
    expect(mirror['t1']).toBeUndefined();
  });

  it('失败：返回 false 不抛错，留待下次启动同步补偿', async () => {
    mockedRequest.mockRejectedValue(new Error('offline'));

    await expect(deleteThreadPrefs('t2')).resolves.toBe(false);
    expect(mockedRequest).toHaveBeenCalledWith('/api/app/v1/sync/threads/t2', { method: 'DELETE' });
  });

  it('空线程 id 直接返回 false，不发请求', async () => {
    const ok = await deleteThreadPrefs('');
    expect(ok).toBe(false);
    expect(mockedRequest).not.toHaveBeenCalled();
  });
});

describe('threadPrefs.clearPref', () => {
  it('清掉一条偏好后，同步读取回落到默认值', async () => {
    await setPref('t-pref', { pinned: true, muted: true });
    expect(getPrefSync('t-pref').pinned).toBe(true);

    await clearPref('t-pref');

    expect(getPrefSync('t-pref').pinned).toBe(false);
    expect(getPrefSync('t-pref').muted).toBe(false);
    expect(getPrefSync('t-pref').alert).toBe(true);
  });
});
