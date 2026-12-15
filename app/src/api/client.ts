/**
 * HTTP 客户端（冻结）：token 生命周期、单飞刷新、统一错误信封。
 * 页面/feature 只调这里，不直接 fetch。
 */

import Constants from 'expo-constants';
import { Platform } from 'react-native';
import * as SecureStore from 'expo-secure-store';

import type { AppEnvelope, Bootstrap, LoginResponse } from '../shared/contracts';
import { resolveApiBase } from './base';

const K_ACCESS = 'agf.access';
const K_REFRESH = 'agf.refresh';
const K_SERVER = 'agf.server';

const IS_WEB = Platform.OS === 'web';

/** Expo SecureStore 在 Web 上不保证 resolve；Web 预览改用 localStorage。 */
function webGet(key: string): string | null {
  try {
    return typeof localStorage === 'undefined' ? null : localStorage.getItem(key);
  } catch {
    return null;
  }
}

function webSet(key: string, value: string): void {
  try {
    if (typeof localStorage !== 'undefined') localStorage.setItem(key, value);
  } catch {
    /* 隐私模式下静默；内存 token 仍可用 */
  }
}

function webDelete(key: string): void {
  try {
    if (typeof localStorage !== 'undefined') localStorage.removeItem(key);
  } catch {
    /* noop */
  }
}

// 服务器地址在运行期解析（见 api/base.ts）：换网/换机不必重新打包。
let baseUrl = resolveApiBase();
let accessToken: string | null = null;
let refreshToken: string | null = null;
let refreshing: Promise<boolean> | null = null;
let onAuthLost: (() => void) | null = null;

export function setAuthLostHandler(fn: () => void): void {
  onAuthLost = fn;
}

export function getBaseUrl(): string {
  return baseUrl;
}

/** 运行期切换服务器后调用，让后续请求立刻走新地址。 */
export function refreshBaseUrl(): string {
  baseUrl = resolveApiBase();
  return baseUrl;
}

export async function loadSession(): Promise<boolean> {
  try {
    if (IS_WEB) {
      webDelete(K_SERVER);
      accessToken = webGet(K_ACCESS);
      refreshToken = webGet(K_REFRESH);
    } else {
      // 地址只认构建配置：清掉旧版本可能留在本地的手填地址，避免它覆盖构建值
      await SecureStore.deleteItemAsync(K_SERVER).catch(() => undefined);
      accessToken = await SecureStore.getItemAsync(K_ACCESS);
      refreshToken = await SecureStore.getItemAsync(K_REFRESH);
    }
  } catch {
    accessToken = null;
    refreshToken = null;
  }
  return Boolean(accessToken || refreshToken);
}

export function hasToken(): boolean {
  return Boolean(accessToken || refreshToken);
}

export async function saveTokens(access: string, refresh: string): Promise<void> {
  accessToken = access;
  refreshToken = refresh;
  if (IS_WEB) {
    webSet(K_ACCESS, access);
    webSet(K_REFRESH, refresh);
    return;
  }
  await SecureStore.setItemAsync(K_ACCESS, access).catch(() => undefined);
  await SecureStore.setItemAsync(K_REFRESH, refresh).catch(() => undefined);
}

export async function clearTokens(): Promise<void> {
  accessToken = null;
  refreshToken = null;
  if (IS_WEB) {
    webDelete(K_ACCESS);
    webDelete(K_REFRESH);
    return;
  }
  await SecureStore.deleteItemAsync(K_ACCESS).catch(() => undefined);
  await SecureStore.deleteItemAsync(K_REFRESH).catch(() => undefined);
}

export class ApiError extends Error {
  code: string;
  retryable: boolean;
  retryAfterSec: number;
  status: number;

  constructor(status: number, env: Partial<AppEnvelope>) {
    super(env.detail || '出错了');
    this.status = status;
    this.code = env.error_code || 'APP_INTERNAL';
    this.retryable = Boolean(env.retryable);
    this.retryAfterSec = env.retry_after_sec || 0;
  }
}

export function parseEnvelope(status: number, raw: string): ApiError {
  try {
    const json = JSON.parse(raw);
    if (json && typeof json === 'object' && typeof json.detail === 'string') {
      if (status === 429 || json.error_code === 'RATE_LIMIT' || json.error_code === 'APP_RATE_LIMITED') {
        return new ApiError(status, {
          ...json,
          detail: '操作太频繁，请稍后再试',
          error_code: 'APP_RATE_LIMITED',
          retryable: true,
          retry_after_sec: json.retry_after_sec || 10,
        });
      }
      return new ApiError(status, json);
    }
  } catch {
    /* 非 JSON：网络层错误 */
  }
  if (status === 0) return new ApiError(0, { detail: '连不上服务器', error_code: 'APP_OFFLINE', retryable: true, retry_after_sec: 3 });
  if (status === 429) {
    return new ApiError(429, {
      detail: '操作太频繁，请稍后再试',
      error_code: 'APP_RATE_LIMITED',
      retryable: true,
      retry_after_sec: 10,
    });
  }
  return new ApiError(status, { detail: '刚才没接上，再试一次。', error_code: 'APP_INTERNAL', retryable: status >= 500, retry_after_sec: 0 });
}

