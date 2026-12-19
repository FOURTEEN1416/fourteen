/**
 * 离线消息缓存与断网重发（P2-2）。
 *
 * 两层能力
 * --------
 * 1. 消息缓存：每个线程最近 50 条落本地（expo-sqlite，Web / 原生不可用回落 localStorage），
 *    断网时消息列表仍可读到缓存；回网后由服务端历史覆盖。
 * 2. 离线队列：发送失败 / 断网时入队，回网按入队顺序 FIFO 重发；
 *    连续失败达 MAX_ATTEMPTS 标记 `failed`，不阻塞后续条目。
 *
 * 存储抽象：`QueueStore` 接口可注入；测试用内存实现，生产用 sqlite/LS 实现。
 */

import { useCallback, useEffect, useRef, useState } from 'react';
import { Platform } from 'react-native';

import type { AppMessage } from '../shared/contracts';

// ── 类型 ─────────────────────────────────────────────────────────────

export type QueueStatus = 'pending' | 'failed' | 'sent';

export interface QueuedMessage {
  /** 客户端消息 id（幂等键） */
  id: string;
  threadId: string;
  cid: string;
  text: string;
  messageType: string;
  sessionId: string;
  replyTo: string;
  mediaId: string;
  status: QueueStatus;
  attempts: number;
  createdAt: number;
  lastError: string | null;
  /** 原始发送载荷，重发时原样回灌 */
  payload: Record<string, unknown>;
}

export interface QueueStore {
  list(): Promise<QueuedMessage[]>;
  upsert(msg: QueuedMessage): Promise<void>;
  remove(id: string): Promise<void>;
}

/** 连续失败达到该次数后标记 failed，等待用户手动重试。 */
export const MAX_ATTEMPTS = 3;

// ── 内存实现（测试 / 兜底） ──────────────────────────────────────────

export class MemoryQueueStore implements QueueStore {
  private rows: QueuedMessage[] = [];

  async list(): Promise<QueuedMessage[]> {
    return [...this.rows];
  }

  async upsert(msg: QueuedMessage): Promise<void> {
    const idx = this.rows.findIndex((r) => r.id === msg.id);
    if (idx >= 0) this.rows[idx] = msg;
    else this.rows.push(msg);
  }

  async remove(id: string): Promise<void> {
    this.rows = this.rows.filter((r) => r.id !== id);
  }
}

// ── 持久化实现（sqlite + localStorage 回落） ───────────────────────────

const QUEUE_TABLE = 'app_offline_queue';
const CACHE_TABLE = 'app_message_cache';
const DB_NAME = 'agf_prefs.db';
const LS_QUEUE_KEY = 'agf.offlineQueue';
const LS_CACHE_KEY = 'agf.messageCache';

const CACHE_LIMIT_PER_THREAD = 50;

type SqlDb = {
  execAsync: (sql: string) => Promise<unknown>;
  getAllAsync: <T>(sql: string, ...args: unknown[]) => Promise<T[]>;
  runAsync: (sql: string, ...args: unknown[]) => Promise<unknown>;
};

let dbPromise: Promise<SqlDb | null> | null = null;

function lsAvailable(): boolean {
  try {
    return typeof localStorage !== 'undefined';
  } catch {
    return false;
  }
}

function lsRead<T>(key: string): T {
  if (!lsAvailable()) return {} as T;
  try {
    const raw = localStorage.getItem(key);
    return raw ? (JSON.parse(raw) as T) : ({} as T);
  } catch {
    return {} as T;
  }
}

function lsWrite(key: string, value: unknown): void {
  if (!lsAvailable()) return;
  try {
    localStorage.setItem(key, JSON.stringify(value));
  } catch {
    /* 隐私模式：静默 */
  }
}

