/**
 * 多端同步客户端（P1-11）：会话偏好（置顶 / 免打扰 / 草稿）与头像上云。
 *
 * 同步策略
 * --------
 * - 启动拉 GET /sync/threads，与本地镜像按 LWW（last-write-wins）合并：
 *   以 `updated_at` 为准，时间戳相同视为远端胜。
 * - 本地变更 debounce 1s 上行 PUT /sync/threads/{thread_id}；上行失败留待下次变更重试。
 * - 头像：本地 portrait 变更时 PUT /sync/avatars {character_id, media_id}；
 *   其他设备启动拉取覆盖本地镜像（头像字节走服务端媒体地址，见报告限制说明）。
 *
 * 本模块只做数据与同步，不渲染界面；草稿输入框 hook 见 useServerDraft.ts。
 */

import { Platform } from 'react-native';

import { request } from '../api/client';
import { primePrefs, setPref } from './threadPrefs';

const V1 = '/api/app/v1';

// ── 类型 ─────────────────────────────────────────────────────────────

export interface ServerThreadPref {
  thread_id: string;
  pinned: boolean;
  muted: boolean;
  draft?: string | null;
  /** 线程级提醒开关（默认开） */
  alert?: boolean;
  /** 聊天背景预设 id（空串＝默认纸面） */
  background?: string;
  updated_at: number;
}

export interface LocalPrefRow {
  pinned: boolean;
  muted: boolean;
  draft: string;
  alert: boolean;
  background: string;
  updated_at: number;
}

export type PrefMirror = Record<string, LocalPrefRow>;

export interface ServerAvatar {
  character_id: string;
  media_id: string;
}

// ── 本地镜像持久化（sqlite + localStorage 回落） ──────────────────────