async function doRefresh(): Promise<boolean> {
  if (!refreshToken) return false;
  try {
    const res = await fetch(`${baseUrl}/api/auth/refresh`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ refresh_token: refreshToken }),
    });
    if (!res.ok) return false;
    const data = (await res.json()) as LoginResponse;
    await saveTokens(data.access_token, data.refresh_token);
    return true;
  } catch {
    return false;
  }
}

async function ensureFresh(): Promise<boolean> {
  if (!refreshing) {
    refreshing = doRefresh().finally(() => {
      refreshing = null;
    });
  }
  return await refreshing;
}

export interface RequestOptions {
  method?: 'GET' | 'POST' | 'PUT' | 'PATCH' | 'DELETE';
  body?: unknown;
  query?: Record<string, string | number | boolean | undefined | null>;
  auth?: boolean;
  timeoutMs?: number;
  retryOn401?: boolean;
}

export async function request<T>(path: string, opts: RequestOptions = {}): Promise<T> {
  const { method = 'GET', body, query, auth = true, timeoutMs = 30000, retryOn401 = true } = opts;
  const qs = query
    ? '?' +
      Object.entries(query)
        .filter(([, v]) => v !== undefined && v !== null && v !== '')
        .map(([k, v]) => `${encodeURIComponent(k)}=${encodeURIComponent(String(v))}`)
        .join('&')
    : '';
  const url = `${baseUrl}${path}${qs}`;

  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs);
  let res: Response;
  try {
    res = await fetch(url, {
      method,
      headers: {
        'Content-Type': 'application/json',
        ...(auth && accessToken ? { Authorization: `Bearer ${accessToken}` } : {}),
      },
      body: body === undefined ? undefined : JSON.stringify(body),
      signal: controller.signal,
    });
  } catch {
    throw new ApiError(0, { detail: '连不上服务器', error_code: 'APP_OFFLINE', retryable: true, retry_after_sec: 5 });
  } finally {
    clearTimeout(timer);
  }

  if (res.status === 401 && auth && retryOn401) {
    const ok = await ensureFresh();
    if (ok) return request<T>(path, { ...opts, retryOn401: false });
    await clearTokens();
    onAuthLost?.();
    throw new ApiError(401, { detail: '登录已过期，请重新登录', error_code: 'APP_AUTH_REQUIRED', retryable: false });
  }

  const text = await res.text();
  if (!res.ok) throw parseEnvelope(res.status, text);
  if (!text) return undefined as unknown as T;
  try {
    return JSON.parse(text) as T;
  } catch {
    return undefined as unknown as T;
  }
}

// ── 认证 ──────────────────────────────────────────────

export async function login(loginId: string, password: string): Promise<LoginResponse> {
  const data = await request<LoginResponse>('/api/auth/login', {
    method: 'POST',
    body: { login: loginId, password },
    auth: false,
  });
  await saveTokens(data.access_token, data.refresh_token);
  return data;
}

export async function registerAccount(payload: {
  email: string;
  username: string;
  password: string;
  display_name: string;
}): Promise<LoginResponse> {
  const data = await request<LoginResponse>('/api/auth/register', {
    method: 'POST',
    body: payload,
    auth: false,
  });
  await saveTokens(data.access_token, data.refresh_token);
  return data;
}

export async function logout(): Promise<void> {
  try {
    await request('/api/auth/logout', { method: 'POST', body: { refresh_token: refreshToken || '' } });
  } catch {
    /* 登出失败不影响本地清理 */
  }
  await clearTokens();
}

export async function bootstrap(): Promise<Bootstrap> {
  return request<Bootstrap>('/api/app/v1/bootstrap');
}

export async function acceptConsent(version: string): Promise<void> {
  await request('/api/app/v1/me/consent', { method: 'POST', body: { agreement_version: version } });
}

export async function registerDevice(payload: {
  device_id: string;
  platform: 'ios' | 'android' | 'web';
  push_token?: string;
  app_version?: string;
  model?: string;
}): Promise<void> {
  await request('/api/app/v1/devices', { method: 'POST', body: payload });
}

export function authHeaders(): Record<string, string> {
  return accessToken ? { Authorization: `Bearer ${accessToken}` } : {};
}
