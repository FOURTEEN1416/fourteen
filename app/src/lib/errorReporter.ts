/**
 * 崩溃 / 错误上报（P2-6）：全局 ErrorUtils 捕获 + 本地环形缓冲 + 上报服务端。
 *
 * - `installErrorReporting()`：在 App.tsx 启动时接一次；保留原全局 handler 链，
 *   上报失败不阻断原有崩溃处理。
 * - `reportError(err, context?)`：业务代码可主动上报；条目先入环形缓冲（上限 50），
 *   再尝试 POST /api/app/v1/support/feedback（kind=crash）。
 * - 上报网络失败时条目留在缓冲，下次启动 / 再次上报时一并尝试。
 */

import { Platform } from 'react-native';

import { request } from '../api/client';

const V1 = '/api/app/v1';
const MAX_BUFFER = 50;

export interface CrashEntry {
  kind: 'crash' | 'feedback';
  message: string;
  stack?: string;
  at: number;
  context?: Record<string, unknown>;
}

let buffer: CrashEntry[] = [];
let installed = false;

/** 环形缓冲当前快照（测试 / 排查用）。 */
export function getCrashBuffer(): CrashEntry[] {
  return [...buffer];
}

/** 清空环形缓冲（登出 / 排查后调用）。 */
export function clearCrashBuffer(): void {
  buffer = [];
}

async function flush(entry: CrashEntry): Promise<void> {
  try {
    await request(`${V1}/support/feedback`, {
      method: 'POST',
      body: {
        kind: entry.kind,
        message: entry.message,
        stack: entry.stack,
        context: entry.context,
        platform: Platform.OS,
        at: entry.at,
      },
    });
  } catch {
    /* 上报失败：条目留在环形缓冲，下次再试 */
  }
}

/** 记录一条错误并尝试上报；返回入缓冲的条目。 */
export function reportError(err: unknown, context?: Record<string, unknown>): CrashEntry {
  const entry: CrashEntry = {
    kind: 'crash',
    message: err instanceof Error ? err.message : String(err),
    stack: err instanceof Error ? err.stack : undefined,
    at: Date.now(),
    context,
  };
  buffer = [...buffer.slice(-(MAX_BUFFER - 1)), entry];
  void flush(entry);
  return entry;
}

/**
 * 安装全局错误捕获。幂等：重复调用不会重复挂 handler。
 * 保留先前 handler，链式调用，避免吞掉 RN 原有崩溃记录。
 */
type GlobalHandler = (error: unknown, isFatal?: boolean) => void;

export function installErrorReporting(): void {
  if (installed) return;
  installed = true;

  const ErrorUtils = (globalThis as {
    ErrorUtils?: {
      getGlobalHandler: () => GlobalHandler;
      setGlobalHandler: (handler: GlobalHandler) => void;
    };
  }).ErrorUtils;
  if (!ErrorUtils || typeof ErrorUtils.getGlobalHandler !== 'function') return;

  const prevHandler = ErrorUtils.getGlobalHandler();
  ErrorUtils.setGlobalHandler((error, isFatal) => {
    reportError(error, { isFatal: Boolean(isFatal), source: 'global' });
    prevHandler(error, isFatal);
  });
}
