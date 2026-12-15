/**
 * SSE 客户端（冻结）。
 *
 * 为什么不用 EventSource：需要 POST 带 body + Authorization。
 * 为什么要自带 UTF-8 解码：Hermes 上 TextDecoder 不保证存在，且中文字节
 * 可能被切在两个 chunk 之间；这里保留未完成的尾字节，避免乱码。
 */

import { getBaseUrl, authHeaders, parseEnvelope } from './client';

type SseHandler = (event: unknown, raw: string) => void;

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
}): StreamHandle {
  const controller = new AbortController();
  let aborted = false;
  const abort = () => {
    aborted = true;
    controller.abort();
  };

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
      const { value, done: streamDone } = await reader.read();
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