const TABLE = 'app_sync_prefs';
const AVATAR_TABLE = 'app_sync_avatars';
const DB_NAME = 'agf_prefs.db';
const LS_PREF_KEY = 'agf.syncPrefs';
const LS_AVATAR_KEY = 'agf.syncAvatars';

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
        `CREATE TABLE IF NOT EXISTS ${TABLE} (
           thread_id TEXT PRIMARY KEY NOT NULL,
           pinned INTEGER NOT NULL DEFAULT 0,
           muted INTEGER NOT NULL DEFAULT 0,
           draft TEXT NOT NULL DEFAULT '',
           alert INTEGER NOT NULL DEFAULT 1,
           background TEXT NOT NULL DEFAULT '',
           updated_at INTEGER NOT NULL DEFAULT 0
         )`,
      );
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
      await db.execAsync(
        `CREATE TABLE IF NOT EXISTS ${AVATAR_TABLE} (
           character_id TEXT PRIMARY KEY NOT NULL,
           media_id TEXT NOT NULL DEFAULT '',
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

/** 读本地偏好镜像。 */
export async function loadLocalMirror(): Promise<PrefMirror> {
  const db = await getDb();
  if (!db) return lsRead<PrefMirror>(LS_PREF_KEY);
  try {
    const rows = await db.getAllAsync<{
      thread_id: string;
      pinned: number;
      muted: number;
      draft: string;
      alert: number;
      background: string;
      updated_at: number;
    }>(`SELECT thread_id, pinned, muted, draft, alert, background, updated_at FROM ${TABLE}`);
    const out: PrefMirror = {};
    for (const r of rows) {
      out[r.thread_id] = {
        pinned: Boolean(r.pinned),
        muted: Boolean(r.muted),
        draft: r.draft ?? '',
        alert: r.alert === undefined || r.alert === null ? true : Boolean(r.alert),
        background: r.background ?? '',
        updated_at: r.updated_at ?? 0,
      };
    }
    return out;
  } catch {
    return lsRead<PrefMirror>(LS_PREF_KEY);
  }
}

export async function upsertLocalRow(threadId: string, row: LocalPrefRow): Promise<void> {
  const db = await getDb();
  if (!db) {
    const map = lsRead<PrefMirror>(LS_PREF_KEY);
    map[threadId] = row;
    lsWrite(LS_PREF_KEY, map);
    return;
  }
  try {
    await db.runAsync(
      `INSERT INTO ${TABLE} (thread_id, pinned, muted, draft, alert, background, updated_at)
       VALUES (?, ?, ?, ?, ?, ?, ?)
       ON CONFLICT(thread_id) DO UPDATE SET
         pinned = excluded.pinned, muted = excluded.muted,
         draft = excluded.draft, alert = excluded.alert,
         background = excluded.background, updated_at = excluded.updated_at`,
      threadId,
      row.pinned ? 1 : 0,
      row.muted ? 1 : 0,
      row.draft,
      row.alert ? 1 : 0,
      row.background,
      row.updated_at,
    );
  } catch {
    const map = lsRead<PrefMirror>(LS_PREF_KEY);
    map[threadId] = row;
    lsWrite(LS_PREF_KEY, map);
  }
}

/** 删除本地镜像行（sqlite + localStorage 回落）；删不掉不抛错。 */
async function deleteLocalRow(threadId: string): Promise<void> {
  const db = await getDb();
  if (!db) {
    const map = lsRead<PrefMirror>(LS_PREF_KEY);
    delete map[threadId];
    lsWrite(LS_PREF_KEY, map);
    return;
  }
  try {
    await db.runAsync(`DELETE FROM ${TABLE} WHERE thread_id = ?`, threadId);
  } catch {
    const map = lsRead<PrefMirror>(LS_PREF_KEY);
    delete map[threadId];
    lsWrite(LS_PREF_KEY, map);
  }
}

// ── LWW 合并（纯函数，便于测试） ──────────────────────────────────────

/**
 * LWW 合并：远端条目 `updated_at >= 本地` 时远端胜；本地更新的条目保留。
 * 远端缺失的本地条目不删除（本机未上行的改动不能被清掉）。
 */
export function mergeLWW(local: PrefMirror, remote: ServerThreadPref[]): PrefMirror {
  const out: PrefMirror = { ...local };
  for (const r of remote) {
    if (!r?.thread_id) continue;
    const l = out[r.thread_id];
    if (!l || r.updated_at >= l.updated_at) {
      out[r.thread_id] = {
        pinned: Boolean(r.pinned),
        muted: Boolean(r.muted),
        draft: r.draft ?? '',
        alert: r.alert === undefined || r.alert === null ? true : Boolean(r.alert),
        background: typeof r.background === 'string' ? r.background : '',
        updated_at: r.updated_at,
      };
    }
  }
  return out;
}

// ── 远端读取 / 上行 ───────────────────────────────────────────────────

function unwrapThreads(data: unknown): ServerThreadPref[] {
  if (Array.isArray(data)) return data as ServerThreadPref[];
  if (data && typeof data === 'object' && Array.isArray((data as { items?: ServerThreadPref[] }).items)) {
    return (data as { items: ServerThreadPref[] }).items;
  }
  return [];
}

/** 启动拉取远端线程偏好。 */
export async function fetchServerThreads(): Promise<ServerThreadPref[]> {
  const data = await request<unknown>(`${V1}/sync/threads`);
  return unwrapThreads(data);
}

/** 合并远端到本地镜像，并回写 threadPrefs 供现有置顶 / 免打扰 UI 读取。 */
export async function pullAndMergePrefs(): Promise<PrefMirror> {
  // 启动同步先补偿上次失败的偏好删除，再做 LWW 合并。
  await flushPendingDeletes();
  const local = await loadLocalMirror();
  const remote = await fetchServerThreads();
  const merged = mergeLWW(local, remote);
  for (const [threadId, row] of Object.entries(merged)) {
    await upsertLocalRow(threadId, row);
    // 回写现有 threadPrefs 存储；hidden 不参与跨端同步，保持原值
    await setPref(threadId, {
      pinned: row.pinned,
      muted: row.muted,
      alert: row.alert,
      background: row.background,
    }).catch(() => undefined);
  }
  primePrefs(
    Object.fromEntries(
      Object.entries(merged).map(([k, v]) => [
        k,
        { pinned: v.pinned, muted: v.muted, hidden: false, alert: v.alert, background: v.background },
      ]),
    ),
  );
  return merged;
}

export interface ThreadPatch {
  pinned?: boolean;
  muted?: boolean;
  draft?: string;
  alert?: boolean;
  background?: string;
}

/** 立即上行一条偏好变更（不经 debounce）。 */
export async function pushThreadPref(threadId: string, patch: ThreadPatch): Promise<void> {
  await request(`${V1}/sync/threads/${encodeURIComponent(threadId)}`, {
    method: 'PUT',
    body: { ...patch, updated_at: Date.now() },
  });
}

/** 上次删除失败、待补偿的线程集合（重启同步 / flush 时重试）。 */
const pendingDeletes = new Set<string>();

/**
 * 删除服务端 + 本地的会话偏好（不清聊天记录）。
 *
 * - 成功：取消该线程待上行的 timer，删本地镜像行，返回 true；
 * - 失败：不抛错不阻塞，记入待重试集合，留待下次启动同步 / {@link flushPendingDeletes}
 *   补偿删除，返回 false。
 */
export async function deleteThreadPrefs(threadId: string): Promise<boolean> {
  if (!threadId) return false;
  clearThreadSyncTimer(threadId);
  try {
    await request(`${V1}/sync/threads/${encodeURIComponent(threadId)}`, { method: 'DELETE' });
  } catch {
    pendingDeletes.add(threadId);
    return false;
  }
  await deleteLocalRow(threadId);
  pendingDeletes.delete(threadId);
  return true;
}

/** 补偿删除：重试上次失败、尚未删掉的会话偏好；逐个独立成败，不抛错。 */
export async function flushPendingDeletes(): Promise<void> {
  if (pendingDeletes.size === 0) return;
  for (const threadId of Array.from(pendingDeletes)) {
    try {
      await request(`${V1}/sync/threads/${encodeURIComponent(threadId)}`, { method: 'DELETE' });
      await deleteLocalRow(threadId);
      pendingDeletes.delete(threadId);
    } catch {
      /* 保留在集合里，下次 flush 再试 */
    }
  }
}

// ── debounce 上行 ────────────────────────────────────────────────────

const timers = new Map<string, ReturnType<typeof setTimeout>>();

/** 取消某线程待上行的 debounce 定时器（卸载 / 登出时调用）。 */
export function clearThreadSyncTimer(threadId: string): void {
  const t = timers.get(threadId);
  if (t) {
    clearTimeout(t);
    timers.delete(threadId);
  }
}

/**
 * 本地变更 debounce 1s 上行；同一线程多次变更只发最后一次。
 * 上行失败不回滚本地（下次变更再重试）。
 */
export function queueThreadSync(threadId: string, patch: ThreadPatch): void {
  if (!threadId) return;
  const existing = timers.get(threadId);
  if (existing) clearTimeout(existing);
  const timer = setTimeout(() => {
    timers.delete(threadId);
    void pushThreadPref(threadId, patch).catch(() => undefined);
  }, 1000);
  timers.set(threadId, timer);
}

// ── 头像同步 ──────────────────────────────────────────────────────────

function unwrapAvatars(data: unknown): ServerAvatar[] {
  if (Array.isArray(data)) return data as ServerAvatar[];
  if (data && typeof data === 'object' && Array.isArray((data as { items?: ServerAvatar[] }).items)) {
    return (data as { items: ServerAvatar[] }).items;
  }
  return [];
}

/** 拉取远端头像映射（character_id → media_id）。 */
export async function fetchServerAvatars(): Promise<ServerAvatar[]> {
  const data = await request<unknown>(`${V1}/sync/avatars`);
  return unwrapAvatars(data);
}

/** 本地 portrait 变更后上行头像映射。 */
export async function pushAvatar(characterId: string, mediaId: string): Promise<void> {
  if (!characterId) return;
  await request(`${V1}/sync/avatars`, {
    method: 'PUT',
    body: { character_id: characterId, media_id: mediaId },
  });
}

/** 启动拉取头像并落本地镜像；返回 character_id → media_id 映射。 */
export async function pullAndMergeAvatars(): Promise<Record<string, string>> {
  const remote = await fetchServerAvatars();
  const out: Record<string, string> = {};
  const db = await getDb();
  for (const a of remote) {
    if (!a?.character_id) continue;
    out[a.character_id] = a.media_id ?? '';
    if (db) {
      try {
        await db.runAsync(
          `INSERT INTO ${AVATAR_TABLE} (character_id, media_id, updated_at)
           VALUES (?, ?, ?)
           ON CONFLICT(character_id) DO UPDATE SET
             media_id = excluded.media_id, updated_at = excluded.updated_at`,
          a.character_id,
          a.media_id ?? '',
          Date.now(),
        );
      } catch {
        /* 落库失败不阻塞返回 */
      }
    } else {
      const map = lsRead<Record<string, string>>(LS_AVATAR_KEY);
      map[a.character_id] = a.media_id ?? '';
      lsWrite(LS_AVATAR_KEY, map);
    }
  }
  return out;
}
