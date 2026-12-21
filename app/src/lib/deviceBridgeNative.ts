/**
 * 设备桥原生模块安全包装（共享 lib）。
 *
 * 原生侧为 Android `AgfDeviceBridge`（AccessibilityService 封装，主控提供）：
 *  - isEnabled(): Promise<boolean>
 *  - openSettings(): void
 *  - dumpScreen(): Promise<string>（JSON 字符串，见下）
 *  - tap(x, y): Promise<boolean>
 *  - inputText(text): Promise<boolean>
 *  - back(): Promise<boolean>
 *  - openApp(packageName): Promise<boolean>
 *
 * 模块不存在 / 非 Android 平台时不抛未捕获异常：调用方拿到 null 或
 * `{ok:false, error:"当前平台不支持设备操作"}`，由调用方按需回报后端。
 *
 * dumpScreen 成功 JSON：
 *   {"ok":true,"package":"...","nodes":[{"text":"","desc":"","class":"",
 *    "editable":false,"clickable":true,"bounds":[l,t,r,b]}]}
 * 失败 JSON：{"ok":false,"error":"accessibility_disabled"|"no_active_window"|...}
 */

import { NativeModules, Platform } from 'react-native';

export interface AgfDeviceBridge {
  isEnabled(): Promise<boolean>;
  openSettings(): void;
  dumpScreen(): Promise<string>;
  tap(x: number, y: number): Promise<boolean>;
  inputText(text: string): Promise<boolean>;
  back(): Promise<boolean>;
  openApp(packageName: string): Promise<boolean>;
}

/** 取原生桥；非 Android 或模块未注册时返回 null。 */
export function getDeviceBridge(): AgfDeviceBridge | null {
  if (Platform.OS !== 'android') return null;
  const mod = (NativeModules as Record<string, AgfDeviceBridge | undefined>).AgfDeviceBridge;
  return mod ?? null;
}

/** 设备桥是否可用（供 UI 标识能力边界）。 */
export function deviceBridgeAvailable(): boolean {
  return getDeviceBridge() !== null;
}

/** 无障碍服务是否已开启；桥不可用时返回 false。 */
export async function deviceIsEnabled(): Promise<boolean> {
  const bridge = getDeviceBridge();
  if (!bridge) return false;
  try {
    return Boolean(await bridge.isEnabled());
  } catch {
    return false;
  }
}

/** 跳转系统无障碍设置（桥不可用时静默）。 */
export function deviceOpenSettings(): void {
  getDeviceBridge()?.openSettings();
}

/**
 * 读取当前窗口界面树。返回解析后的对象；解析失败时把原始字符串挂在 `raw` 上。
 * 桥不可用 / 调用失败时返回 `{ok:false,error}`。
 */
export async function deviceDumpScreen(): Promise<Record<string, unknown>> {
  const bridge = getDeviceBridge();
  if (!bridge) return { ok: false, error: '当前平台不支持设备操作' };
  try {
    const raw = await bridge.dumpScreen();
    try {
      const parsed = JSON.parse(raw) as Record<string, unknown>;
      return parsed;
    } catch {
      return { ok: false, error: '界面树返回无法解析', raw };
    }
  } catch (err) {
    return { ok: false, error: err instanceof Error ? err.message : String(err) };
  }
}

/** 点击屏幕坐标；桥不可用返回 false。 */
export async function deviceTap(x: number, y: number): Promise<boolean> {
  const bridge = getDeviceBridge();
  if (!bridge) return false;
  try {
    return Boolean(await bridge.tap(x, y));
  } catch {
    return false;
  }
}

/** 向当前输入框写入文本；桥不可用返回 false。 */
export async function deviceInputText(text: string): Promise<boolean> {
  const bridge = getDeviceBridge();
  if (!bridge) return false;
  try {
    return Boolean(await bridge.inputText(text));
  } catch {
    return false;
  }
}

/** 返回键；桥不可用返回 false。 */
export async function deviceBack(): Promise<boolean> {
  const bridge = getDeviceBridge();
  if (!bridge) return false;
  try {
    return Boolean(await bridge.back());
  } catch {
    return false;
  }
}

/** 打开指定包名应用；桥不可用返回 false。 */
export async function deviceOpenApp(packageName: string): Promise<boolean> {
  const bridge = getDeviceBridge();
  if (!bridge) return false;
  try {
    return Boolean(await bridge.openApp(packageName));
  } catch {
    return false;
  }
}
