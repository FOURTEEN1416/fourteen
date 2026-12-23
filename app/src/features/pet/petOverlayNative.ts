/**
 * 系统桌面悬浮窗原生模块安全包装（1.9.1）。
 *
 * 原生侧为 Android `AgfPetOverlay`（主控实现 Kotlin）：
 *  - hasPermission(): Promise<boolean>
 *  - openSettings(): void
 *  - start(options): Promise<boolean>
 *  - update(options): Promise<boolean>
 *  - stop(): Promise<boolean>
 *  - isRunning(): Promise<boolean>
 *  - consumeClosed(): Promise<boolean>（读取并清除「悬浮窗被关闭」标志位）
 *
 * 模块不存在 / 非 Android 平台时不抛未捕获异常：所有 Promise 回落 false，
 * 权限跳转静默 no-op。App 内桌宠与系统悬浮窗共用同一份角色 / 状态 / 台词。
 */

import { NativeEventEmitter, NativeModules, Platform } from 'react-native';

export interface PetOverlayOptions {
  /** 角色素材键：shisi / alan / xiaoman / generic */
  character: string;
  /** 精灵状态：idle / happy / sleep / read / listen */
  state: string;
  /** 头顶气泡短句（空串＝不显示） */
  text: string;
}

interface AgfPetOverlay {
  hasPermission(): Promise<boolean>;
  openSettings(): void;
  start(options: PetOverlayOptions): Promise<boolean>;
  update(options: Partial<PetOverlayOptions>): Promise<boolean>;
  stop(): Promise<boolean>;
  isRunning(): Promise<boolean>;
  /** 读取并清除「悬浮窗被关闭」标志位（事件丢失时的前台兜底）。 */
  consumeClosed(): Promise<boolean>;
}

/** 取原生悬浮窗模块；非 Android 或未注册时返回 null。 */
function getPetOverlay(): AgfPetOverlay | null {
  if (Platform.OS !== 'android') return null;
  const mod = (NativeModules as Record<string, AgfPetOverlay | undefined>).AgfPetOverlay;
  return mod ?? null;
}

/** 关闭事件名（与原生 AgfPetOverlayModule 对齐）。 */
export const PET_OVERLAY_CLOSED_EVENT = 'AgfPetOverlayClosed';

let emitter: NativeEventEmitter | null = null;

/** 订阅系统悬浮窗被 × 关闭；返回退订函数。模块不可用返回空退订。 */
export function addPetOverlayClosedListener(callback: () => void): () => void {
  const mod = getPetOverlay();
  if (!mod) return () => undefined;
  if (!emitter) emitter = new NativeEventEmitter(mod as never);
  const sub = emitter.addListener(PET_OVERLAY_CLOSED_EVENT, () => callback());
  return () => sub.remove();
}

/** 是否已获得系统悬浮窗权限；模块不可用返回 false。 */
export async function hasSystemOverlayPermission(): Promise<boolean> {
  const mod = getPetOverlay();
  if (!mod?.hasPermission) return false;
  try {
    return Boolean(await mod.hasPermission());
  } catch {
    return false;
  }
}

/** 跳转系统悬浮窗权限设置；模块不可用静默 no-op。 */
export function requestSystemOverlayPermission(): void {
  const mod = getPetOverlay();
  if (!mod?.openSettings) return;
  try {
    mod.openSettings();
  } catch {
    /* 原生未注册：忽略 */
  }
}

/** 启动系统桌面悬浮窗；成功返回 true，模块不可用 / 失败返回 false。 */
export async function startSystemOverlay(opts: PetOverlayOptions): Promise<boolean> {
  const mod = getPetOverlay();
  if (!mod?.start) return false;
  try {
    return Boolean(await mod.start(opts));
  } catch {
    return false;
  }
}

/** 同步更新悬浮窗角色 / 状态 / 台词；成功返回 false 以外的布尔值。 */
export async function updateSystemOverlay(opts: Partial<PetOverlayOptions>): Promise<boolean> {
  const mod = getPetOverlay();
  if (!mod?.update) return false;
  try {
    return Boolean(await mod.update(opts));
  } catch {
    return false;
  }
}

/** 停止系统桌面悬浮窗；成功返回 true，模块不可用 / 失败返回 false。 */
export async function stopSystemOverlay(): Promise<boolean> {
  const mod = getPetOverlay();
  if (!mod?.stop) return false;
  try {
    return Boolean(await mod.stop());
  } catch {
    return false;
  }
}

/** 系统悬浮窗当前是否在运行；模块不可用返回 false。 */
export async function isSystemOverlayRunning(): Promise<boolean> {
  const mod = getPetOverlay();
  if (!mod?.isRunning) return false;
  try {
    return Boolean(await mod.isRunning());
  } catch {
    return false;
  }
}

/**
 * 前台兜底：读取并清除「悬浮窗被关闭」标志位。
 * 用于原生事件因进程死亡 / 订阅时机丢失时，App 回到前台仍能把开关回写关闭。
 */
export async function consumeOverlayClosedFlag(): Promise<boolean> {
  const mod = getPetOverlay();
  if (!mod?.consumeClosed) return false;
  try {
    return Boolean(await mod.consumeClosed());
  } catch {
    return false;
  }
}
