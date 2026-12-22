/**
 * App 锁（P2-1）：生物识别优先，失败 / 无硬件时回退本地 6 位 PIN。
 *
 * 设计要点
 * --------
 * - 开关与 PIN 落 expo-secure-store；Web / 原生存储不可用时静默降级为「未上锁」。
 * - 生物识别能力由 expo-local-authentication 探测；未 enrolled / 拒绝时，
 *   调用方走 PIN 输入流程（verifyPin）。
 * - 本模块不渲染界面：App.tsx 的 LockGate 负责生物识别弹窗与 PIN 输入框。
 * - 失败回退链：生物识别 → 6 位 PIN；PIN 连续错误不锁死账号，只在 UI 提示。
 */

import * as LocalAuthentication from 'expo-local-authentication';
import * as SecureStore from 'expo-secure-store';
import { Platform } from 'react-native';

const K_ENABLED = 'agf.appLock.enabled';
const K_PIN = 'agf.appLock.pin';

/** 6 位数字 PIN 格式校验（纯函数，便于测试）。 */
export function isValidPin(pin: string): boolean {
  return /^\d{6}$/.test(pin);
}

async function readFlag(key: string): Promise<boolean> {
  try {
    return (await SecureStore.getItemAsync(key)) === '1';
  } catch {
    return false;
  }
}

async function writeFlag(key: string, value: boolean): Promise<void> {
  try {
    await SecureStore.setItemAsync(key, value ? '1' : '0');
  } catch {
    /* 存储不可用：不阻断本次操作 */
  }
}

/** 锁是否开启（含已设置 PIN）。 */
export async function isLockEnabled(): Promise<boolean> {
  return readFlag(K_ENABLED);
}

/** 本地是否已存 PIN（未开生物识别时的回退凭证）。 */
export async function hasPin(): Promise<boolean> {
  try {
    return Boolean(await SecureStore.getItemAsync(K_PIN));
  } catch {
    return false;
  }
}

/** 设置 PIN 并开启锁；格式不合法返回 false，不落库。 */
export async function setupPin(pin: string): Promise<boolean> {
  if (!isValidPin(pin)) return false;
  try {
    await SecureStore.setItemAsync(K_PIN, pin);
    await writeFlag(K_ENABLED, true);
    return true;
  } catch {
    return false;
  }
}

/** 关闭锁并清除 PIN（退出锁 / 用户主动关闭时调用）。 */
export async function disableLock(): Promise<void> {
  try {
    await SecureStore.deleteItemAsync(K_PIN);
  } catch {
    /* noop */
  }
  await writeFlag(K_ENABLED, false);
}

/** 校验 PIN；存储不可用或 PIN 为空时返回 false。 */
export async function verifyPin(pin: string): Promise<boolean> {
  if (!isValidPin(pin)) return false;
  try {
    const stored = await SecureStore.getItemAsync(K_PIN);
    return stored === pin;
  } catch {
    return false;
  }
}

/** 设备是否具备可 enrolled 的生物识别硬件（Web / 无硬件返回 false）。 */
export async function biometricAvailable(): Promise<boolean> {
  if (Platform.OS === 'web') return false;
  try {
    const [hardware, enrolled] = await Promise.all([
      LocalAuthentication.hasHardwareAsync(),
      LocalAuthentication.isEnrolledAsync(),
    ]);
    return Boolean(hardware && enrolled);
  } catch {
    return false;
  }
}

/** 输入归一化：只保留数字，截断到 6 位（纯函数，便于测试）。 */
export function sanitizePinInput(raw: string): string {
  return raw.replace(/\D/g, '').slice(0, 6);
}

export type PinPairResult =
  | { ok: true }
  | { ok: false; reason: 'format' | 'mismatch' };

/** 校验新 PIN 与确认 PIN：格式合法且两次一致。 */
export function validatePinPair(pin: string, confirm: string): PinPairResult {
  if (!isValidPin(pin)) return { ok: false, reason: 'format' };
  if (pin !== confirm) return { ok: false, reason: 'mismatch' };
  return { ok: true };
}

export type BiometricResult =
  | { status: 'success' }
  | { status: 'failed'; reason: string }
  | { status: 'unavailable' };

/**
 * 调起系统生物识别弹窗。
 * 不可用 / 用户取消 / 识别失败均返回结构化结果，由调用方决定是否切 PIN 流程。
 */
export async function authenticateBiometric(): Promise<BiometricResult> {
  if (!(await biometricAvailable())) return { status: 'unavailable' };
  try {
    const result = await LocalAuthentication.authenticateAsync({
      promptMessage: '解锁「唯一的你」',
      cancelLabel: '用 PIN 解锁',
      disableDeviceFallback: false,
    });
    if (result.success) return { status: 'success' };
    return { status: 'failed', reason: result.error ?? '生物识别未通过' };
  } catch (err) {
    return { status: 'failed', reason: err instanceof Error ? err.message : '生物识别不可用' };
  }
}

export type LockGatePhase = 'checking' | 'locked' | 'unlocked';
export type LockGateView = 'content' | 'checking' | 'locked';

/**
 * 应用锁门的渲染决策（纯函数）。
 * 只有 ready 态才经过应用锁；boot/login/consent 态必须直接放行内容，
 * 否则 checking 空 View 会把登录页挡成空白页。
 */
export function lockGateView(status: string, phase: LockGatePhase): LockGateView {
  if (status !== 'ready') return 'content';
  if (phase === 'checking') return 'checking';
  if (phase === 'locked') return 'locked';
  return 'content';
}
