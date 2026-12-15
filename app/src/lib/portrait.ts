/**
 * 肖像槽位管线（视觉基座）。
 *
 * 五槽位：`list-avatar` / `presence` / `chat-hero` / `cast-hero` / `moment-cover`。
 * 解析顺序：用户自定义上传覆盖 → 内置二次元形象（头像 / 立绘）→ 无脸生活场景 → 通用二次元头像 → 信息卡占位。
 *
 * 【真人脸禁用，二次元允许】avatar.jpg / portrait.jpg 现在是二次元插画（2026-12-15 重做）；
 * smile / sleepy / chat-bg 等旧真人脸文件已删除，不在任何路径返回。
 * 自定义角色（无内置图）默认落到 `generic/avatar.jpg` 通用二次元头像。
 * `live2d` 为本轮预留接口位，暂不实现渲染。
 */

import React, {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useState,
} from 'react';
import { Platform, type ImageSourcePropType } from 'react-native';

import type { CharacterPhotoKey } from '../shared/contracts';

// ── 槽位 / 类型 ──────────────────────────────────────────────────────

export const PORTRAIT_SLOTS = [
  'list-avatar',
  'presence',
  'chat-hero',
  'cast-hero',
  'moment-cover',
] as const;

export type PortraitSlot = (typeof PORTRAIT_SLOTS)[number];

/** anime：内置二次元形象；info-card：无脸信息卡；custom：用户上传覆盖；scene：无脸生活场景；live2d：预留。 */
export type PortraitKind = 'anime' | 'info-card' | 'custom' | 'scene' | 'live2d';

export interface PortraitMeta {
  /** 名字 */
  name?: string;
  /** 关系称谓 */
  relationship?: string;
  /** 当下状态一句话 */
  status?: string;
  /** 三句「可接的话」 */
  prompts?: string[];
  /** 服务端下发的生活照 key（仅 life-* 允许进入 scene） */
  photoKey?: CharacterPhotoKey | null;
  /** 预留：live2d 模型地址，本轮不渲染 */
  modelUrl?: string | null;
}

export interface PortraitOverride {
  cid: string;
  slot: PortraitSlot;
  ext: string;
  uri: string;
  updatedAt: number;
}

export interface PortraitResult {
  kind: PortraitKind;
  slot: PortraitSlot;
  cid: string;
  /** 本地图片源；info-card 为 null（由 InfoCardPortrait 渲染） */
  source: ImageSourcePropType | null;
  /** 自定义覆盖的持久化 URI；未覆盖为 null */
  uri: string | null;
  meta: PortraitMeta;
  /** 预留：live2d 模型信息，本轮不接渲染 */
  live2d: { modelUrl: string | null } | null;
}

// ── 内置素材映射（只收录无脸生活场景；真人脸键一律不进表） ──────────────

/** 运行时 id → 素材目录名别名 */
const ALIAS: Record<string, string> = {
  default: 'shisi',
  shisi: 'shisi',
  alan: 'alan',
  xiaoman: 'xiaoman',
};

/** 仅 life-*.jpg 无脸生活场景图可被 scene 引用。 */
const SCENE_IMAGES: Record<
  string,
  Partial<Record<CharacterPhotoKey, ImageSourcePropType>>
> = {
  shisi: {
    'life-tomato': require('../../assets/characters/shisi/life-tomato.jpg'),
    'life-desk': require('../../assets/characters/shisi/life-desk.jpg'),
    'life-dusk': require('../../assets/characters/shisi/life-dusk.jpg'),
  },
};

// ── 内置二次元形象（2026-12-15）：不出现真人脸，角色一律用二次元插画 ──────
// 注意：这里 require 的 avatar.jpg / portrait.jpg 已是二次元图（见 app/.gitignore 口径）。
const ANIME_AVATARS: Record<string, ImageSourcePropType> = {
  shisi: require('../../assets/characters/shisi/avatar.jpg'),
  alan: require('../../assets/characters/alan/avatar.jpg'),
  xiaoman: require('../../assets/characters/xiaoman/avatar.jpg'),
};

