/**
 * 线程 ↔ session 绑定（P0-1/B03）。
 *
 * 为什么必须本地持久化
 * --------------------
 * 单聊失忆的根因是「每轮都换 session」。服务端现在按
 * `(user_id, direct, cid)` 做长期绑定，冷启动会把 `threads[]` 下发；
 * App 把它落盘，发消息时带上 `session_id`，服务端就能校验归属并复用同一会话。
 *
 * 落盘位置与 threadPrefs 一致：原生 expo-sqlite（表 app_thread_session），
 * Web 落 localStorage；任一不可用另一条兜底，绝不退化成「只在内存里」。
 */

import { Platform } from 'react-native';

import type { ThreadSession } from '../shared/contracts';

const TABLE = 'app_thread_session';
const DB_NAME = 'agf_prefs.db';
const LS_KEY = 'agf.threadSessions';

type SqlDb = {
  execAsync: (sql: string) => Promise<unknown>;
  getAllAsync: <T>(sql: string, ...args: unknown[]) => Promise<T[]>;
  runAsync: (sql: string, ...args: unknown[]) => Promise<unknown>;
};

type SessionMap = Record<string, string>;

let dbPromise: Promise<SqlDb | null> | null = null;

/** 进程内镜像：发消息时同步取用，避免每轮都查库 */
let cache: SessionMap = {};

function lsAvailable(): boolean {
  try {
    return typeof localStorage !== 'undefined';
  } catch {
    return false;
  }
}

function readLS(): SessionMap {
  if (!lsAvailable()) return {};
  try {
    const raw = localStorage.getItem(LS_KEY);
    if (!raw) return {};
    const parsed = JSON.parse(raw) as SessionMap;
    return parsed && typeof parsed === 'object' ? parsed : {};
  } catch {
    return {};
  }
}

function writeLS(map: SessionMap): void {
  if (!lsAvailable()) return;
  try {
    localStorage.setItem(LS_KEY, JSON.stringify(map));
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
        `CREATE TABLE IF NOT EXISTS ${TABLE} (
           thread_id TEXT PRIMARY KEY NOT NULL,
           session_id TEXT NOT NULL,
           updated_at INTEGER NOT NULL DEFAULT 0
         )`,
      );
      return db;
    } catch {
      return null;
    }
  })();
  return dbPromise;
}

/** 冷启动：把服务端下发的 threads[] 落盘并刷新内存镜像。 */
export async function hydrateSessions(threads: ThreadSession[] | undefined): Promise<SessionMap> {
  const incoming: SessionMap = {};
  for (const t of threads ?? []) {
    if (t?.thread_id && t?.session_id) incoming[t.thread_id] = t.session_id;
  }
  if (Object.keys(incoming).length === 0) {
    cache = { ...readLS(), ...cache };
    return cache;
  }
  cache = { ...cache, ...incoming };
  const db = await getDb();
  if (!db) {
    writeLS(cache);
    return cache;
  }
  try {
    for (const [threadId, sessionId] of Object.entries(incoming)) {
      await db.runAsync(
        `INSERT INTO ${TABLE} (thread_id, session_id, updated_at)
         VALUES (?, ?, ?)
         ON CONFLICT(thread_id) DO UPDATE SET
           session_id = excluded.session_id, updated_at = excluded.updated_at`,
        threadId,
        sessionId,
        Date.now(),
      );
    }
  } catch {
    writeLS(cache);
  }
  return cache;
}

/** 本地读一次（启动时如果还没 hydrate 过，用它兜底）。 */
export async function loadSessions(): Promise<SessionMap> {
  if (Object.keys(cache).length > 0) return cache;
  const db = await getDb();
  if (!db) {
    cache = readLS();
    return cache;
  }
  try {
    const rows = await db.getAllAsync<{ thread_id: string; session_id: string }>(
      `SELECT thread_id, session_id FROM ${TABLE}`,
    );
    const out: SessionMap = {};
    for (const r of rows) out[r.thread_id] = r.session_id;
    cache = { ...out, ...readLS() };
  } catch {
    cache = readLS();
  }
  return cache;
}

/** 同步取：发送路径用（内存镜像已就绪时零成本）。 */
export function sessionOf(threadId: string): string {
  return cache[threadId] ?? '';
}

/** 写入/纠正一个线程的 session（ack/done 回传、reset 后都要更新）。 */
export async function rememberSession(threadId: string, sessionId: string): Promise<void> {
  if (!threadId || !sessionId) return;
  if (cache[threadId] === sessionId) return;
  cache = { ...cache, [threadId]: sessionId };
  const db = await getDb();
  if (!db) {
    writeLS(cache);
    return;
  }
  try {
    await db.runAsync(
      `INSERT INTO ${TABLE} (thread_id, session_id, updated_at)
       VALUES (?, ?, ?)
       ON CONFLICT(thread_id) DO UPDATE SET
         session_id = excluded.session_id, updated_at = excluded.updated_at`,
      threadId,
      sessionId,
      Date.now(),
    );
  } catch {
    writeLS(cache);
  }
}

/** 单聊线程 id 的规范写法，避免各处拼字符串拼错。 */
export const directThreadId = (cid: string) => `chat:${cid}`;
export const groupThreadId = (roomId: string) => `group:${roomId}`;