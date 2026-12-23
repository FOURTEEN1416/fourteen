/**
 * 同步引擎（wave9 一致性加固）：出站 outbox 持久化 + 指数退避重试 + 代际竞态守卫。
 *
 * 职责
 * ----
 * - **Outbox**：本地乐观写失败后落库（原生 expo-sqlite，Web / 不可用回落 localStorage），
 *   回网 / 回前台自动 flush；指数退避 1s 起步、翻倍、封顶 30s，达上限置 `failed`，
 *   等待下次启动同步或手动补偿，不静默丢消息。
 * - **Generation（代际）**：每次开始一次拉取自增代际；慢的旧 pull 后返回时若代际已变，
 *   结果直接丢弃，防止旧响应覆盖新 push 的乐观结果（慢请求竞态）。
 *
 * 本模块只做队列与竞态守卫，不直接发请求；发送函数由 `syncPrefs` 注入。
 */

import { Platform } from 'react-native';

// ── 类型 ─────────────────────────────────────────────────────────────

export interface PrefPatch {
  pinned?: boolean;
  muted?: boolean;
  draft?: string;
  alert?: boolean;
  background?: string;
}

export type OutboxKind = 'pref' | 'delete';

export interface OutboxEntry {
  /** 线程 / 角色标识 */
  key: string;
  kind: OutboxKind;
  patch: PrefPatch;
  /** 本地编辑前读到的服务端权威版本号 */
  baseVersion: number;
  attempts: number;
  status: 'pending' | 'failed';
  createdAt: number;
  lastError: string | null;
}

export interface OutboxFlushResult {
  sent: number;
  failed: number;
}

/** 连续失败达该次数后标记 failed，等待补偿。 */
export const OUTBOX_MAX_ATTEMPTS = 5;

const BACKOFF_BASE_MS = 1_000;
const BACKOFF_MAX_MS = 30_000;

/** 指数退避：1s → 2s → 4s …封顶 30s；attempts 从 1 起。 */
export function backoffDelayMs(attempts: number): number {
  const exp = Math.min(Math.max(attempts, 1), 10);
  return Math.min(BACKOFF_BASE_MS * 2 ** (exp - 1), BACKOFF_MAX_MS);
}

// ── 代际守卫 ──────────────────────────────────────────────────────────

let _generation = 0;

/** 开始一次新的拉取前调用；返回新代际号。 */
export function bumpGeneration(): number {
  _generation += 1;
  return _generation;
}

/** 当前代际号；拉取返回后比对，不一致即丢弃旧结果。 */
export function currentGeneration(): number {
  return _generation;
}

// ── 存储抽象 ───────────────────────────────────────────────────────────

export interface OutboxStore {
  list(): Promise<OutboxEntry[]>;
  upsert(entry: OutboxEntry): Promise<void>;
  remove(key: string, kind: OutboxKind): Promise<void>;
}

function entryId(key: string, kind: OutboxKind): string {
  return `${kind}:${key}`;
}

/** 内存实现（测试 / 兜底）。 */
export class MemoryOutboxStore implements OutboxStore {
  private rows: OutboxEntry[] = [];

  async list(): Promise<OutboxEntry[]> {
    return [...this.rows];
  }

  async upsert(entry: OutboxEntry): Promise<void> {
    const id = entryId(entry.key, entry.kind);
    const idx = this.rows.findIndex((r) => entryId(r.key, r.kind) === id);
    if (idx >= 0) this.rows[idx] = entry;
    else this.rows.push(entry);
  }

  async remove(key: string, kind: OutboxKind): Promise<void> {
    const id = entryId(key, kind);
    this.rows = this.rows.filter((r) => entryId(r.key, r.kind) !== id);
  }
}

// ── 持久化实现（sqlite + localStorage 回落） ────────────────────────────

const OUTBOX_TABLE = 'app_sync_outbox';
const DB_NAME = 'agf_prefs.db';
const LS_KEY = 'agf.syncOutbox';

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

function lsRead(): Record<string, OutboxEntry> {
  if (!lsAvailable()) return {};
  try {
    const raw = localStorage.getItem(LS_KEY);
    return raw ? (JSON.parse(raw) as Record<string, OutboxEntry>) : {};
  } catch {
    return {};
  }
}

function lsWrite(value: Record<string, OutboxEntry>): void {
  if (!lsAvailable()) return;
  try {
    localStorage.setItem(LS_KEY, JSON.stringify(value));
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
        `CREATE TABLE IF NOT EXISTS ${OUTBOX_TABLE} (
           id TEXT PRIMARY KEY NOT NULL,
           key TEXT NOT NULL,
           kind TEXT NOT NULL,
           patch_json TEXT NOT NULL DEFAULT '{}',
           base_version INTEGER NOT NULL DEFAULT 0,
           attempts INTEGER NOT NULL DEFAULT 0,
           status TEXT NOT NULL DEFAULT 'pending',
           created_at INTEGER NOT NULL DEFAULT 0,
           last_error TEXT
         )`,
      );
      return db;
    } catch {
      return null;
    }
  })();
  return dbPromise;
}

function rowToEntry(r: Record<string, unknown>): OutboxEntry {
  let patch: PrefPatch = {};
  try {
    patch = JSON.parse(String(r.patch_json ?? '{}')) as PrefPatch;
  } catch {
    patch = {};
  }
  return {
    key: String(r.key ?? ''),
    kind: (r.kind as OutboxKind) ?? 'pref',
    patch,
    baseVersion: Number(r.base_version ?? 0),
    attempts: Number(r.attempts ?? 0),
    status: (r.status as OutboxEntry['status']) ?? 'pending',
    createdAt: Number(r.created_at ?? 0),
    lastError: (r.last_error as string | null) ?? null,
  };
}

