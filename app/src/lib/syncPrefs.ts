/**
 * 多端同步客户端（P1-11 / wave9 一致性加固）：会话偏好（置顶 / 免打扰 / 草稿 / 提醒 / 背景）
 * 与头像覆盖上云。
 *
 * 同步策略
 * --------
 * - 启动 / 回前台先 flush 出站 outbox（本地失败待发的变更补偿上行），再拉取远端合并；
 * - 合并按服务端权威 `version` 比较：远端版本更新才覆盖本地；本地 `dirty`（未上行）的
 *   条目不被旧远端值清掉；远端墓碑（`deleted: true`）删除本地镜像行，防止旧行复活；
 * - 本地变更 debounce 1s 乐观落本地；上行失败入持久化 outbox，回网 / 回前台按指数退避重试；
 * - 慢 pull 竞态：每次拉取自增 generation，返回时代际已变则丢弃旧结果；
 * - 头像：本地未上传成功的新头像（dirty）不被远端旧映射覆盖。
 *
 * 本模块只做数据与同步，不渲染界面；草稿输入框 hook 见 useServerDraft.ts。
 */

import { Platform } from 'react-native';

import { request } from '../api/client';
import { primePrefs, setPref } from './threadPrefs';
import {
  bumpGeneration,
  currentGeneration,
  getDefaultOutbox,
  type PrefPatch,
} from './syncEngine';

const V1 = '/api/app/v1';

// ── 类型 ─────────────────────────────────────────────────────────────

export interface ServerThreadPref {
  thread_id: string;
  pinned?: boolean;
  muted?: boolean;
  draft?: string | null;
  /** 线程级提醒开关（默认开） */
  alert?: boolean;
  /** 聊天背景预设 id（空串＝默认纸面） */
  background?: string;
  updated_at: number;
  /** 服务端权威版本号（wave9） */
  version?: number;
  /** 墓碑：该行已被删除，各端应清本地缓存 */
  deleted?: boolean;
  /** 陈旧写回执：本地 base_version 落后于服务端当前版本 */
  stale?: boolean;
}

export interface LocalPrefRow {
  pinned: boolean;
  muted: boolean;
  draft: string;
  alert: boolean;
  background: string;
  updated_at: number;
  /** 本地最后一次已知的服务端权威版本号 */
  version: number;
  /** 本地有尚未上行成功的编辑 */
  dirty: boolean;
  /** 本次乐观编辑所基于的服务端版本号 */
  baseVersion: number;
}

export type PrefMirror = Record<string, LocalPrefRow>;

export interface ServerAvatar {
  character_id: string;
  media_id: string;
  version?: number;
  deleted?: boolean;
}

