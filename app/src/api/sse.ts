/**
 * SSE 客户端（冻结）。
 *
 * 为什么不用 EventSource：需要 POST 带 body + Authorization。
 * 为什么要自带 UTF-8 解码：Hermes 上 TextDecoder 不保证存在，且中文字节
 * 可能被切在两个 chunk 之间；这里保留未完成的尾字节，避免乱码。
 */

import { getBaseUrl, authHeaders, parseEnvelope } from './client';

type SseHandler = (event: unknown, raw: string) => void;

/** 空闲超时错误码：连续 idleTimeoutMs 未收到任何字节（含心跳注释）时抛出。 */
export const SSE_IDLE_TIMEOUT = 'SSE_IDLE_TIMEOUT';

/** 上游挂死（无字节、无心跳）时主动中断流；可重试。 */
export class SseIdleTimeoutError extends Error {
  readonly code = SSE_IDLE_TIMEOUT;
  readonly retryable = true;

  constructor(message = 'SSE 空闲超时，上游长时间无响应') {
    super(message);
    this.name = 'SseIdleTimeoutError';
  }
}

/** 默认空闲超时（毫秒）；传 0 关闭看门狗，兼容长任务流。 */
export const DEFAULT_IDLE_TIMEOUT_MS = 45000;

function decodeUtf8Complete(bytes: Uint8Array): { text: string; rest: Uint8Array<ArrayBufferLike> } {
  const g = globalThis as any;
  if (typeof g.TextDecoder === 'function') {
    const dec = new g.TextDecoder('utf-8', { fatal: false });
    return { text: dec.decode(bytes, { stream: true }), rest: new Uint8Array(0) };
  }
  let out = '';
  let i = 0;
  const len = bytes.length;
  while (i < len) {
    const b = bytes[i];
    let need = 0;
    if (b < 0x80) need = 1;
    else if (b >= 0xc2 && b <= 0xdf) need = 2;
    else if (b >= 0xe0 && b <= 0xef) need = 3;
    else if (b >= 0xf0) need = 4;
    else need = 1;
    if (i + need > len) break;
    if (need === 1) {
      out += String.fromCharCode(b);
      i += 1;
    } else if (need === 2) {
      out += String.fromCharCode(((b & 0x1f) << 6) | (bytes[i + 1] & 0x3f));
      i += 2;
    } else if (need === 3) {
      out += String.fromCharCode(((b & 0x0f) << 12) | ((bytes[i + 1] & 0x3f) << 6) | (bytes[i + 2] & 0x3f));
      i += 3;
    } else {
      const cp = ((b & 0x07) << 18) | ((bytes[i + 1] & 0x3f) << 12) | ((bytes[i + 2] & 0x3f) << 6) | (bytes[i + 3] & 0x3f);
      out += String.fromCodePoint(cp);
      i += 4;
    }
  }
  return { text: out, rest: bytes.slice(i) };
}

function merge(a: Uint8Array, b: Uint8Array): Uint8Array {
  const out = new Uint8Array(a.length + b.length);
  out.set(a, 0);
  out.set(b, a.length);
  return out;
}

async function getFetch(): Promise<typeof fetch> {
  try {
    // Expo SDK 52+ 提供支持流式响应的 fetch
    const mod = require('expo/fetch');
    if (mod && typeof mod.fetch === 'function') return mod.fetch as typeof fetch;
  } catch {
    /* 退回全局 fetch */
  }
  return fetch;
}

export interface StreamHandle {
  abort: () => void;
  done: Promise<void>;
}

export function streamRequest(options: {
  path: string;
  body?: unknown;
  onEvent: SseHandler;
  onError?: (err: Error) => void;
  timeoutMs?: number;
  /** 空闲看门狗：连续多少毫秒未收到任何字节（含心跳注释）则中断；0 关闭。 */
  idleTimeoutMs?: number;
}): StreamHandle {
  const controller = new AbortController();
  let aborted = false;
  const abort = () => {
    aborted = true;
    controller.abort();
  };
  const idleTimeoutMs =
    options.idleTimeoutMs === undefined ? DEFAULT_IDLE_TIMEOUT_MS : options.idleTimeoutMs;

  const done = (async () => {
    const f = await getFetch();
    const res = await f(`${getBaseUrl()}${options.path}`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', ...authHeaders() },
      body: JSON.stringify(options.body ?? {}),
      signal: controller.signal,
    });

    if (!res.ok) {
      const text = await res.text().catch(() => '');
      throw parseEnvelope(res.status, text);
    }
    if (!res.body) {
      throw new Error(`stream failed ${res.status}`);
    }

    const reader = (res.body as any).getReader();
    let pendingBytes: Uint8Array<ArrayBufferLike> = new Uint8Array(0);
    let leftover = '';

    for (;;) {
      // 空闲看门狗：每次 read 与定时器 race；任一 chunk（含心跳注释）到达即重置。
      let timer: ReturnType<typeof setTimeout> | null = null;
      let timerReject: ((err: Error) => void) | null = null;
      try {
        const readPromise: Promise<any> = reader.read();
        let settled: any;
        if (idleTimeoutMs > 0) {
          const timeout = new Promise<never>((_, reject) => {
            timerReject = reject;
            timer = setTimeout(() => {
              // 调用方主动 abort 时不误报为空闲超时。
              if (aborted) return;
              timerReject?.(new SseIdleTimeoutError());
            }, idleTimeoutMs);
          });
          settled = await Promise.race([readPromise, timeout]);
          if (timer) clearTimeout(timer);
        } else {
          settled = await readPromise;
        }
        const { value, done: streamDone } = settled;
        if (streamDone) break;
        if (aborted) break;
        const chunk = value instanceof Uint8Array ? value : new Uint8Array(value);
        const merged = merge(pendingBytes, chunk);
        const { text, rest } = decodeUtf8Complete(merged);
        pendingBytes = rest;
        leftover += text;

        let idx = leftover.indexOf('\n\n');
        while (idx >= 0) {
          const frame = leftover.slice(0, idx);
          leftover = leftover.slice(idx + 2);
          const payload = frame
            .split('\n')
            .filter((l) => l.startsWith('data:'))
            .map((l) => l.slice(5).trim())
            .join('\n');
          if (payload && payload !== '[DONE]') {
            try {
              options.onEvent(JSON.parse(payload), payload);
            } catch {
              options.onEvent(null, payload);
            }
          }
          idx = leftover.indexOf('\n\n');
        }
      } catch (err) {
        if (timer) clearTimeout(timer);
        if (err instanceof SseIdleTimeoutError) {
          // 上游挂死：主动取消读取器，释放底层流。
          await reader.cancel().catch(() => undefined);
        }
        throw err;
      }
    }
  })();

  return {
    abort,
    done: done.catch((err) => {
      if (!aborted && options.onError) options.onError(err as Error);
      else if (!aborted) throw err;
    }),
  };
}

