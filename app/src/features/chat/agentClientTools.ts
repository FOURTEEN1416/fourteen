/**
 * 客户端工具执行器（2.0.0）。
 *
 * 后端通过 `client_tool_call` 事件下发需要 App 本地完成的动作；这里统一执行，
 * 结果原样回传后端。设备桥不可用 / 无障碍未开时如实返回 `{ok:false,error}`，
 * 不伪装成功；未知工具返回 `unknown_tool`。
 *
 * 纯函数部分（参数归一化、页面标识映射）可脱离 RN 单测。
 */

import { Alert, Share } from 'react-native';

import {
  deviceBack,
  deviceDumpScreen,
  deviceInputText,
  deviceOpenApp,
  deviceTap,
} from '../../lib/deviceBridgeNative';
import { navigateApp } from '../../navigation/appNavigate';

export interface ClientToolResult {
  ok: boolean;
  result: unknown;
  error?: string;
}

/** 页面标识 → 已注册深链路径（与 navigation/appNavigate.resolveRoute 对齐） */
const PAGE_MAP: Record<string, string> = {
  settings: '/settings',
  设置: '/settings',
  world: '/discover/life',
  life: '/discover/life',
  她的生活: '/discover/life',
  discover: '/discover',
  messages: '/messages',
  chat: '/messages',
};

/** 取字符串参数；空值回退 fallback。 */
export function argString(args: Record<string, unknown>, key: string, fallback = ''): string {
  const v = args[key];
  if (typeof v === 'string') return v;
  if (typeof v === 'number' || typeof v === 'boolean') return String(v);
  return fallback;
}

/** 取数值参数；非有限数回退 fallback。 */
export function argNumber(args: Record<string, unknown>, key: string, fallback = 0): number {
  const v = args[key];
  const n = typeof v === 'number' ? v : Number(v);
  return Number.isFinite(n) ? n : fallback;
}

/** 把布尔型设备桥结果归一化为工具结果；失败时带上无障碍提示。 */
function boolResult(ok: boolean, action: string): ClientToolResult {
  return ok
    ? { ok: true, result: { action, done: true } }
    : { ok: false, error: 'device_operation_failed', result: { hint: '请到设置开启无障碍' } };
}

/** 解析页面标识：命中返回路径，否则 null。 */
export function resolvePagePath(raw: string): string | null {
  const key = raw.trim().toLowerCase();
  return PAGE_MAP[key] ?? PAGE_MAP[raw.trim()] ?? null;
}

/**
 * 执行一个客户端工具。
 * @param name 工具名（client_device_screen / client_open_page / …）
 * @param args 工具参数
 */
export async function executeClientTool(
  name: string,
  args: Record<string, unknown> = {},
): Promise<ClientToolResult> {
  switch (name) {
    case 'client_device_screen': {
      const screen = await deviceDumpScreen();
      if (!screen || screen.ok === false) {
        return {
          ok: false,
          error: typeof screen?.error === 'string' ? screen.error : 'accessibility_disabled',
          result: { hint: '请到设置开启无障碍' },
        };
      }
      return { ok: true, result: screen };
    }
    case 'client_device_tap':
      return boolResult(await deviceTap(argNumber(args, 'x'), argNumber(args, 'y')), 'tap');
    case 'client_device_type':
      return boolResult(await deviceInputText(argString(args, 'text')), 'type');
    case 'client_device_back':
      return boolResult(await deviceBack(), 'back');
    case 'client_device_open_app':
      return boolResult(await deviceOpenApp(argString(args, 'package')), 'open_app');
    case 'client_open_page': {
      const raw = argString(args, 'page') || argString(args, 'name') || argString(args, 'path');
      const path = resolvePagePath(raw);
      if (!path) {
        return { ok: false, error: 'unknown_page', result: { hint: raw } };
      }
      const ok = navigateApp(path);
      return ok
        ? { ok: true, result: { page: path } }
        : { ok: false, error: 'navigation_failed', result: { page: path } };
    }
    case 'client_show_reminder': {
      const title = argString(args, 'title', '提醒');
      const time = argString(args, 'time');
      Alert.alert(title, time);
      return { ok: true, result: { title, time } };
    }
    case 'client_share_text': {
      const text = argString(args, 'text');
      try {
        await Share.share({ message: text });
        return { ok: true, result: { shared: true } };
      } catch (err) {
        return {
          ok: false,
          error: err instanceof Error ? err.message : 'share_failed',
          result: { hint: '分享未完成' },
        };
      }
    }
    default:
      return { ok: false, error: 'unknown_tool', result: { name } };
  }
}