interface LocalAvatar {
  media_id: string;
  version: number;
  dirty: boolean;
  updated_at: number;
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

// 进程内 L1 镜像：sqlite / localStorage 不可用（Web 回落、测试环境）时兜底，
// 也保证会话内 dirty 编辑不被异步持久化回读覆盖。
let prefCache: PrefMirror | null = null;
let avatarCache: Record<string, LocalAvatar> | null = null;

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
           updated_at INTEGER NOT NULL DEFAULT 0,
           version INTEGER NOT NULL DEFAULT 0,
           dirty INTEGER NOT NULL DEFAULT 0,
           base_version INTEGER NOT NULL DEFAULT 0
         )`,
      );
      // 老库补列（wave9：版本号 / 脏标记 / 基线版本），幂等。
      for (const ddl of [
        `ALTER TABLE ${TABLE} ADD COLUMN version INTEGER NOT NULL DEFAULT 0`,
        `ALTER TABLE ${TABLE} ADD COLUMN dirty INTEGER NOT NULL DEFAULT 0`,
        `ALTER TABLE ${TABLE} ADD COLUMN base_version INTEGER NOT NULL DEFAULT 0`,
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
           updated_at INTEGER NOT NULL DEFAULT 0,
           version INTEGER NOT NULL DEFAULT 0,
           dirty INTEGER NOT NULL DEFAULT 0
         )`,
      );
      for (const ddl of [
        `ALTER TABLE ${AVATAR_TABLE} ADD COLUMN version INTEGER NOT NULL DEFAULT 0`,
        `ALTER TABLE ${AVATAR_TABLE} ADD COLUMN dirty INTEGER NOT NULL DEFAULT 0`,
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

function rowFromRemote(r: ServerThreadPref, fallback?: LocalPrefRow): LocalPrefRow {
  return {
    pinned: Boolean(r.pinned),
    muted: Boolean(r.muted),
    draft: r.draft ?? '',
    alert: r.alert === undefined || r.alert === null ? true : Boolean(r.alert),
    background: typeof r.background === 'string' ? r.background : '',
    updated_at: r.updated_at,
    version: r.version ?? fallback?.version ?? 0,
    dirty: false,
    baseVersion: r.version ?? fallback?.baseVersion ?? 0,
  };
}

/** 读本地偏好镜像（进程内 L1 → sqlite → localStorage）。 */
export async function loadLocalMirror(): Promise<PrefMirror> {
  if (prefCache) return { ...prefCache };
  const db = await getDb();
  let out: PrefMirror;
  if (!db) {
    out = lsRead<PrefMirror>(LS_PREF_KEY);
  } else {
    try {
      const rows = await db.getAllAsync<{
        thread_id: string;
        pinned: number;
        muted: number;
        draft: string;
        alert: number;
        background: string;
        updated_at: number;
        version: number;
        dirty: number;
        base_version: number;
      }>(
        `SELECT thread_id, pinned, muted, draft, alert, background, updated_at,
                version, dirty, base_version FROM ${TABLE}`,
      );
      out = {};
      for (const r of rows) {
        out[r.thread_id] = {
          pinned: Boolean(r.pinned),
          muted: Boolean(r.muted),
          draft: r.draft ?? '',
          alert: r.alert === undefined || r.alert === null ? true : Boolean(r.alert),
          background: r.background ?? '',
          updated_at: r.updated_at ?? 0,
          version: r.version ?? 0,
          dirty: r.dirty === 1,
          baseVersion: r.base_version ?? 0,
        };
      }
    } catch {
      out = lsRead<PrefMirror>(LS_PREF_KEY);
    }
  }
  prefCache = out;
  return { ...out };
}

export async function upsertLocalRow(threadId: string, row: LocalPrefRow): Promise<void> {
  if (!prefCache) prefCache = {};
  prefCache[threadId] = row;
  const db = await getDb();
  if (!db) {
    const map = lsRead<PrefMirror>(LS_PREF_KEY);
    map[threadId] = row;
    lsWrite(LS_PREF_KEY, map);
    return;
  }
  try {
    await db.runAsync(
      `INSERT INTO ${TABLE} (thread_id, pinned, muted, draft, alert, background,
         updated_at, version, dirty, base_version)
       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
       ON CONFLICT(thread_id) DO UPDATE SET
         pinned = excluded.pinned, muted = excluded.muted,
         draft = excluded.draft, alert = excluded.alert,
         background = excluded.background, updated_at = excluded.updated_at,
         version = excluded.version, dirty = excluded.dirty,
         base_version = excluded.base_version`,
      threadId,
      row.pinned ? 1 : 0,
      row.muted ? 1 : 0,
      row.draft,
      row.alert ? 1 : 0,
      row.background,
      row.updated_at,
      row.version,
      row.dirty ? 1 : 0,
      row.baseVersion,
    );
  } catch {
    const map = lsRead<PrefMirror>(LS_PREF_KEY);
    map[threadId] = row;
    lsWrite(LS_PREF_KEY, map);
  }
}

/** 删除本地镜像行（sqlite + localStorage 回落）；删不掉不抛错。 */
async function deleteLocalRow(threadId: string): Promise<void> {
  if (prefCache) delete prefCache[threadId];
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

// ── LWW / 版本合并（纯函数，便于测试） ──────────────────────────────────

/**
 * 版本合并：远端墓碑删除本地行；远端版本更新才覆盖本地。
 * 本地 `dirty`（未上行成功）的条目不被基线版本相同或更旧的远端值覆盖；
 * 远端缺失的本地条目不删除（本机未上行的改动不能被清掉）。
 */
export function mergeLWW(local: PrefMirror, remote: ServerThreadPref[]): PrefMirror {
  const out: PrefMirror = { ...local };
  for (const r of remote) {
    if (!r?.thread_id) continue;
    if (r.deleted) {
      delete out[r.thread_id];
      continue;
    }
    const l = out[r.thread_id];
    const rVersion = r.version ?? 0;
    if (!l) {
      out[r.thread_id] = rowFromRemote(r);
      continue;
    }
    if (l.dirty && rVersion <= l.baseVersion) continue;
    // 版本号优先；版本相等（含老镜像都为 0）时回退 updated_at 确定性 LWW。
    const newer =
      rVersion > l.version ||
      (rVersion === l.version && r.updated_at >= l.updated_at);
    if (newer) {
      out[r.thread_id] = rowFromRemote(r, l);
    }
  }
  return out;
}

// ── 远端读取 / 上行 ───────────────────────────────────────────────────

function unwrapThreads(data: unknown): ServerThreadPref[] {
  if (Array.isArray(data)) return data as ServerThreadPref[];
  if (data && typeof data === 'object') {
    const items = (data as { items?: ServerThreadPref[] }).items;
    return Array.isArray(items) ? items : [];
  }
  return [];
}

/** 拉取远端线程偏好；传 since_version 走增量（含墓碑），不传为全量。 */
export async function fetchServerThreads(sinceVersion?: number): Promise<ServerThreadPref[]> {
  const query = sinceVersion === undefined ? undefined : { since_version: String(sinceVersion) };
  const data = await request<unknown>(`${V1}/sync/threads`, { query });
  return unwrapThreads(data);
}

/** 合并远端到本地镜像，并回写 threadPrefs 供现有置顶 / 免打扰 UI 读取。 */
export async function pullAndMergePrefs(sinceVersion?: number): Promise<PrefMirror> {
  const gen = bumpGeneration();
  const local = await loadLocalMirror();
  // 未显式指定增量基线时，按本地镜像已知最大版本走增量；空镜像为 0，等同全量。
  const baseline = sinceVersion ?? Math.max(0, ...Object.values(local).map((r) => r.version));
  // 先补偿上次失败的待上行变更，再拉取，避免拉到旧值。
  await flushOutbox().catch(() => undefined);

  const remote = await fetchServerThreads(baseline || undefined);
  // 慢 pull 竞态：等待期间代际已变（有新 push / 新拉取），丢弃旧结果。
  if (currentGeneration() !== gen) return local;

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

export type ThreadPatch = PrefPatch;

/** 线程本地编辑的代际计数：上行回执时若已有更新的本地编辑，不清 dirty。 */
const dirtyEpochs = new Map<string, number>();

function nextEpoch(threadId: string): number {
  const next = (dirtyEpochs.get(threadId) ?? 0) + 1;
  dirtyEpochs.set(threadId, next);
  return next;
}

/**
 * 立即上行一条偏好变更（不经 debounce）。
 * 回执权威版本号；失败抛错由调用方入 outbox 补偿。
 */
export async function pushThreadPref(
  threadId: string,
  patch: ThreadPatch,
  baseVersion: number,
): Promise<{ version: number; stale: boolean } | null> {
  const data = await request<unknown>(`${V1}/sync/threads/${encodeURIComponent(threadId)}`, {
    method: 'PUT',
    body: { ...patch, updated_at: Date.now(), base_version: baseVersion },
  });
  const t = (data as { thread?: ServerThreadPref })?.thread;
  if (!t) return null;
  return { version: t.version ?? 0, stale: Boolean(t.stale) };
}

/** 上行成功后回写本地镜像版本；期间有更新本地编辑则保留 dirty。 */
async function ackLocalRow(
  threadId: string,
  epoch: number,
  resp: { version: number; stale: boolean } | null,
): Promise<void> {
  const local = await loadLocalMirror();
  const row = local[threadId];
  if (!row) return;
  if (dirtyEpochs.get(threadId) !== epoch) return; // 已有更新的本地编辑
  const version = resp?.version ?? row.version;
  await upsertLocalRow(threadId, {
    ...row,
    version,
    baseVersion: version,
    dirty: false,
  });
}

// ── outbox 补偿 ────────────────────────────────────────────────────────

/**
 * flush 待上行的偏好 / 删除补偿；逐条独立成败，不抛错。
 * 返回发送 / 失败计数。
 */
export async function flushOutbox(): Promise<{ sent: number; failed: number }> {
  const outbox = getDefaultOutbox();
  return outbox.flush(
    async (key, patch, baseVersion) => {
      const resp = await pushThreadPref(key, patch, baseVersion);
      await ackLocalRow(key, dirtyEpochs.get(key) ?? 0, resp);
    },
    async (key) => {
      await request(`${V1}/sync/threads/${encodeURIComponent(key)}`, { method: 'DELETE' });
      await deleteLocalRow(key);
    },
  );
}

/**
 * 删除服务端 + 本地的会话偏好（不清聊天记录）。
 *
 * - 成功：取消该线程待上行的 timer，删本地镜像行，返回 true；
 * - 失败：不抛错不阻塞，记入持久化 outbox，留待回网 / 回前台补偿，返回 false。
 */
export async function deleteThreadPrefs(threadId: string): Promise<boolean> {
  if (!threadId) return false;
  clearThreadSyncTimer(threadId);
  try {
    await request(`${V1}/sync/threads/${encodeURIComponent(threadId)}`, { method: 'DELETE' });
  } catch {
    await getDefaultOutbox().enqueueDelete(threadId);
    return false;
  }
  await deleteLocalRow(threadId);
  await getDefaultOutbox().removeDelete(threadId).catch(() => undefined);
  return true;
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

/** 乐观落本地（L1 缓存 + 异步持久化），返回待上行的本地行。 */
function applyLocalPatch(threadId: string, patch: ThreadPatch): LocalPrefRow {
  const prev = prefCache?.[threadId];
  const nextRow: LocalPrefRow = {
    pinned: patch.pinned ?? prev?.pinned ?? false,
    muted: patch.muted ?? prev?.muted ?? false,
    draft: patch.draft ?? prev?.draft ?? '',
    alert: patch.alert ?? prev?.alert ?? true,
    background: patch.background ?? prev?.background ?? '',
    updated_at: Date.now(),
    version: prev?.version ?? 0,
    dirty: true,
    baseVersion: prev?.baseVersion ?? prev?.version ?? 0,
  };
  void upsertLocalRow(threadId, nextRow);
  return nextRow;
}

/**
 * 本地变更 debounce 1s 乐观落本地再上行；同一线程多次变更只发最后一次。
 * 上行失败入持久化 outbox，不回滚本地（下次变更 / 回网再重试）。
 */
export function queueThreadSync(threadId: string, patch: ThreadPatch): void {
  if (!threadId) return;
  const epoch = nextEpoch(threadId);
  const nextRow = applyLocalPatch(threadId, patch);

  const existing = timers.get(threadId);
  if (existing) clearTimeout(existing);
  const timer = setTimeout(() => {
    timers.delete(threadId);
    const baseVersion = nextRow.baseVersion;
    void (async () => {
      try {
        const resp = await pushThreadPref(threadId, patch, baseVersion);
        await ackLocalRow(threadId, epoch, resp);
      } catch {
        await getDefaultOutbox().enqueuePref(threadId, patch, baseVersion);
      }
    })();
  }, 1000);
  timers.set(threadId, timer);
}

// ── 头像同步 ──────────────────────────────────────────────────────────

function unwrapAvatars(data: unknown): ServerAvatar[] {
  if (Array.isArray(data)) return data as ServerAvatar[];
  if (data && typeof data === 'object') {
    const items = (data as { items?: ServerAvatar[] }).items;
    return Array.isArray(items) ? items : [];
  }
  return [];
}

/** 拉取远端头像映射（character_id → media_id）。 */
export async function fetchServerAvatars(sinceVersion?: number): Promise<ServerAvatar[]> {
  const query = sinceVersion === undefined ? undefined : { since_version: String(sinceVersion) };
  const data = await request<unknown>(`${V1}/sync/avatars`, { query });
  return unwrapAvatars(data);
}

async function loadLocalAvatars(): Promise<Record<string, LocalAvatar>> {
  if (avatarCache) return { ...avatarCache };
  const db = await getDb();
  let out: Record<string, LocalAvatar>;
  if (!db) {
    out = lsRead<Record<string, LocalAvatar>>(LS_AVATAR_KEY);
  } else {
    try {
      const rows = await db.getAllAsync<{
        character_id: string;
        media_id: string;
        updated_at: number;
        version: number;
        dirty: number;
      }>(
        `SELECT character_id, media_id, updated_at, version, dirty FROM ${AVATAR_TABLE}`,
      );
      out = {};
      for (const r of rows) {
        out[r.character_id] = {
          media_id: r.media_id ?? '',
          version: r.version ?? 0,
          dirty: r.dirty === 1,
          updated_at: r.updated_at ?? 0,
        };
      }
    } catch {
      out = lsRead<Record<string, LocalAvatar>>(LS_AVATAR_KEY);
    }
  }
  avatarCache = out;
  return { ...out };
}

async function upsertLocalAvatar(cid: string, row: LocalAvatar): Promise<void> {
  if (!avatarCache) avatarCache = {};
  avatarCache[cid] = row;
  const db = await getDb();
  if (!db) {
    const map = lsRead<Record<string, LocalAvatar>>(LS_AVATAR_KEY);
    map[cid] = row;
    lsWrite(LS_AVATAR_KEY, map);
    return;
  }
  try {
    await db.runAsync(
      `INSERT INTO ${AVATAR_TABLE} (character_id, media_id, updated_at, version, dirty)
       VALUES (?, ?, ?, ?, ?)
       ON CONFLICT(character_id) DO UPDATE SET
         media_id = excluded.media_id, updated_at = excluded.updated_at,
         version = excluded.version, dirty = excluded.dirty`,
      cid,
      row.media_id,
      row.updated_at,
      row.version,
      row.dirty ? 1 : 0,
    );
  } catch {
    const map = lsRead<Record<string, LocalAvatar>>(LS_AVATAR_KEY);
    map[cid] = row;
    lsWrite(LS_AVATAR_KEY, map);
  }
}

/** 本地 portrait 变更后上行头像映射；本地先标 dirty，回执后清除。 */
export async function pushAvatar(characterId: string, mediaId: string): Promise<void> {
  if (!characterId) return;
  await upsertLocalAvatar(characterId, {
    media_id: mediaId,
    version: 0,
    dirty: true,
    updated_at: Date.now(),
  });
  try {
    const data = await request<unknown>(`${V1}/sync/avatars`, {
      method: 'PUT',
      body: { character_id: characterId, media_id: mediaId },
    });
    const av = (data as { avatars?: ServerAvatar[] })?.avatars?.[0];
    await upsertLocalAvatar(characterId, {
      media_id: mediaId,
      version: av?.version ?? 0,
      dirty: false,
      updated_at: Date.now(),
    });
  } catch {
    // 保留 dirty：远端旧映射不得覆盖本机尚未上传成功的新头像。
  }
}

/** 启动拉取头像并落本地镜像；返回 character_id → media_id 映射。 */
export async function pullAndMergeAvatars(sinceVersion?: number): Promise<Record<string, string>> {
  const local = await loadLocalAvatars();
  const baseline = sinceVersion ?? Math.max(0, ...Object.values(local).map((a) => a.version));
  const remote = await fetchServerAvatars(baseline || undefined);
  const out: Record<string, string> = {};
  for (const a of remote) {
    if (!a?.character_id) continue;
    const mine = local[a.character_id];
    // 本机有未上传成功的新头像（dirty）：不被远端旧映射覆盖。
    if (mine?.dirty) {
      out[a.character_id] = mine.media_id;
      continue;
    }
    out[a.character_id] = a.media_id ?? '';
    await upsertLocalAvatar(a.character_id, {
      media_id: a.media_id ?? '',
      version: a.version ?? 0,
      dirty: false,
      updated_at: Date.now(),
    });
  }
  // 本地 dirty 头像继续保留在镜像里。
  for (const [cid, mine] of Object.entries(local)) {
    if (mine.dirty && !out[cid]) out[cid] = mine.media_id;
  }
  return out;
}
