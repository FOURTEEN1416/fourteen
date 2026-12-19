/**
 * 运行期服务器地址解析（J1）。
 *
 * 优先级：URL 参数 ?api= > 本地保存的覆盖值 > 构建期 env > app 配置 > 当前主机 :8000 > 本机回环兜底
 *
 * 为什么要这么排：第二门户不能因为换网/换机就重打包；
 * URL 参数只用于排障（打开 ?api=http://1.2.3.4:8000 会记住它），平时走保存值。
 *
 * 生产地址不入源码：构建期由 `EXPO_PUBLIC_API_BASE`（或 `EXPO_PUBLIC_API_BASE_URL`）
 * 或 app 配置 `extra.apiBase` 注入；源码只保留非敏感的本机回环兜底 `http://127.0.0.1:8000`。
 */

import Constants from 'expo-constants';
import { Platform } from 'react-native';
import * as SecureStore from 'expo-secure-store';

const K_API = 'agf.apiBase';
const K_API_NATIVE = 'agf.apiBase.native';
const IS_WEB = Platform.OS === 'web';

/** 源码内唯一兜底地址：本机回环（非敏感）。生产地址由构建期 env / app 配置注入。 */
const LOOPBACK_API_BASE = 'http://127.0.0.1:8000';
const DEFAULT_API_BASE = LOOPBACK_API_BASE;

/** 原生侧启动时从 SecureStore 读到的覆盖值（同步解析用）。 */
let nativeSaved: string | null = null;

/** 原生侧启动探测后选中的地址（不写 SecureStore，下次启动重新探测）。 */
let nativeResolved: string | null = null;

function readStore(key: string): string | null {
  try {
    if (typeof localStorage === 'undefined') return null;
    return localStorage.getItem(key);
  } catch {
    return null;
  }
}

function writeStore(key: string, value: string): void {
  try {
    if (typeof localStorage !== 'undefined') localStorage.setItem(key, value);
  } catch {
    /* 隐私模式忽略 */
  }
}

function trimBase(url: string): string {
  return url.trim().replace(/\/+$/, '');
}

function queryApi(): string | null {
  if (!IS_WEB || typeof location === 'undefined') return null;
  try {
    const value = new URLSearchParams(location.search).get('api');
    if (!value) return null;
    const url = new URL(value);
    if (url.protocol !== 'http:' && url.protocol !== 'https:') return null;
    return trimBase(value);
  } catch {
    return null;
  }
}

function envApi(): string | null {
  if (typeof process === 'undefined' || !process.env) return null;
  const fromEnv = String(
    process.env.EXPO_PUBLIC_API_BASE || process.env.EXPO_PUBLIC_API_BASE_URL || '',
  ).trim();
  if (!fromEnv) return null;
  try {
    const url = new URL(fromEnv);
    if (url.protocol !== 'http:' && url.protocol !== 'https:') return null;
  } catch {
    return null;
  }
  return trimBase(fromEnv);
}

function configApi(): string | null {
  const extra = (Constants.expoConfig?.extra ?? {}) as { apiBase?: string };
  const value = String(extra.apiBase || '').trim();
  return value ? trimBase(value) : null;
}

function hostApi(): string | null {
  if (!IS_WEB || typeof location === 'undefined' || !location.hostname) return null;
  const scheme = location.protocol === 'https:' ? 'https' : 'http';
  return `${scheme}://${location.hostname}:8000`;
}

/** 当前应使用的服务器地址（每次启动算一次）。 */
export function resolveApiBase(): string {
  const fromQuery = queryApi();
  if (fromQuery) {
    writeStore(K_API, fromQuery);
    return fromQuery;
  }
  const saved = IS_WEB ? readStore(K_API) : nativeSaved || nativeResolved;
  if (saved) return trimBase(saved);
  return envApi() || configApi() || hostApi() || DEFAULT_API_BASE;
}

/** 2.5 秒内能拿到 /api/health 200 才算活着。 */
async function healthy(base: string): Promise<boolean> {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), 2500);
  try {
    const res = await fetch(`${trimBase(base)}/api/health`, { signal: controller.signal });
    return res.ok;
  } catch {
    return false;
  } finally {
    clearTimeout(timer);
  }
}

/** 启动时加载原生侧保存的地址；Web 走 localStorage，无需等待。 */
export async function loadApiBase(): Promise<string> {
  if (IS_WEB) return resolveApiBase();
  try {
    nativeSaved = await SecureStore.getItemAsync(K_API_NATIVE);
  } catch {
    nativeSaved = null;
  }
  if (nativeSaved) {
    nativeResolved = null;
    return trimBase(nativeSaved);
  }
  // 没有保存值：按优先级（构建期 env → app 配置 → 本机回环）探测，取第一个 /api/health 200。
  // 生产地址由构建期 env 注入；源码只保留非敏感的本机回环兜底。
  const preferred = [envApi(), configApi(), DEFAULT_API_BASE].filter(
    (x): x is string => Boolean(x),
  );
  for (const candidate of preferred) {
    if (await healthy(candidate)) {
      nativeResolved = trimBase(candidate);
      return nativeResolved;
    }
  }
  const fallbacks = [LOOPBACK_API_BASE].filter((x) => !preferred.includes(x));
  const results = await Promise.all(fallbacks.map((c) => healthy(c)));
  const index = results.findIndex(Boolean);
  nativeResolved = index >= 0 ? trimBase(fallbacks[index]) : DEFAULT_API_BASE;
  return nativeResolved;
}

/** 手动覆盖（隐藏入口用）；传空串表示清除覆盖。 */
export async function setApiBase(url: string): Promise<void> {
  const clean = trimBase(url);
  if (IS_WEB) {
    try {
      if (clean) localStorage.setItem(K_API, clean);
      else localStorage.removeItem(K_API);
    } catch {
      /* noop */
    }
    return;
  }
  nativeSaved = clean || null;
  nativeResolved = clean || null;
  try {
    if (clean) await SecureStore.setItemAsync(K_API_NATIVE, clean);
    else await SecureStore.deleteItemAsync(K_API_NATIVE);
  } catch {
    /* noop */
  }
}

export function getSavedApiBase(): string | null {
  const saved = IS_WEB ? readStore(K_API) : nativeSaved || nativeResolved;
  return saved ? trimBase(saved) : null;
}

/** 只做形状校验，不探测网络。 */
export function isValidApiBase(url: string): boolean {
  try {
    const parsed = new URL(trimBase(url));
    return parsed.protocol === 'http:' || parsed.protocol === 'https:';
  } catch {
    return false;
  }
}