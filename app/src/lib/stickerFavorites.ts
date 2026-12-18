/**
 * 贴纸收藏与自定义贴纸本地持久化（1.8.0 P1-6）。
 *
 * 后端现状（已核实 stickers.py / routes_media.py）：
 * - GET /stickers 只返回内置目录；**没有**收藏端点，也**没有**自定义上传端点；
 * - 因此收藏 / 自定义贴纸只落本机：原生 expo-sqlite，Web（或 sqlite 不可用）localStorage。
 * - 限制：不跨端同步；重装 / 清缓存后收藏丢失；自定义贴纸只能本机预览。
 */

import { Platform } from 'react-native';

/** 自定义贴纸（本机 uri 为 file:// 或 data: base64） */
export interface CustomSticker {
  id: string;
  label: string;
  uri: string;
}

const DB_NAME = 'agf_prefs.db';
const FAV_TABLE = 'app_sticker_favorites';
const CUSTOM_TABLE = 'app_sticker_custom';
const LS_FAV = 'agf.stickerFavorites';
const LS_CUSTOM = 'agf.stickerCustom';

type SqlDb = {
  execAsync: (sql: string) => Promise<unknown>;
  getAllAsync: <T>(sql: string, ...args: unknown[]) => Promise<T[]>;
  runAsync: (sql: string, ...args: unknown[]) => Promise<unknown>;
};

let dbPromise: Promise<SqlDb | null> | null = null;

// ── 纯函数（测试直跑）──────────────────────────────────

/** 切换收藏：已存在移除，不存在追加；返回新列表。 */
export function toggleFavorite(list: string[], id: string): string[] {
  return list.includes(id) ? list.filter((x) => x !== id) : [...list, id];
}

/** 序列化收藏 id 列表；空列表落 '[]'。 */
export function serializeIds(list: string[]): string {
  return JSON.stringify(list);
}

/** 反序列化收藏 id 列表；脏数据回空数组。 */
export function parseIds(raw: string | null): string[] {
  if (!raw) return [];
  try {
    const parsed = JSON.parse(raw) as unknown;
    return Array.isArray(parsed) ? parsed.filter((x): x is string => typeof x === 'string') : [];
  } catch {
    return [];
  }
}

/** 序列化自定义贴纸；脏数据回空数组。 */
export function serializeCustom(list: CustomSticker[]): string {
  return JSON.stringify(list);
}

/** 反序列化自定义贴纸；校验 id / label / uri 字段。 */
export function parseCustom(raw: string | null): CustomSticker[] {
  if (!raw) return [];
  try {
    const parsed = JSON.parse(raw) as unknown;
    if (!Array.isArray(parsed)) return [];
    return parsed.filter(
      (x): x is CustomSticker =>
        typeof x === 'object' &&
        x !== null &&
        typeof (x as CustomSticker).id === 'string' &&
        typeof (x as CustomSticker).label === 'string' &&
        typeof (x as CustomSticker).uri === 'string',
    );
  } catch {
    return [];
  }
}

// ── 存储层：sqlite 原生，localStorage 兜底 ──────────────

function lsAvailable(): boolean {
  try {
    return typeof localStorage !== 'undefined';
  } catch {
    return false;
  }
}

function readLS(key: string): string | null {
  if (!lsAvailable()) return null;
  try {
    return localStorage.getItem(key);
  } catch {
    return null;
  }
}

function writeLS(key: string, value: string): void {
  if (!lsAvailable()) return;
  try {
    localStorage.setItem(key, value);
  } catch {
    /* 隐私模式静默 */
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
        `CREATE TABLE IF NOT EXISTS ${FAV_TABLE} (sticker_id TEXT PRIMARY KEY NOT NULL)`,
      );
      await db.execAsync(
        `CREATE TABLE IF NOT EXISTS ${CUSTOM_TABLE} (
           id TEXT PRIMARY KEY NOT NULL,
           label TEXT NOT NULL,
           uri TEXT NOT NULL
         )`,
      );
      return db;
    } catch {
      return null;
    }
  })();
  return dbPromise;
}

/** 读收藏 id 列表；原生走 sqlite，不可用回 localStorage。 */
export async function loadFavoriteIds(): Promise<string[]> {
  const db = await getDb();
  if (!db) return parseIds(readLS(LS_FAV));
  try {
    const rows = await db.getAllAsync<{ sticker_id: string }>(
      `SELECT sticker_id FROM ${FAV_TABLE}`,
    );
    return rows.map((r) => r.sticker_id);
  } catch {
    return parseIds(readLS(LS_FAV));
  }
}

async function persistFavoriteIds(ids: string[]): Promise<void> {
  const db = await getDb();
  if (!db) {
    writeLS(LS_FAV, serializeIds(ids));
    return;
  }
  try {
    await db.runAsync(`DELETE FROM ${FAV_TABLE}`);
    for (const id of ids) {
      await db.runAsync(`INSERT INTO ${FAV_TABLE} (sticker_id) VALUES (?)`, id);
    }
  } catch {
    writeLS(LS_FAV, serializeIds(ids));
  }
}

/** 切换收藏，返回写入后的完整列表。 */
export async function toggleFavoriteId(id: string): Promise<string[]> {
  const next = toggleFavorite(await loadFavoriteIds(), id);
  await persistFavoriteIds(next);
  return next;
}

/** 读自定义贴纸列表。 */
export async function listCustomStickers(): Promise<CustomSticker[]> {
  const db = await getDb();
  if (!db) return parseCustom(readLS(LS_CUSTOM));
  try {
    const rows = await db.getAllAsync<CustomSticker>(
      `SELECT id, label, uri FROM ${CUSTOM_TABLE}`,
    );
    return rows;
  } catch {
    return parseCustom(readLS(LS_CUSTOM));
  }
}

/** 新增一张自定义贴纸；返回落库后的条目。 */
export async function addCustomSticker(label: string, uri: string): Promise<CustomSticker> {
  const sticker: CustomSticker = {
    id: `custom_${Date.now().toString(36)}_${Math.random().toString(36).slice(2, 8)}`,
    label: label.trim() || '自定义',
    uri,
  };
  const db = await getDb();
  if (!db) {
    const list = [...(await listCustomStickers()), sticker];
    writeLS(LS_CUSTOM, serializeCustom(list));
    return sticker;
  }
  try {
    await db.runAsync(
      `INSERT INTO ${CUSTOM_TABLE} (id, label, uri) VALUES (?, ?, ?)`,
      sticker.id,
      sticker.label,
      sticker.uri,
    );
  } catch {
    const list = [...(await listCustomStickers()), sticker];
    writeLS(LS_CUSTOM, serializeCustom(list));
  }
  return sticker;
}

/** 删除一张自定义贴纸。 */
export async function removeCustomSticker(id: string): Promise<void> {
  const db = await getDb();
  if (!db) {
    const list = (await listCustomStickers()).filter((s) => s.id !== id);
    writeLS(LS_CUSTOM, serializeCustom(list));
    return;
  }
  try {
    await db.runAsync(`DELETE FROM ${CUSTOM_TABLE} WHERE id = ?`, id);
  } catch {
    const list = (await listCustomStickers()).filter((s) => s.id !== id);
    writeLS(LS_CUSTOM, serializeCustom(list));
  }
}