async function getDb(): Promise<SqlDb | null> {
  if (Platform.OS === 'web') return null;
  if (dbPromise) return dbPromise;
  dbPromise = (async () => {
    try {
      // eslint-disable-next-line @typescript-eslint/no-var-requires
      const SQLite = require('expo-sqlite') as {
        openDatabaseAsync: (name: string) => Promise<SqlDb>;
      };
      const db = await SQLite.openDatabaseAsync(DB_NAME);
      await db.execAsync(
        `CREATE TABLE IF NOT EXISTS ${QUEUE_TABLE} (
           id TEXT PRIMARY KEY NOT NULL,
           thread_id TEXT NOT NULL,
           cid TEXT NOT NULL,
           text TEXT NOT NULL,
           message_type TEXT NOT NULL DEFAULT 'text',
           session_id TEXT NOT NULL DEFAULT '',
           reply_to TEXT NOT NULL DEFAULT '',
           media_id TEXT NOT NULL DEFAULT '',
           status TEXT NOT NULL DEFAULT 'pending',
           attempts INTEGER NOT NULL DEFAULT 0,
           created_at INTEGER NOT NULL DEFAULT 0,
           last_error TEXT,
           payload_json TEXT NOT NULL DEFAULT '{}'
         )`,
      );
      await db.execAsync(
        `CREATE TABLE IF NOT EXISTS ${CACHE_TABLE} (
           message_id TEXT PRIMARY KEY NOT NULL,
           thread_id TEXT NOT NULL,
           sender_json TEXT NOT NULL DEFAULT '{}',
           text TEXT NOT NULL DEFAULT '',
           ts INTEGER NOT NULL DEFAULT 0,
           status TEXT NOT NULL DEFAULT 'sent',
           payload_json TEXT NOT NULL DEFAULT '{}'
         )`,
      );
      return db;
    } catch {
      return null;
    }
  })();
  return dbPromise;
}

function rowToQueued(r: Record<string, unknown>): QueuedMessage {
  let payload: Record<string, unknown> = {};
  try {
    payload = JSON.parse(String(r.payload_json ?? '{}')) as Record<string, unknown>;
  } catch {
    payload = {};
  }
  return {
    id: String(r.id ?? ''),
    threadId: String(r.thread_id ?? ''),
    cid: String(r.cid ?? ''),
    text: String(r.text ?? ''),
    messageType: String(r.message_type ?? 'text'),
    sessionId: String(r.session_id ?? ''),
    replyTo: String(r.reply_to ?? ''),
    mediaId: String(r.media_id ?? ''),
    status: (r.status as QueueStatus) ?? 'pending',
    attempts: Number(r.attempts ?? 0),
    createdAt: Number(r.created_at ?? 0),
    lastError: (r.last_error as string | null) ?? null,
    payload,
  };
}

export class PersistedQueueStore implements QueueStore {
  async list(): Promise<QueuedMessage[]> {
    const db = await getDb();
    if (!db) {
      const map = lsRead<Record<string, QueuedMessage>>(LS_QUEUE_KEY);
      return Object.values(map);
    }
    try {
      const rows = await db.getAllAsync<Record<string, unknown>>(`SELECT * FROM ${QUEUE_TABLE}`);
      return rows.map(rowToQueued);
    } catch {
      const map = lsRead<Record<string, QueuedMessage>>(LS_QUEUE_KEY);
      return Object.values(map);
    }
  }

  async upsert(msg: QueuedMessage): Promise<void> {
    const db = await getDb();
    const payloadJson = JSON.stringify(msg.payload ?? {});
    if (!db) {
      const map = lsRead<Record<string, QueuedMessage>>(LS_QUEUE_KEY);
      map[msg.id] = msg;
      lsWrite(LS_QUEUE_KEY, map);
      return;
    }
    try {
      await db.runAsync(
        `INSERT INTO ${QUEUE_TABLE}
           (id, thread_id, cid, text, message_type, session_id, reply_to, media_id,
            status, attempts, created_at, last_error, payload_json)
         VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
         ON CONFLICT(id) DO UPDATE SET
           thread_id=excluded.thread_id, cid=excluded.cid, text=excluded.text,
           message_type=excluded.message_type, session_id=excluded.session_id,
           reply_to=excluded.reply_to, media_id=excluded.media_id,
           status=excluded.status, attempts=excluded.attempts,
           created_at=excluded.created_at, last_error=excluded.last_error,
           payload_json=excluded.payload_json`,
        msg.id,
        msg.threadId,
        msg.cid,
        msg.text,
        msg.messageType,
        msg.sessionId,
        msg.replyTo,
        msg.mediaId,
        msg.status,
        msg.attempts,
        msg.createdAt,
        msg.lastError,
        payloadJson,
      );
    } catch {
      const map = lsRead<Record<string, QueuedMessage>>(LS_QUEUE_KEY);
      map[msg.id] = msg;
      lsWrite(LS_QUEUE_KEY, map);
    }
  }

