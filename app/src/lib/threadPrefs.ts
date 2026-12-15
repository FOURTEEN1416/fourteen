/**
 * 会话级 UI 偏好（置顶 / 免打扰 / 删除）。
 *
 * 必须持久化：原生端落 expo-sqlite（表 app_thread_prefs），Web 端落 localStorage。
 * 两者接口完全一致；任何一边不可用时另一条路径兜底，绝不退化成「只在内存里」。
 */

import { Platform } from 'react-native';

export interface ThreadPref {
  pinned: boolean;
  muted: boolean;
  hidden: boolean;
}

export type PrefsMap = Record<string, ThreadPref>;

const TABLE = 'app_thread_prefs';
const DB_NAME = 'agf_prefs.db';
const LS_KEY = 'agf.threadPrefs';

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

function readLS(): PrefsMap {
  if (!lsAvailable()) return {};
  try {
    const raw = localStorage.getItem(LS_KEY);
    if (!raw) return {};
    const parsed = JSON.parse(raw) as PrefsMap;
    return parsed && typeof parsed === 'object' ? parsed : {};
  } catch {
    return {};
  }
}

function writeLS(map: PrefsMap): void {
  if (!lsAvailable()) return;
  try {
    localStorage.setItem(LS_KEY, JSON.stringify(map));
  } catch {
    /* 隐私模式：静默，不影响页面 */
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
           pinned INTEGER NOT NULL DEFAULT 0,
           muted INTEGER NOT NULL DEFAULT 0,
           hidden INTEGER NOT NULL DEFAULT 0,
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

/** 读全部偏好；原生走 sqlite，Web（或 sqlite 不可用）走 localStorage。 */
export async function loadPrefs(): Promise<PrefsMap> {
  const db = await getDb();
  if (!db) return readLS();
  try {
    const rows = await db.getAllAsync<{
      thread_id: string;
      pinned: number;
      muted: number;
      hidden: number;
    }>(`SELECT thread_id, pinned, muted, hidden FROM ${TABLE}`);
    const out: PrefsMap = {};
    for (const r of rows) {
      out[r.thread_id] = {
        pinned: Boolean(r.pinned),
        muted: Boolean(r.muted),
        hidden: Boolean(r.hidden),
      };
    }
    // 原生库为空但本地存过（例如旧版本/降级期）：迁移一次
    if (rows.length === 0) {
      const ls = readLS();
      const keys = Object.keys(ls);
      if (keys.length > 0) {
        for (const k of keys) await setPref(k, ls[k]);
        return ls;
      }
    }
    return out;
  } catch {
    return readLS();
  }
}

/** 写一条偏好（部分字段），返回写入后的完整值。 */
export async function setPref(threadId: string, patch: Partial<ThreadPref>): Promise<ThreadPref> {
  const current = (await loadPrefs())[threadId] ?? { pinned: false, muted: false, hidden: false };
  const next: ThreadPref = { ...current, ...patch };
  const db = await getDb();
  if (!db) {
    const map = readLS();
    map[threadId] = next;
    writeLS(map);
    return next;
  }
  try {
    await db.runAsync(
      `INSERT INTO ${TABLE} (thread_id, pinned, muted, hidden, updated_at)
       VALUES (?, ?, ?, ?, ?)
       ON CONFLICT(thread_id) DO UPDATE SET
         pinned = excluded.pinned, muted = excluded.muted,
         hidden = excluded.hidden, updated_at = excluded.updated_at`,
      threadId,
      next.pinned ? 1 : 0,
      next.muted ? 1 : 0,
      next.hidden ? 1 : 0,
      Date.now(),
    );
  } catch {
    const map = readLS();
    map[threadId] = next;
    writeLS(map);
  }
  return next;
}

/** 清掉一条偏好（恢复默认）。 */
export async function clearPref(threadId: string): Promise<void> {
  const db = await getDb();
  if (!db) {
    const map = readLS();
    delete map[threadId];
    writeLS(map);
    return;
  }
  try {
    await db.runAsync(`DELETE FROM ${TABLE} WHERE thread_id = ?`, threadId);
  } catch {
    const map = readLS();
    delete map[threadId];
    writeLS(map);
  }
}

export const DEFAULT_PREF: ThreadPref = { pinned: false, muted: false, hidden: false };