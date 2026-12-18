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
  /** 线程级提醒：新消息要不要弹提醒（与全局推送开关分开，默认开）。 */
  alert: boolean;
  /** 聊天背景预设 id（浅色纸感）；空串＝默认纸面。 */
  background: string;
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
           alert INTEGER NOT NULL DEFAULT 1,
           background TEXT NOT NULL DEFAULT '',
           updated_at INTEGER NOT NULL DEFAULT 0
         )`,
      );
      // 1.8.0 老库补列：提醒 / 聊天背景（幂等，已存在时忽略错误）
      for (const ddl of [
        `ALTER TABLE ${TABLE} ADD COLUMN alert INTEGER NOT NULL DEFAULT 1`,
        `ALTER TABLE ${TABLE} ADD COLUMN background TEXT NOT NULL DEFAULT ''`,
      ]) {
        try {
          await db.execAsync(ddl);
        } catch {
          /* 列已存在 */
        }
      }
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
  if (!db) {
    const ls = readLS();
    cache = { ...(cache ?? {}), ...ls };
    return ls;
  }
  try {
    const rows = await db.getAllAsync<{
      thread_id: string;
      pinned: number;
      muted: number;
      hidden: number;
      alert: number;
      background: string;
    }>(`SELECT thread_id, pinned, muted, hidden, alert, background FROM ${TABLE}`);
    const out: PrefsMap = {};
    for (const r of rows) {
      out[r.thread_id] = normalizePref({
        pinned: Boolean(r.pinned),
        muted: Boolean(r.muted),
        hidden: Boolean(r.hidden),
        alert: r.alert === undefined || r.alert === null ? true : Boolean(r.alert),
        background: r.background ?? '',
      });
    }
    cache = { ...(cache ?? {}), ...out };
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
    const ls = readLS();
    cache = { ...(cache ?? {}), ...ls };
    return ls;
  }
}

/** 写一条偏好（部分字段），返回写入后的完整值。 */
export async function setPref(threadId: string, patch: Partial<ThreadPref>): Promise<ThreadPref> {
  const current = normalizePref((cache?.[threadId] ?? (await loadPrefs())[threadId]) ?? undefined);
  const next: ThreadPref = { ...current, ...patch };
  cache = { ...(cache ?? {}), [threadId]: next };
  const db = await getDb();
  if (!db) {
    const map = readLS();
    map[threadId] = next;
    writeLS(map);
    return next;
  }
  try {
    await db.runAsync(
      `INSERT INTO ${TABLE} (thread_id, pinned, muted, hidden, alert, background, updated_at)
       VALUES (?, ?, ?, ?, ?, ?, ?)
       ON CONFLICT(thread_id) DO UPDATE SET
         pinned = excluded.pinned, muted = excluded.muted,
         hidden = excluded.hidden, alert = excluded.alert,
         background = excluded.background, updated_at = excluded.updated_at`,
      threadId,
      next.pinned ? 1 : 0,
      next.muted ? 1 : 0,
      next.hidden ? 1 : 0,
      next.alert ? 1 : 0,
      next.background,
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
  if (cache) {
    const next = { ...cache };
    delete next[threadId];
    cache = next;
  }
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

export const DEFAULT_PREF: ThreadPref = {
  pinned: false,
  muted: false,
  hidden: false,
  alert: true,
  background: '',
};

/** 进程内镜像：通知 Handler / 聊天背景这类同步读取场景用，异步加载时刷新。 */
let cache: PrefsMap | null = null;

function normalizePref(raw: Partial<ThreadPref> | undefined | null): ThreadPref {
  const base = raw ?? {};
  return {
    pinned: Boolean(base.pinned),
    muted: Boolean(base.muted),
    hidden: Boolean(base.hidden),
    alert: base.alert === undefined ? true : Boolean(base.alert),
    background: typeof base.background === 'string' ? base.background : '',
  };
}

/** 同步读取一条偏好（未加载时返回默认值，不阻塞调用方）。 */
export function getPrefSync(threadId: string): ThreadPref {
  if (!threadId) return DEFAULT_PREF;
  const hit = cache?.[threadId];
  return hit ? hit : DEFAULT_PREF;
}

/** 把已加载的偏好灌进进程内镜像（bootstrap / 同步合并后调用）。 */
export function primePrefs(map: PrefsMap): void {
  cache = { ...(cache ?? {}), ...map };
}