  async remove(id: string): Promise<void> {
    const db = await getDb();
    if (!db) {
      const map = lsRead<Record<string, QueuedMessage>>(LS_QUEUE_KEY);
      delete map[id];
      lsWrite(LS_QUEUE_KEY, map);
      return;
    }
    try {
      await db.runAsync(`DELETE FROM ${QUEUE_TABLE} WHERE id = ?`, id);
    } catch {
      const map = lsRead<Record<string, QueuedMessage>>(LS_QUEUE_KEY);
      delete map[id];
      lsWrite(LS_QUEUE_KEY, map);
    }
  }
}

// ── 队列控制器 ────────────────────────────────────────────────────────

export interface EnqueueInput {
  id: string;
  threadId: string;
  cid: string;
  text: string;
  messageType?: string;
  sessionId?: string;
  replyTo?: string;
  mediaId?: string;
  payload?: Record<string, unknown>;
}

export interface FlushResult {
  sent: number;
  failed: number;
}

export class OfflineQueue {
  constructor(private readonly store: QueueStore) {}

  async list(): Promise<QueuedMessage[]> {
    const all = await this.store.list();
    return all.sort((a, b) => a.createdAt - b.createdAt);
  }

  /** 入队；同 id 已存在时覆盖为新的 pending 状态。 */
  async enqueue(input: EnqueueInput): Promise<QueuedMessage> {
    const msg: QueuedMessage = {
      id: input.id,
      threadId: input.threadId,
      cid: input.cid,
      text: input.text,
      messageType: input.messageType ?? 'text',
      sessionId: input.sessionId ?? '',
      replyTo: input.replyTo ?? '',
      mediaId: input.mediaId ?? '',
      status: 'pending',
      attempts: 0,
      createdAt: Date.now(),
      lastError: null,
      payload: input.payload ?? {},
    };
    await this.store.upsert(msg);
    return msg;
  }

  /**
   * 按 FIFO 顺序重发未成功条目。
   * send 抛错即记一次失败；达到 MAX_ATTEMPTS 标记 failed，否则保持 pending 等下次 flush。
   */
  async flush(send: (msg: QueuedMessage) => Promise<unknown>): Promise<FlushResult> {
    const pending = (await this.list()).filter((m) => m.status !== 'sent');
    let sent = 0;
    let failed = 0;
    for (const msg of pending) {
      try {
        await send(msg);
        await this.store.remove(msg.id);
        sent += 1;
      } catch (err) {
        const attempts = msg.attempts + 1;
        const status: QueueStatus = attempts >= MAX_ATTEMPTS ? 'failed' : 'pending';
        const lastError = err instanceof Error ? err.message : String(err);
        await this.store.upsert({ ...msg, attempts, status, lastError });
        failed += 1;
      }
    }
    return { sent, failed };
  }

  /** 把 failed 条目重置为 pending，等待下一轮 flush。 */
  async retryFailed(): Promise<number> {
    const all = await this.list();
    let reset = 0;
    for (const msg of all) {
      if (msg.status === 'failed') {
        await this.store.upsert({ ...msg, status: 'pending', attempts: 0, lastError: null });
        reset += 1;
      }
    }
    return reset;
  }
}

// ── 消息缓存（每线程最近 50 条） ──────────────────────────────────────

function cacheRowFromMessage(msg: AppMessage): Record<string, unknown> {
  return {
    message_id: msg.message_id,
    thread_id: msg.thread_id,
    sender_json: JSON.stringify(msg.sender ?? {}),
    text: msg.text ?? '',
    ts: msg.ts ?? 0,
    status: msg.status ?? 'sent',
    payload_json: JSON.stringify(msg),
  };
}

