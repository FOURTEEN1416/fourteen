/**
 * 「最近使用的小程序」本地记录。
 *
 * 指南 §4.1：本地存 `last_used_at`，上限 8 条；点按 = 直接深链，无二次确认。
 * 存储对齐既有设备偏好口径：原生走 expo-secure-store，Web / 隐私模式兜底 localStorage；
 * 不新增 AsyncStorage 依赖。
 */

import { Platform } from 'react-native';
import * as SecureStore from 'expo-secure-store';

import { itemLaunchUri, type MarketItem } from '../../api/marketApi';
import { localizedText } from './filter';

const KEY = 'agf.market.recent_apps';

/** 最近使用条目上限（指南 §4.1：8 条）。 */
export const RECENT_LIMIT = 8;

export interface RecentApp {
  /** 稳定标识：scheme:payload 或市场条目 id。 */
  id: string;
  title: string;
  kind: string;
  icon?: string;
  /** 深链地址（scheme://host?…）；空条目仅占位，不可拉起。 */
  launch_uri?: string;
  last_used_at: number;
}

function lsGet(key: string): string | null {
  try {
    return typeof localStorage === 'undefined' ? null : localStorage.getItem(key);
  } catch {
    return null;
  }
}

function lsSet(key: string, value: string): void {
  try {
    if (typeof localStorage !== 'undefined') localStorage.setItem(key, value);
  } catch {
    /* 隐私模式静默：本次会话记录仍可用 */
  }
}

async function readStore(): Promise<string | null> {
  if (Platform.OS === 'web') return lsGet(KEY);
  try {
    return await SecureStore.getItemAsync(KEY);
  } catch {
    return null;
  }
}

async function writeStore(value: string): Promise<void> {
  if (Platform.OS === 'web') {
    lsSet(KEY, value);
    return;
  }
  try {
    await SecureStore.setItemAsync(KEY, value);
  } catch {
    /* 存储不可用不阻断主流程 */
  }
}

/** 按最近使用时间倒序（纯函数，不触碰存储）。 */
export function sortRecentApps(list: RecentApp[]): RecentApp[] {
  return [...list].sort((a, b) => b.last_used_at - a.last_used_at);
}

/** 排序后截断到上限（纯函数）。 */
export function capRecentApps(list: RecentApp[], limit: number = RECENT_LIMIT): RecentApp[] {
  return sortRecentApps(list).slice(0, limit);
}

/** 读取最近使用记录；解析失败 / 为空时返回空数组。 */
export async function loadRecentApps(): Promise<RecentApp[]> {
  const raw = await readStore();
  if (!raw) return [];
  try {
    const parsed = JSON.parse(raw) as RecentApp[];
    if (!Array.isArray(parsed)) return [];
    return capRecentApps(
      parsed.filter((x) => x && typeof x.id === 'string' && typeof x.last_used_at === 'number'),
    );
  } catch {
    return [];
  }
}

/**
 * 记录一次使用：同 id 去重更新时间，其余保留；倒序截断到上限 8 条后落库。
 * @returns 落库后的最新列表（便于调用方直接刷新 UI）
 */
export async function recordRecentApp(
  entry: Omit<RecentApp, 'last_used_at'>,
  now: number = Date.now(),
): Promise<RecentApp[]> {
  const prev = await loadRecentApps();
  const rest = prev.filter((x) => x.id !== entry.id);
  const next = capRecentApps([{ ...entry, last_used_at: now }, ...rest]);
  await writeStore(JSON.stringify(next));
  return next;
}

/** 移除某条最近使用记录（卸载 / 撤销使用时调用）。 */
export async function forgetRecentApp(id: string): Promise<void> {
  const prev = await loadRecentApps();
  const next = prev.filter((x) => x.id !== id);
  await writeStore(JSON.stringify(next));
}

/**
 * 用市场索引补齐存量最近记录的缺省视觉与拉起深链（纯函数，不触网）。
 * 记录已有字段不覆盖；按 id 匹配，匹配不到原样保留。
 */
export function enrichRecentFromIndex(recent: RecentApp[], items: MarketItem[]): RecentApp[] {
  const byId = new Map(items.map((item) => [item.id, item]));
  return recent.map((r) => {
    const matched = byId.get(r.id);
    if (!matched) return r;
    return {
      ...r,
      title: r.title || localizedText(matched.title),
      kind: r.kind || matched.kind,
      icon: r.icon || matched.icon,
      launch_uri: r.launch_uri || itemLaunchUri(matched),
    };
  });
}