/** 详情 / 封面类大图：目前十四有竖版立绘，其余角色回落到二次元头像。 */
const ANIME_HEROES: Record<string, ImageSourcePropType> = {
  shisi: require('../../assets/characters/shisi/portrait.jpg'),
};

/** 自定义角色（无内置素材）的通用二次元头像。 */
const GENERIC_AVATAR: ImageSourcePropType = require('../../assets/characters/generic/avatar.jpg');

function animeSource(cid: string, slot: PortraitSlot): ImageSourcePropType | null {
  const alias = ALIAS[cid] ?? cid;
  const heroSlot = slot === 'cast-hero' || slot === 'chat-hero' || slot === 'moment-cover';
  if (heroSlot && ANIME_HEROES[alias]) return ANIME_HEROES[alias];
  if (ANIME_AVATARS[alias]) return ANIME_AVATARS[alias];
  return null;
}

function sceneSource(
  cid: string,
  photoKey?: CharacterPhotoKey | null,
): ImageSourcePropType | null {
  if (!photoKey || !photoKey.startsWith('life-')) return null;
  return SCENE_IMAGES[ALIAS[cid] ?? cid]?.[photoKey] ?? null;
}

// ── 纯解析（无 Provider / 非 React 场景兜底） ───────────────────────────

function overrideKey(cid: string, slot: PortraitSlot): string {
  return `${cid}::${slot}`;
}

export function resolvePortrait(
  cid: string,
  slot: PortraitSlot,
  meta: PortraitMeta = {},
  overrides: Record<string, PortraitOverride> = {},
): PortraitResult {
  const live2d = meta.modelUrl ? { modelUrl: meta.modelUrl } : null;

  const override = overrides[overrideKey(cid, slot)];
  if (override) {
    return {
      kind: 'custom',
      slot,
      cid,
      source: { uri: override.uri },
      uri: override.uri,
      meta,
      live2d,
    };
  }

  const anime = animeSource(cid, slot);
  if (anime) {
    return { kind: 'anime', slot, cid, source: anime, uri: null, meta, live2d };
  }

  const scene = sceneSource(cid, meta.photoKey);
  if (scene) {
    return { kind: 'scene', slot, cid, source: scene, uri: null, meta, live2d };
  }

  // 自定义角色 / 未收录角色：给通用二次元头像，不再落到字母占位。
  return { kind: 'anime', slot, cid, source: GENERIC_AVATAR, uri: null, meta, live2d };
}

// ── 持久化：expo-sqlite 元数据 + expo-file-system 图片；Web 回落 localStorage ──

const TABLE = 'app_portrait_override';
const DB_NAME = 'agf_prefs.db';
const LS_KEY = 'agf.portraitOverrides';

interface SqlDb {
  execAsync: (sql: string) => Promise<unknown>;
  getAllAsync: <T>(sql: string, ...args: unknown[]) => Promise<T[]>;
  runAsync: (sql: string, ...args: unknown[]) => Promise<unknown>;
}

let dbPromise: Promise<SqlDb | null> | null = null;

function lsAvailable(): boolean {
  try {
    return typeof localStorage !== 'undefined';
  } catch {
    return false;
  }
}

function lsRead(): Record<string, PortraitOverride> {
  if (!lsAvailable()) return {};
  try {
    const raw = localStorage.getItem(LS_KEY);
    if (!raw) return {};
    const parsed = JSON.parse(raw) as Record<string, PortraitOverride>;
    return parsed && typeof parsed === 'object' ? parsed : {};
  } catch {
    return {};
  }
}

