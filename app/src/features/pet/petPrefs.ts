/**
 * 桌宠偏好持久化（与 threadPrefs 同一套回落链）。
 *
 * 原生落 expo-sqlite（表 app_pet_prefs，单行 id=pet）；Web / sqlite 不可用回落 localStorage。
 * 两条路径接口一致；任何一边失败都不抛错，退到内存默认值，绝不假持久化。
 */

import { Platform } from 'react-native';

import { DEFAULT_PET_PREFS, normalizePetPrefs, type PetPrefs } from './petLogic';

const TABLE = 'app_pet_prefs';
const DB_NAME = 'agf_prefs.db';
const LS_KEY = 'agf.petPrefs';
const ROW_ID = 'pet';

type SqlDb = {
  execAsync: (sql: string) => Promise<unknown>;
  getFirstAsync: <T>(sql: string, ...args: unknown[]) => Promise<T | null>;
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

function readLS(): PetPrefs {
  if (!lsAvailable()) return DEFAULT_PET_PREFS;
  try {
    const raw = localStorage.getItem(LS_KEY);
    return raw ? normalizePetPrefs(JSON.parse(raw) as Partial<PetPrefs>) : DEFAULT_PET_PREFS;
  } catch {
    return DEFAULT_PET_PREFS;
  }
}

function writeLS(prefs: PetPrefs): void {
  if (!lsAvailable()) return;
  try {
    localStorage.setItem(LS_KEY, JSON.stringify(prefs));
  } catch {
    /* 隐私模式：静默，不阻塞 UI */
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
           id TEXT PRIMARY KEY NOT NULL,
           enabled INTEGER NOT NULL DEFAULT 0,
           minimized INTEGER NOT NULL DEFAULT 0,
           mood TEXT NOT NULL DEFAULT 'idle',
           line TEXT NOT NULL DEFAULT '',
           pos_x REAL NOT NULL DEFAULT 0,
           pos_y REAL NOT NULL DEFAULT 0,
           system_overlay INTEGER NOT NULL DEFAULT 0,
           updated_at INTEGER NOT NULL DEFAULT 0
         )`,
      );
      // 旧表缺 system_overlay 列：补一次列（已存在则静默忽略）。
      try {
        await db.execAsync(`ALTER TABLE ${TABLE} ADD COLUMN system_overlay INTEGER NOT NULL DEFAULT 0`);
      } catch {
        /* 列已存在：忽略 */
      }
      return db;
    } catch {
      return null;
    }
  })();
  return dbPromise;
}

interface Row {
  enabled: number;
  minimized: number;
  mood: string;
  line: string;
  pos_x: number;
  pos_y: number;
  system_overlay?: number | null;
}

function rowToPrefs(row: Row | null | undefined): PetPrefs {
  if (!row) return DEFAULT_PET_PREFS;
  return normalizePetPrefs({
    enabled: Boolean(row.enabled),
    minimized: Boolean(row.minimized),
    state: row.mood as PetPrefs['state'],
    line: row.line,
    position: { x: Number(row.pos_x) || 0, y: Number(row.pos_y) || 0 },
    systemOverlay: Boolean(row.system_overlay ?? 0),
  });
}

/** 读桌宠偏好；原生 sqlite 优先，失败回落 localStorage / 默认值。 */
export async function loadPetPrefs(): Promise<PetPrefs> {
  const db = await getDb();
  if (!db) return readLS();
  try {
    const row = await db.getFirstAsync<Row>(
      `SELECT enabled, minimized, mood, line, pos_x, pos_y, system_overlay FROM ${TABLE} WHERE id = ?`,
      ROW_ID,
    );
    return rowToPrefs(row);
  } catch {
    return readLS();
  }
}

/** 合并补丁并落库；返回写入后的完整偏好。落库失败回落 LS，不抛错。 */
export async function savePetPrefs(patch: Partial<PetPrefs>): Promise<PetPrefs> {
  const current = await loadPetPrefs();
  const next = normalizePetPrefs({ ...current, ...patch });
  const db = await getDb();
  if (!db) {
    writeLS(next);
    return next;
  }
  try {
    await db.runAsync(
      `INSERT INTO ${TABLE} (id, enabled, minimized, mood, line, pos_x, pos_y, system_overlay, updated_at)
       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
       ON CONFLICT(id) DO UPDATE SET
         enabled = excluded.enabled, minimized = excluded.minimized,
         mood = excluded.mood, line = excluded.line,
         pos_x = excluded.pos_x, pos_y = excluded.pos_y,
         system_overlay = excluded.system_overlay,
         updated_at = excluded.updated_at`,
      ROW_ID,
      next.enabled ? 1 : 0,
      next.minimized ? 1 : 0,
      next.state,
      next.line,
      next.position.x,
      next.position.y,
      next.systemOverlay ? 1 : 0,
      Date.now(),
    );
  } catch {
    writeLS(next);
  }
  return next;
}
