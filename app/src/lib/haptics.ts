/**
 * 震动反馈（P2-4）：expo-haptics 优先；不可用（Web / 原生缺失 / 设备不支持）
 * 时静默回退到 RN 内置 `Vibration`，绝不抛未捕获异常。
 *
 * 三档：
 * - light：轻触（长按菜单、选中切换）
 * - success：操作成功（消息发出、保存完成）
 * - warn：操作失败 / 警告（发送失败、表单不合法）
 */

import { Platform, Vibration } from 'react-native';

type HapticsModule = {
  notificationAsync: (type: unknown) => Promise<void>;
  impactAsync: (style: unknown) => Promise<void>;
  NotificationFeedbackType: { Success: 'success'; Warning: 'warning'; Error: 'error' };
  ImpactFeedbackStyle: { Light: 'light'; Medium: 'medium'; Heavy: 'heavy' };
};

let haptics: HapticsModule | null = null;
try {
  // eslint-disable-next-line @typescript-eslint/no-var-requires
  haptics = require('expo-haptics') as HapticsModule;
} catch {
  haptics = null;
}

export type HapticKind = 'light' | 'success' | 'warn';

/** 当前设备是否可用 expo-haptics（供 UI 决定是否展示动效反馈位）。 */
export function hapticsAvailable(): boolean {
  return Boolean(haptics) && Platform.OS !== 'web';
}

function fallback(kind: HapticKind): void {
  if (Platform.OS === 'web') return;
  try {
    if (kind === 'success') Vibration.vibrate([0, 40, 30, 40]);
    else if (kind === 'warn') Vibration.vibrate([0, 60, 40, 60]);
    else Vibration.vibrate(12);
  } catch {
    /* 设备无振动马达：静默 */
  }
}

/** 统一入口：优先系统触觉反馈，失败回退内置震动。 */
export async function haptic(kind: HapticKind): Promise<void> {
  if (!hapticsAvailable() || !haptics) {
    fallback(kind);
    return;
  }
  try {
    if (kind === 'success') {
      await haptics.notificationAsync(haptics.NotificationFeedbackType.Success);
    } else if (kind === 'warn') {
      await haptics.notificationAsync(haptics.NotificationFeedbackType.Warning);
    } else {
      await haptics.impactAsync(haptics.ImpactFeedbackStyle.Light);
    }
  } catch {
    fallback(kind);
  }
}

export const light = (): Promise<void> => haptic('light');
export const success = (): Promise<void> => haptic('success');
export const warn = (): Promise<void> => haptic('warn');