function lsWrite(map: Record<string, PortraitOverride>): void {
  if (!lsAvailable()) return;
  try {
    localStorage.setItem(LS_KEY, JSON.stringify(map));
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
           cid TEXT NOT NULL,
           slot TEXT NOT NULL,
           ext TEXT NOT NULL,
           uri TEXT NOT NULL,
           updated_at INTEGER NOT NULL DEFAULT 0,
           PRIMARY KEY (cid, slot)
         )`,
      );
      return db;
    } catch {
      return null;
    }
  })();
  return dbPromise;
}

export async function loadOverrides(): Promise<Record<string, PortraitOverride>> {
  const db = await getDb();
  if (!db) return lsRead();
  try {
    const rows = await db.getAllAsync<{
      cid: string;
      slot: string;
      ext: string;
      uri: string;
      updated_at: number;
    }>(`SELECT cid, slot, ext, uri, updated_at FROM ${TABLE}`);
    const out: Record<string, PortraitOverride> = {};
    for (const r of rows) {
      out[overrideKey(r.cid, r.slot as PortraitSlot)] = {
        cid: r.cid,
        slot: r.slot as PortraitSlot,
        ext: r.ext,
        uri: r.uri,
        updatedAt: r.updated_at,
      };
    }
    // 原生库为空但本地存过（旧版本 / 降级期）：迁移一次
    if (rows.length === 0) {
      const ls = lsRead();
      if (Object.keys(ls).length > 0) return ls;
    }
    return out;
  } catch {
    return lsRead();
  }
}

function extFromUri(uri: string): string {
  const clean = uri.split('?')[0].split('#')[0];
  const ext = clean.split('.').pop() ?? '';
  return /^[a-zA-Z0-9]{1,5}$/.test(ext) ? ext.toLowerCase() : 'jpg';
}

/** 把选中的本地图片落盘到 documentDirectory/portraits/<cid>/<slot>.<ext>。 */
async function persistFile(
  cid: string,
  slot: PortraitSlot,
  localUri: string,
): Promise<string> {
  // Web 端：没有稳定文件系统，直接回传本地 URI（blob / object URI）。
  if (Platform.OS === 'web') return localUri;

  // eslint-disable-next-line @typescript-eslint/no-var-requires
  const FS = require('expo-file-system') as typeof import('expo-file-system');
  const dir = new FS.Directory(FS.Paths.document, 'portraits', cid);
  if (!dir.exists) dir.create({ idempotent: true, intermediates: true });

  const ext = extFromUri(localUri);
  const dest = new FS.File(dir, `${slot}.${ext}`);
  const src = new FS.File(localUri);
  await src.copy(dest, { overwrite: true });
  return dest.uri;
}

/** 保存一条角色槽位的自定义覆盖（持久化图片 + 元数据）。 */
export async function savePortrait(
  cid: string,
  slot: PortraitSlot,
  localUri: string,
): Promise<PortraitOverride> {
  const uri = await persistFile(cid, slot, localUri);
  const ext = extFromUri(uri);
  const row: PortraitOverride = { cid, slot, ext, uri, updatedAt: Date.now() };

  const db = await getDb();
  if (!db) {
    const map = lsRead();
    map[overrideKey(cid, slot)] = row;
    lsWrite(map);
    return row;
  }
  try {
    await db.runAsync(
      `INSERT INTO ${TABLE} (cid, slot, ext, uri, updated_at)
       VALUES (?, ?, ?, ?, ?)
       ON CONFLICT(cid, slot) DO UPDATE SET
         ext = excluded.ext, uri = excluded.uri, updated_at = excluded.updated_at`,
      cid,
      slot,
      ext,
      uri,
      row.updatedAt,
    );
  } catch {
    const map = lsRead();
    map[overrideKey(cid, slot)] = row;
    lsWrite(map);
  }
  return row;
}

/** 清除一条角色槽位的自定义覆盖（删文件 + 删元数据）。 */
export async function clearPortrait(
  cid: string,
  slot: PortraitSlot,
): Promise<void> {
  const db = await getDb();
  if (db) {
    try {
      await db.runAsync(`DELETE FROM ${TABLE} WHERE cid = ? AND slot = ?`, cid, slot);
    } catch {
      /* 回落本地 KV */
    }
  } else {
    const map = lsRead();
    delete map[overrideKey(cid, slot)];
    lsWrite(map);
  }

  if (Platform.OS !== 'web') {
    try {
      // eslint-disable-next-line @typescript-eslint/no-var-requires
      const FS = require('expo-file-system') as typeof import('expo-file-system');
      const dir = new FS.Directory(FS.Paths.document, 'portraits', cid);
      if (dir.exists) {
        for (const ext of ['jpg', 'jpeg', 'png', 'webp']) {
          const file = new FS.File(dir, `${slot}.${ext}`);
          if (file.exists) file.delete();
        }
      }
    } catch {
      /* 文件删除失败不阻塞元数据清理 */
    }
  }
}

/** 非 React 调用方：直接从存储解析一次肖像。 */
export async function resolvePortraitAsync(
  cid: string,
  slot: PortraitSlot,
  meta: PortraitMeta = {},
): Promise<PortraitResult> {
  const overrides = await loadOverrides();
  return resolvePortrait(cid, slot, meta, overrides);
}

// ── Provider / Hook ──────────────────────────────────────────────────

interface PortraitCtxValue {
  overrides: Record<string, PortraitOverride>;
  resolve: (cid: string, slot: PortraitSlot, meta?: PortraitMeta) => PortraitResult;
  save: (cid: string, slot: PortraitSlot, localUri: string) => Promise<PortraitOverride>;
  clear: (cid: string, slot: PortraitSlot) => Promise<void>;
  reload: () => Promise<void>;
}

const PortraitCtx = createContext<PortraitCtxValue | null>(null);

export function PortraitProvider({ children }: { children: React.ReactNode }) {
  const [overrides, setOverrides] = useState<Record<string, PortraitOverride>>({});

  const reload = useCallback(async () => {
    const map = await loadOverrides();
    setOverrides(map);
  }, []);

  useEffect(() => {
    void reload();
  }, [reload]);

  const resolve = useCallback(
    (cid: string, slot: PortraitSlot, meta: PortraitMeta = {}) =>
      resolvePortrait(cid, slot, meta, overrides),
    [overrides],
  );

  const save = useCallback(
    async (cid: string, slot: PortraitSlot, localUri: string) => {
      const row = await savePortrait(cid, slot, localUri);
      setOverrides((prev) => ({ ...prev, [overrideKey(cid, slot)]: row }));
      return row;
    },
    [],
  );

  const clear = useCallback(async (cid: string, slot: PortraitSlot) => {
    await clearPortrait(cid, slot);
    setOverrides((prev) => {
      const next = { ...prev };
      delete next[overrideKey(cid, slot)];
      return next;
    });
  }, []);

  const value = useMemo<PortraitCtxValue>(
    () => ({ overrides, resolve, save, clear, reload }),
    [overrides, resolve, save, clear, reload],
  );

  return React.createElement(PortraitCtx.Provider, { value }, children);
}

/**
 * Hook 取角色槽位肖像。无 Provider 时退化为纯解析（信息卡默认），
 * 覆盖读写需挂在 PortraitProvider 内。
 */
export function usePortrait(
  cid: string,
  slot: PortraitSlot,
  meta?: PortraitMeta,
): PortraitResult {
  const ctx = useContext(PortraitCtx);
  if (!ctx) return resolvePortrait(cid, slot, meta ?? {}, {});
  return ctx.resolve(cid, slot, meta);
}

/**
 * 自定义形象的读写入口（资料页「换她的样子」用）。
 * 一次选图写满全部槽位——用户换的是「她的样子」，不是某一个角标；
 * 复用时不需要知道槽位是怎么切分的。
 */
export function usePortraitEditing(cid: string) {
  const ctx = useContext(PortraitCtx);

  const apply = useCallback(
    async (localUri: string) => {
      if (!ctx) throw new Error('肖像面板还没就绪');
      for (const slot of PORTRAIT_SLOTS) {
        await ctx.save(cid, slot, localUri);
      }
    },
    [cid, ctx],
  );

  const reset = useCallback(async () => {
    if (!ctx) return;
    for (const slot of PORTRAIT_SLOTS) {
      await ctx.clear(cid, slot);
    }
  }, [cid, ctx]);

  const customized = useMemo(() => {
    if (!ctx) return false;
    return PORTRAIT_SLOTS.some((slot) => Boolean(ctx.overrides[overrideKey(cid, slot)]));
  }, [cid, ctx]);

  return { apply, reset, customized };
}