/** 持久化 outbox：sqlite 优先，不可用回落 localStorage。 */
export class PersistedOutboxStore implements OutboxStore {
  async list(): Promise<OutboxEntry[]> {
    const db = await getDb();
    if (!db) return Object.values(lsRead());
    try {
      const rows = await db.getAllAsync<Record<string, unknown>>(
        `SELECT * FROM ${OUTBOX_TABLE}`,
      );
      return rows.map(rowToEntry);
    } catch {
      return Object.values(lsRead());
    }
  }

  async upsert(entry: OutboxEntry): Promise<void> {
    const id = entryId(entry.key, entry.kind);
    const patchJson = JSON.stringify(entry.patch ?? {});
    const db = await getDb();
    if (!db) {
      const map = lsRead();
      map[id] = entry;
      lsWrite(map);
      return;
    }
    try {
      await db.runAsync(
        `INSERT INTO ${OUTBOX_TABLE}
           (id, key, kind, patch_json, base_version, attempts, status, created_at, last_error)
         VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
         ON CONFLICT(id) DO UPDATE SET
           patch_json=excluded.patch_json, base_version=excluded.base_version,
           attempts=excluded.attempts, status=excluded.status,
           created_at=excluded.created_at, last_error=excluded.last_error`,
        id,
        entry.key,
        entry.kind,
        patchJson,
        entry.baseVersion,
        entry.attempts,
        entry.status,
        entry.createdAt,
        entry.lastError,
      );
    } catch {
      const map = lsRead();
      map[id] = entry;
      lsWrite(map);
    }
  }

  async remove(key: string, kind: OutboxKind): Promise<void> {
    const id = entryId(key, kind);
    const db = await getDb();
    if (!db) {
      const map = lsRead();
      delete map[id];
      lsWrite(map);
      return;
    }
    try {
      await db.runAsync(`DELETE FROM ${OUTBOX_TABLE} WHERE id = ?`, id);
    } catch {
      const map = lsRead();
      delete map[id];
      lsWrite(map);
    }
  }
}

// ── 队列控制器 ──────────────────────────────────────────────────────────

const realSleep = (ms: number) => new Promise<void>((resolve) => setTimeout(resolve, ms));

export class SyncOutbox {
  constructor(private readonly store: OutboxStore) {}

  async list(): Promise<OutboxEntry[]> {
    return this.store.list();
  }

  /** 入队一条偏好变更；同 key+kind 覆盖为新的 pending。 */
  async enqueuePref(key: string, patch: PrefPatch, baseVersion: number): Promise<void> {
    await this.store.upsert({
      key,
      kind: 'pref',
      patch,
      baseVersion,
      attempts: 0,
      status: 'pending',
      createdAt: Date.now(),
      lastError: null,
    });
  }

  /** 入队一条删除补偿。 */
  async enqueueDelete(key: string): Promise<void> {
    await this.store.upsert({
      key,
      kind: 'delete',
      patch: {},
      baseVersion: 0,
      attempts: 0,
      status: 'pending',
      createdAt: Date.now(),
      lastError: null,
    });
  }

  /**
   * 按入队顺序 flush 待发送条目。
   * sendPref 失败记一次失败并按指数退避等待；达上限置 failed，不阻塞后续条目。
   */
  async flush(
    sendPref: (key: string, patch: PrefPatch, baseVersion: number) => Promise<unknown>,
    sendDelete: (key: string) => Promise<unknown>,
    sleep: (ms: number) => Promise<void> = realSleep,
  ): Promise<OutboxFlushResult> {
    const pending = await this.store.list();
    let sent = 0;
    let failed = 0;
    for (const entry of pending) {
      try {
        if (entry.kind === 'delete') {
          await sendDelete(entry.key);
        } else {
          await sendPref(entry.key, entry.patch, entry.baseVersion);
        }
        await this.store.remove(entry.key, entry.kind);
        sent += 1;
      } catch (err) {
        const attempts = entry.attempts + 1;
        const status: OutboxEntry['status'] =
          attempts >= OUTBOX_MAX_ATTEMPTS ? 'failed' : 'pending';
        const lastError = err instanceof Error ? err.message : String(err);
        await this.store.upsert({ ...entry, attempts, status, lastError });
        failed += 1;
        if (status === 'pending') await sleep(backoffDelayMs(attempts));
      }
    }
    return { sent, failed };
  }

  /** 成功删除后从 outbox 移除对应删除补偿条目。 */
  async removeDelete(key: string): Promise<void> {
    await this.store.remove(key, 'delete');
  }

  /** 把 failed 条目重置为 pending，等待下一轮 flush。 */
  async retryFailed(): Promise<number> {
    const all = await this.store.list();
    let reset = 0;
    for (const entry of all) {
      if (entry.status === 'failed') {
        await this.store.upsert({
          ...entry,
          status: 'pending',
          attempts: 0,
          lastError: null,
        });
        reset += 1;
      }
    }
    return reset;
  }
}

/** 进程内默认 outbox 单例（持久化实现）。 */
let defaultOutbox: SyncOutbox | null = null;

export function getDefaultOutbox(): SyncOutbox {
  if (!defaultOutbox) defaultOutbox = new SyncOutbox(new PersistedOutboxStore());
  return defaultOutbox;
}