/** 缓存一条消息；超出每线程 50 条时删除最旧的。 */
export async function cacheMessage(msg: AppMessage): Promise<void> {
  if (!msg?.message_id || !msg?.thread_id) return;
  const db = await getDb();
  const row = cacheRowFromMessage(msg);
  if (!db) {
    const map = lsRead<Record<string, AppMessage>>(LS_CACHE_KEY);
    map[msg.message_id] = msg;
    // 简单按线程裁剪
    const entries = Object.values(map);
    const mine = entries.filter((m) => m.thread_id === msg.thread_id);
    if (mine.length > CACHE_LIMIT_PER_THREAD) {
      mine.sort((a, b) => a.ts - b.ts);
      const drop = mine.slice(0, mine.length - CACHE_LIMIT_PER_THREAD);
      for (const d of drop) delete map[d.message_id];
    }
    lsWrite(LS_CACHE_KEY, map);
    return;
  }
  try {
    await db.runAsync(
      `INSERT INTO ${CACHE_TABLE}
         (message_id, thread_id, sender_json, text, ts, status, payload_json)
       VALUES (?, ?, ?, ?, ?, ?, ?)
       ON CONFLICT(message_id) DO UPDATE SET
         thread_id=excluded.thread_id, sender_json=excluded.sender_json,
         text=excluded.text, ts=excluded.ts, status=excluded.status,
         payload_json=excluded.payload_json`,
      row.message_id,
      row.thread_id,
      row.sender_json,
      row.text,
      row.ts,
      row.status,
      row.payload_json,
    );
    const rows = await db.getAllAsync<{ message_id: string; ts: number }>(
      `SELECT message_id, ts FROM ${CACHE_TABLE} WHERE thread_id = ? ORDER BY ts ASC`,
      msg.thread_id,
    );
    if (rows.length > CACHE_LIMIT_PER_THREAD) {
      const drop = rows.slice(0, rows.length - CACHE_LIMIT_PER_THREAD);
      for (const d of drop) {
        await db.runAsync(`DELETE FROM ${CACHE_TABLE} WHERE message_id = ?`, d.message_id);
      }
    }
  } catch {
    /* 缓存写失败不影响主链路 */
  }
}

/**
 * React hook：离线队列状态 + 入队 + 重发。
 *
 * - `enqueueSend(input)`：断网 / 发送失败时入队，返回队列条目；
 * - `flush(send)`：按 FIFO 调用注入的真实发送函数重发；成功移出，失败计数；
 * - 消息缓存读写直接复用 `cacheMessage` / `loadCachedMessages`。
 */
export function useOfflineQueue() {
  const storeRef = useRef<QueueStore | null>(null);
  if (!storeRef.current) storeRef.current = new PersistedQueueStore();
  const [queued, setQueued] = useState<QueuedMessage[]>([]);

  const reload = useCallback(async () => {
    const queue = new OfflineQueue(storeRef.current as QueueStore);
    setQueued(await queue.list());
  }, []);

  useEffect(() => {
    void reload();
  }, [reload]);

  const enqueueSend = useCallback(async (input: EnqueueInput) => {
    const queue = new OfflineQueue(storeRef.current as QueueStore);
    const msg = await queue.enqueue(input);
    setQueued(await queue.list());
    return msg;
  }, []);

  const flush = useCallback(
    async (send: (msg: QueuedMessage) => Promise<unknown>) => {
      const queue = new OfflineQueue(storeRef.current as QueueStore);
      const result = await queue.flush(send);
      setQueued(await queue.list());
      return result;
    },
    [],
  );

  const retryFailed = useCallback(async () => {
    const queue = new OfflineQueue(storeRef.current as QueueStore);
    const reset = await queue.retryFailed();
    setQueued(await queue.list());
    return reset;
  }, []);

  return { queued, enqueueSend, flush, retryFailed, reload, cacheMessage, loadCachedMessages };
}

/** 读取某线程缓存消息（按时间升序）；无缓存返回空数组。 */
export async function loadCachedMessages(threadId: string): Promise<AppMessage[]> {
  if (!threadId) return [];
  const db = await getDb();
  if (!db) {
    const map = lsRead<Record<string, AppMessage>>(LS_CACHE_KEY);
    return Object.values(map)
      .filter((m) => m.thread_id === threadId)
      .sort((a, b) => a.ts - b.ts);
  }
  try {
    const rows = await db.getAllAsync<{ payload_json: string }>(
      `SELECT payload_json FROM ${CACHE_TABLE} WHERE thread_id = ? ORDER BY ts ASC`,
      threadId,
    );
    const out: AppMessage[] = [];
    for (const r of rows) {
      try {
        out.push(JSON.parse(r.payload_json) as AppMessage);
      } catch {
        /* 跳过坏行 */
      }
    }
    return out;
  } catch {
    return [];
  }
}
