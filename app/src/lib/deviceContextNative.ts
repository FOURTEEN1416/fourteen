/**
 * 设备感知原生模块安全包装（2.0.0）。
 *
 * 原生侧 Android `AgfDeviceContext`：电量 / 位置与城市 / 应用使用摘要 / 屏幕与网络 / 稳定设备 ID。
 * 模块不存在、非 Android 或调用抛错时不抛未捕获异常：调用方拿到 `{ok:false,error}` 兜底结构，
 * 由 reporter 决定对应项不上报（传 null）。
 */

import { NativeModules, Platform } from 'react-native';

export interface NativeBatteryResult {
  ok: boolean;
  level?: number;
  charging?: boolean;
  temperature_c?: number | null;
  error?: string;
}

export interface NativeLocationResult {
  ok: boolean;
  lat?: number | null;
  lon?: number | null;
  city?: string | null;
  error?: string;
}

export interface NativeUsageApp {
  package: string;
  label?: string | null;
  minutes: number;
  launches: number;
}

export interface NativeUsageResult {
  ok: boolean;
  window_minutes?: number;
  top_apps?: NativeUsageApp[];
  total_minutes?: number;
  error?: string;
}

export interface NativeScreenNetworkResult {
  ok: boolean;
  screen_on?: boolean;
  network?: string;
  error?: string;
}

interface AgfDeviceContext {
  getBattery(): Promise<string>;
  hasLocationPermission(): Promise<boolean>;
  getLocation(): Promise<string>;
  hasUsageAccess(): Promise<boolean>;
  openUsageSettings(): void;
  getUsageSummary(hours: number): Promise<string>;
  getScreenAndNetwork(): Promise<string>;
  getDeviceId(): Promise<string>;
}

/** 取原生模块；非 Android 或未注册时返回 null。 */
function getModule(): AgfDeviceContext | null {
  if (Platform.OS !== 'android') return null;
  return (NativeModules as Record<string, AgfDeviceContext | undefined>).AgfDeviceContext ?? null;
}

function parseJson<T>(raw: string | null | undefined, fallback: T): T {
  if (!raw) return fallback;
  try {
    return JSON.parse(raw) as T;
  } catch {
    return fallback;
  }
}

/** 电量与充电状态；取不到时返回 ok:false，不带伪造数值。 */
export async function nativeGetBattery(): Promise<NativeBatteryResult> {
  const mod = getModule();
  if (!mod) return { ok: false, error: 'unsupported_platform' };
  try {
    return parseJson(await mod.getBattery(), { ok: false, error: 'empty_result' });
  } catch {
    return { ok: false, error: 'native_call_failed' };
  }
}

/** 定位权限是否授予（精确定位 / 粗略定位任一即视为授予）。 */
export async function nativeHasLocationPermission(): Promise<boolean> {
  const mod = getModule();
  if (!mod) return false;
  try {
    return Boolean(await mod.hasLocationPermission());
  } catch {
    return false;
  }
}

/** 最近一次定位 + 城市；无权限 / 失败返回 ok:false。 */
export async function nativeGetLocation(): Promise<NativeLocationResult> {
  const mod = getModule();
  if (!mod) return { ok: false, error: 'unsupported_platform' };
  try {
    return parseJson(await mod.getLocation(), { ok: false, error: 'empty_result' });
  } catch {
    return { ok: false, error: 'native_call_failed' };
  }
}

/** 应用使用情况访问权限是否授予。 */
export async function nativeHasUsageAccess(): Promise<boolean> {
  const mod = getModule();
  if (!mod) return false;
  try {
    return Boolean(await mod.hasUsageAccess());
  } catch {
    return false;
  }
}

/** 跳转系统「使用情况访问」设置页；模块不可用时静默。 */
export function nativeOpenUsageSettings(): void {
  getModule()?.openUsageSettings();
}

/** 最近 hours 小时内的应用使用摘要（前台分钟数 + 启动次数，Top N）。 */
export async function nativeGetUsageSummary(hours: number): Promise<NativeUsageResult> {
  const mod = getModule();
  if (!mod) return { ok: false, error: 'unsupported_platform' };
  try {
    return parseJson(await mod.getUsageSummary(hours), { ok: false, error: 'empty_result' });
  } catch {
    return { ok: false, error: 'native_call_failed' };
  }
}

/** 屏幕亮灭 + 网络类型（wifi / mobile / none）。 */
export async function nativeGetScreenAndNetwork(): Promise<NativeScreenNetworkResult> {
  const mod = getModule();
  if (!mod) return { ok: false, error: 'unsupported_platform' };
  try {
    return parseJson(await mod.getScreenAndNetwork(), { ok: false, error: 'empty_result' });
  } catch {
    return { ok: false, error: 'native_call_failed' };
  }
}

/** 稳定设备 ID（androidId）；取不到返回 null，由 reporter 回退本地生成。 */
export async function nativeGetDeviceId(): Promise<string | null> {
  const mod = getModule();
  if (!mod) return null;
  try {
    const value = await mod.getDeviceId();
    return value || null;
  } catch {
    return null;
  }
}
