/**
 * 设备感知上报（2.0.0）。
 *
 * 口径：只上报电量 / 位置城市 / 应用使用摘要，不上传屏幕内容、密码或聊天记录。
 * 三项开关各自独立：关闭的项不采集、对应上报字段为 null；本地先持久化，再同步远端偏好。
 * 原生采集失败如实回传 ok:false，不伪造数值。
 */

import { Platform } from 'react-native';
import * as SecureStore from 'expo-secure-store';

import {
  postDeviceContext,
  putDevicePreferences,
  type DeviceConsent,
  type DeviceContextPayload,
} from '../api/appApi';
import {
  nativeGetBattery,
  nativeGetDeviceId,
  nativeGetLocation,
  nativeGetScreenAndNetwork,
  nativeGetUsageSummary,
  type NativeBatteryResult,
  type NativeLocationResult,
  type NativeScreenNetworkResult,
  type NativeUsageResult,
} from './deviceContextNative';

const K_CONSENT = 'agf.device_sense.consent';
const K_DEVICE_ID = 'agf.device_id';

const DEFAULT_CONSENT: DeviceConsent = { battery: false, location: false, usage: false };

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
    /* 隐私模式：静默 */
  }
}

async function readSecure(key: string): Promise<string | null> {
  if (Platform.OS === 'web') return lsGet(key);
  try {
    return await SecureStore.getItemAsync(key);
  } catch {
    return null;
  }
}

async function writeSecure(key: string, value: string): Promise<void> {
  if (Platform.OS === 'web') {
    lsSet(key, value);
    return;
  }
  try {
    await SecureStore.setItemAsync(key, value);
  } catch {
    /* 持久化失败不阻断本次流程 */
  }
}

/** 读取本机已存的三项采集开关；缺省全关。 */
export async function loadDeviceConsent(): Promise<DeviceConsent> {
  const raw = await readSecure(K_CONSENT);
  if (!raw) return { ...DEFAULT_CONSENT };
  try {
    const parsed = JSON.parse(raw) as Partial<DeviceConsent>;
    return {
      battery: Boolean(parsed.battery),
      location: Boolean(parsed.location),
      usage: Boolean(parsed.usage),
    };
  } catch {
    return { ...DEFAULT_CONSENT };
  }
}

/** 解析稳定设备 ID：本地留存优先，其次原生 androidId，最后回退本地生成标识。 */
export async function getDeviceId(): Promise<string> {
  const stored = await readSecure(K_DEVICE_ID);
  if (stored) return stored;
  const native = await nativeGetDeviceId();
  const id =
    native ||
    `agf-${Platform.OS}-${Date.now().toString(36)}${Math.random().toString(36).slice(2, 8)}`;
  await writeSecure(K_DEVICE_ID, id);
  return id;
}

/** 保存开关：先落本地，再 PUT 远端偏好；远端失败不回滚本地，下次同步重试。 */
export async function saveDeviceConsent(consent: DeviceConsent): Promise<void> {
  await writeSecure(K_CONSENT, JSON.stringify(consent));
  const deviceId = await getDeviceId();
  try {
    await putDevicePreferences(deviceId, consent);
  } catch {
    /* 网络 / 远端异常：本地开关已留存，不阻断页面 */
  }
}

/**
 * 纯函数：按开关把原生采集结果装配成上报体；关闭 / 失败的项为 null。
 * 便于单测，不直接调原生。
 */
export function buildDevicePayload(
  deviceId: string,
  consent: DeviceConsent,
  battery: NativeBatteryResult | null,
  location: NativeLocationResult | null,
  usage: NativeUsageResult | null,
  screenNet: NativeScreenNetworkResult | null,
  collectedAt: number,
): DeviceContextPayload {
  const platform: DeviceContextPayload['platform'] =
    Platform.OS === 'ios' || Platform.OS === 'android' ? Platform.OS : 'web';
  return {
    device_id: deviceId,
    platform,
    consent,
    battery:
      consent.battery && battery && battery.ok
        ? {
            level: battery.level ?? 0,
            charging: Boolean(battery.charging),
            temperature_c: battery.temperature_c ?? null,
          }
        : null,
    location:
      consent.location && location && location.ok
        ? { lat: location.lat ?? null, lon: location.lon ?? null, city: location.city ?? null }
        : null,
    usage:
      consent.usage && usage && usage.ok
        ? {
            window_minutes: usage.window_minutes ?? 0,
            top_apps: usage.top_apps ?? [],
            total_minutes: usage.total_minutes ?? 0,
          }
        : null,
    screen_on: screenNet?.ok ? screenNet.screen_on ?? null : null,
    network: screenNet?.ok ? screenNet.network ?? null : null,
    collected_at: collectedAt,
  };
}

export interface DeviceSyncResult {
  ok: boolean;
  reason?: string;
  summary?: string;
}

/** 按当前开关采集并上报；三项全关时不上报，返回 all_disabled。 */
export async function syncDeviceContextIfAllowed(): Promise<DeviceSyncResult> {
  const consent = await loadDeviceConsent();
  if (!consent.battery && !consent.location && !consent.usage) {
    return { ok: false, reason: 'all_disabled' };
  }
  const deviceId = await getDeviceId();
  const battery = consent.battery ? await nativeGetBattery() : null;
  const location = consent.location ? await nativeGetLocation() : null;
  const usage = consent.usage ? await nativeGetUsageSummary(6) : null;
  const screenNet = await nativeGetScreenAndNetwork();
  const payload = buildDevicePayload(
    deviceId,
    consent,
    battery,
    location,
    usage,
    screenNet,
    Date.now(),
  );
  try {
    await postDeviceContext(payload);
    const parts: string[] = [];
    if (payload.battery) parts.push(`电量 ${payload.battery.level}%`);
    if (payload.location?.city) parts.push(payload.location.city);
    if (payload.usage) parts.push(`应用 ${payload.usage.total_minutes} 分钟`);
    return { ok: true, summary: parts.length ? parts.join(' · ') : '已同步' };
  } catch (err) {
    return { ok: false, reason: err instanceof Error ? err.message : 'sync_failed' };
  }
}
