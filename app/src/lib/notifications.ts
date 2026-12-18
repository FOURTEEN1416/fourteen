/**
 * 推送与设备注册（App 侧）：通知权限、Expo push token、设备身份、本地通知点击。
 * 外部能力不可用（Web / 模拟器 / 未配置项目）时一律静默降级，不抛未捕获异常。
 */

import * as Application from 'expo-application';
import Constants from 'expo-constants';
import * as Notifications from 'expo-notifications';
import * as SecureStore from 'expo-secure-store';
import { Platform } from 'react-native';

import { registerDevice, unregisterDevice } from '../api/appApi';
import { request } from '../api/client';
import { getPrefSync } from './threadPrefs';

const K_DEVICE_ID = 'agf.device_id';
const V1 = '/api/app/v1';

type PermissionState = 'granted' | 'denied' | 'undetermined';

interface EasConfig {
  projectId?: string;
}

/** 从 app.json 的 extra.eas.projectId 或 EAS 配置中取项目 ID，取不到返回 null。 */
function resolveProjectId(): string | null {
  const extra = Constants.expoConfig?.extra;
  const fromExtra = (extra?.eas as EasConfig | undefined)?.projectId;
  if (fromExtra) return fromExtra;
  const easConfig = Constants.easConfig as EasConfig | null;
  return easConfig?.projectId ?? null;
}

function mapPermission(resp: Notifications.NotificationPermissionsStatus): PermissionState {
  if (resp.granted) return 'granted';
  const provisional = resp.ios?.status === Notifications.IosAuthorizationStatus.PROVISIONAL;
  if (provisional) return 'granted';
  if (resp.status === 'denied') return 'denied';
  return 'undetermined';
}

/** 查询并在需要时请求通知权限，返回当前授权状态。 */
export async function ensurePermission(): Promise<PermissionState> {
  try {
    const current = await Notifications.getPermissionsAsync();
    if (mapPermission(current) === 'granted') return 'granted';
    if (current.status === 'denied') return 'denied';
    const next = await Notifications.requestPermissionsAsync({
      ios: { allowAlert: true, allowBadge: true, allowSound: true },
    });
    return mapPermission(next);
  } catch {
    return 'undetermined';
  }
}

/** 获取 Expo push token；未配置项目、模拟器或无网络时返回 null。 */
export async function getPushTokenOrNull(): Promise<string | null> {
  try {
    const projectId = resolveProjectId();
    if (!projectId) return null;
    const token = await Notifications.getExpoPushTokenAsync({ projectId });
    return token.data || null;
  } catch {
    return null;
  }
}

/**
 * 设置前台通知展示行为：前台也展示 banner、通知列表与角标。
 *
 * 1.8.0：这里真实消费线程级偏好（聊天信息页的三个开关）——
 * 免打扰 → 不弹 banner、不响；提醒关 → 不弹 banner（列表与角标照旧）。
 * 偏好由 threadPrefs 的进程内镜像同步读，未加载时按默认（提醒开）处理。
 */
export function configureHandler(): void {
  Notifications.setNotificationHandler({
    handleNotification: async (notification) => {
      const data = (notification?.request?.content?.data ?? {}) as Record<string, unknown>;
      const raw = data.thread_id ?? data.threadId ?? data.conversation_id;
      const threadId = typeof raw === 'string' ? raw : '';
      const pref = threadId ? getPrefSync(threadId) : null;
      const muted = pref?.muted ?? false;
      const alertOn = pref?.alert ?? true;
      return {
        shouldShowBanner: !muted && alertOn,
        shouldShowList: true,
        shouldPlaySound: !muted,
        shouldSetBadge: true,
      };
    },
  });
}

/** 汇总按线程的未读数（纯函数，便于测试；脏值 / 负数按 0 计）。 */
export function totalUnread(byThread: Record<string, number> | undefined | null): number {
  if (!byThread) return 0;
  return Object.values(byThread).reduce(
    (sum, n) => sum + Math.max(0, Number.isFinite(Number(n)) ? Number(n) : 0),
    0,
  );
}

/** 设置系统角标数；设备 / 系统不支持时静默失败。 */
export async function setBadge(count: number): Promise<void> {
  try {
    await Notifications.setBadgeCountAsync(Math.max(0, Math.floor(count)));
  } catch {
    /* 不支持角标：不阻断主链路 */
  }
}

/** 拉取未读数并同步系统角标；失败返回 0 不清空已有角标。 */
export async function syncUnreadBadge(): Promise<number> {
  try {
    const data = await request<{ total?: number; by_thread?: Record<string, number> }>(
      `${V1}/notifications/unread`,
    );
    const total = typeof data.total === 'number' ? data.total : totalUnread(data.by_thread);
    await setBadge(total);
    return total;
  } catch {
    return 0;
  }
}

async function readStoredDeviceId(): Promise<string | null> {
  try {
    const value = await SecureStore.getItemAsync(K_DEVICE_ID);
    return value || null;
  } catch {
    return null;
  }
}

async function persistDeviceId(deviceId: string): Promise<void> {
  try {
    await SecureStore.setItemAsync(K_DEVICE_ID, deviceId);
  } catch {
    // 持久化失败不阻断本次注册
  }
}

/** 解析稳定设备 ID：优先本地留存，其次平台原生 ID，最后回退会话标识。 */
async function resolveDeviceId(): Promise<string> {
  const stored = await readStoredDeviceId();
  if (stored) return stored;

  let nativeId: string | null = null;
  try {
    if (Platform.OS === 'android') {
      nativeId = Application.getAndroidId() || null;
    } else if (Platform.OS === 'ios') {
      nativeId = (await Application.getIosIdForVendorAsync()) || null;
    }
  } catch {
    nativeId = null;
  }
  const deviceId = nativeId || Constants.sessionId || `agf-${Platform.OS}`;
  await persistDeviceId(deviceId);
  return deviceId;
}

function resolvePlatform(): 'ios' | 'android' | 'web' {
  return Platform.OS === 'ios' || Platform.OS === 'android' ? Platform.OS : 'web';
}

/** 注册当前设备；pushEnabled=false 时不索取 push token，仅以空 token 注册用于统计与登出清理。 */
export async function bindDevice(opts: { pushEnabled: boolean }): Promise<void> {
  try {
    const deviceId = await resolveDeviceId();
    let pushToken: string | null = null;
    if (opts.pushEnabled) {
      const permission = await ensurePermission();
      if (permission === 'granted') pushToken = await getPushTokenOrNull();
    }
    const appVersion = Application.nativeApplicationVersion || Constants.expoConfig?.version || '';
    await registerDevice({
      device_id: deviceId,
      platform: resolvePlatform(),
      push_token: pushToken ?? undefined,
      app_version: appVersion,
    });
  } catch {
    // 注册失败静默：下次进入就绪态会重试
  }
}

/** 注销当前设备；失败静默，不阻塞本地会话退出。 */
export async function unbindDevice(): Promise<void> {
  try {
    const deviceId = await readStoredDeviceId();
    if (!deviceId) return;
    await unregisterDevice(deviceId);
  } catch {
    // 登出清理失败不阻塞本地会话
  }
}

/** 监听通知点击，回调携带通知 data；返回取消订阅函数。 */
export function subscribeTap(handler: (data: Record<string, unknown>) => void): () => void {
  try {
    const subscription = Notifications.addNotificationResponseReceivedListener((response) => {
      const data = response.notification.request.content.data ?? {};
      handler(data);
    });
    return () => subscription.remove();
  } catch {
    return () => undefined;
  }
}
