/**
 * SSE 空闲看门狗单测（A4）。
 *
 * 覆盖：
 * - 持续收到心跳注释 / 数据 chunk 时不触发空闲超时；
 * - 上游静默超过 idleTimeoutMs 抛 SseIdleTimeoutError（retryable / code 可识别）并取消读取器；
 * - 调用方主动 abort 不误报为空闲超时。
 *
 * 网络层用假 reader + 全局 fetch 桩，不触真实接口；定时器走 fake timers。
 */

jest.mock('expo/fetch', () => ({ fetch: undefined }));

jest.mock('../src/api/client', () => ({
  getBaseUrl: () => 'http://test',
  authHeaders: () => ({}),
  parseEnvelope: () => new Error('envelope'),
}));

import {
  SSE_IDLE_TIMEOUT,
  SseIdleTimeoutError,
  streamRequest,
} from '../src/api/sse';

class Deferred<T> {
  readonly promise: Promise<T>;
  private resolveFn!: (v: T) => void;
  private rejectFn!: (e: unknown) => void;

  constructor() {
    this.promise = new Promise<T>((res, rej) => {
      this.resolveFn = res;
      this.rejectFn = rej;
    });
  }

  resolve(v: T) {
    this.resolveFn(v);
  }

  reject(e: unknown) {
    this.rejectFn(e);
  }
}

function makeReader(reader: { cancel: jest.Mock; read: jest.Mock }) {
  return reader;
}

async function flushMicrotasks() {
  for (let i = 0; i < 8; i += 1) {
    await Promise.resolve();
  }
}

function mountReader(reader: { cancel: jest.Mock; read: jest.Mock }) {
  (global.fetch as jest.Mock).mockResolvedValue({
    ok: true,
    status: 200,
    body: { getReader: () => reader },
  });
}

const heartbeatChunk = () =>
  new Uint8Array([':'.charCodeAt(0), 32, 112, 105, 110, 103, 10, 10]);

describe('streamRequest 空闲看门狗', () => {
  beforeEach(() => {
    jest.useFakeTimers();
    (global.fetch as jest.Mock) = jest.fn();
  });

  afterEach(() => {
    jest.useRealTimers();
  });

  it('持续收到心跳 chunk 不触发空闲超时', async () => {
    const d1 = new Deferred<any>();
    const d2 = new Deferred<any>();
    // read 依次返回：首次 d1，第二次 d2，第三次起挂起
    const readQueue = [d1, d2];
    const reader = makeReader({
      cancel: jest.fn(async () => undefined),
      read: jest.fn(() => {
        const next = readQueue.shift();
        return next ? next.promise : new Promise(() => undefined);
      }),
    });
    reader.read = jest.fn(() => {
      const next = readQueue.shift();
      return next ? next.promise : new Promise(() => undefined);
    });
    mountReader(reader);

    const onEvent = jest.fn();
    const handle = streamRequest({ path: '/stream', onEvent, idleTimeoutMs: 1000 });

    await flushMicrotasks();
    d1.resolve({ value: heartbeatChunk(), done: false });
    await flushMicrotasks();

    jest.advanceTimersByTime(600);
    await flushMicrotasks();

    d2.resolve({ value: heartbeatChunk(), done: false });
    await flushMicrotasks();

    jest.advanceTimersByTime(600);
    await flushMicrotasks();

    handle.abort();
    expect(onEvent).not.toHaveBeenCalled();
    expect(reader.cancel).not.toHaveBeenCalled();
  });

  it('上游静默超时抛可识别错误并取消读取器', async () => {
    const reader = makeReader({
      cancel: jest.fn(async () => undefined),
      read: jest.fn(() => new Promise(() => undefined)),
    });
    mountReader(reader);

    const onError = jest.fn();
    const handle = streamRequest({
      path: '/stream',
      onEvent: jest.fn(),
      onError,
      idleTimeoutMs: 200,
    });

    await flushMicrotasks();
    jest.advanceTimersByTime(200);
    await flushMicrotasks();

    expect(reader.cancel).toHaveBeenCalled();
    expect(onError).toHaveBeenCalledTimes(1);
    const err = onError.mock.calls[0][0] as Error;
    expect(err).toBeInstanceOf(SseIdleTimeoutError);
    expect((err as SseIdleTimeoutError).code).toBe(SSE_IDLE_TIMEOUT);
    expect((err as SseIdleTimeoutError).retryable).toBe(true);

    handle.abort();
  });

  it('外部 abort 不触发空闲超时错误', async () => {
    const reader = makeReader({
      cancel: jest.fn(async () => undefined),
      read: jest.fn(() => new Promise(() => undefined)),
    });
    mountReader(reader);

    const onError = jest.fn();
    const handle = streamRequest({
      path: '/stream',
      onEvent: jest.fn(),
      onError,
      idleTimeoutMs: 200,
    });

    await flushMicrotasks();
    handle.abort();
    jest.advanceTimersByTime(300);
    await flushMicrotasks();

    expect(onError).not.toHaveBeenCalled();
    expect(reader.cancel).not.toHaveBeenCalled();
  });
});
