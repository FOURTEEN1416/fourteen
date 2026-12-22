/**
 * 应用锁（appLock.ts）单元测试。
 *
 * 原生模块处理：expo-secure-store 用内存 Map 桩替换；expo-local-authentication
 * 用 jest.fn 桩替换，按用例切硬件 / 录入 / 识别结果。不触网、不依赖 RN 运行时。
 */

const mockStore = new Map<string, string>();

jest.mock('expo-secure-store', () => ({
  getItemAsync: jest.fn(async (key: string) => mockStore.get(key) ?? null),
  setItemAsync: jest.fn(async (key: string, value: string) => {
    mockStore.set(key, value);
  }),
  deleteItemAsync: jest.fn(async (key: string) => {
    mockStore.delete(key);
  }),
}));

jest.mock('expo-local-authentication', () => ({
  hasHardwareAsync: jest.fn(async () => true),
  isEnrolledAsync: jest.fn(async () => true),
  authenticateAsync: jest.fn(async () => ({ success: true })),
}));

import * as LocalAuthentication from 'expo-local-authentication';
import {
  authenticateBiometric,
  biometricAvailable,
  disableLock,
  hasPin,
  isLockEnabled,
  isValidPin,
  lockGateView,
  sanitizePinInput,
  setupPin,
  validatePinPair,
  verifyPin,
} from '../src/lib/appLock';

const mockedHasHardware = jest.mocked(LocalAuthentication.hasHardwareAsync);
const mockedIsEnrolled = jest.mocked(LocalAuthentication.isEnrolledAsync);
const mockedAuthenticate = jest.mocked(LocalAuthentication.authenticateAsync);

beforeEach(() => {
  mockStore.clear();
  mockedHasHardware.mockResolvedValue(true);
  mockedIsEnrolled.mockResolvedValue(true);
  mockedAuthenticate.mockResolvedValue({ success: true });
});

describe('isValidPin 边界', () => {
  it('6 位数字通过', () => {
    expect(isValidPin('123456')).toBe(true);
  });

  it('位数不足 / 超长 / 非数字 / 空串拒绝', () => {
    expect(isValidPin('12345')).toBe(false);
    expect(isValidPin('1234567')).toBe(false);
    expect(isValidPin('abcdef')).toBe(false);
    expect(isValidPin('12345a')).toBe(false);
    expect(isValidPin('12 456')).toBe(false);
    expect(isValidPin('')).toBe(false);
  });
});

describe('sanitizePinInput 归一化', () => {
  it('剔除非数字并截断到 6 位', () => {
    expect(sanitizePinInput('12ab34')).toBe('1234');
    expect(sanitizePinInput('123456789')).toBe('123456');
    expect(sanitizePinInput(' 12 3 ')).toBe('123');
    expect(sanitizePinInput('')).toBe('');
  });
});

describe('validatePinPair 两次一致校验', () => {
  it('格式合法且一致通过', () => {
    expect(validatePinPair('123456', '123456')).toEqual({ ok: true });
  });

  it('PIN 格式非法归 format', () => {
    expect(validatePinPair('12345', '12345')).toEqual({ ok: false, reason: 'format' });
    expect(validatePinPair('abcdef', 'abcdef')).toEqual({ ok: false, reason: 'format' });
  });

  it('两次不一致归 mismatch', () => {
    expect(validatePinPair('123456', '654321')).toEqual({ ok: false, reason: 'mismatch' });
  });
});

describe('开启 / 校验 / 关闭链路', () => {
  it('setupPin 后锁开启，PIN 校验真 / 假各自正确', async () => {
    await expect(setupPin('654321')).resolves.toBe(true);
    await expect(isLockEnabled()).resolves.toBe(true);
    await expect(hasPin()).resolves.toBe(true);
    await expect(verifyPin('654321')).resolves.toBe(true);
    await expect(verifyPin('000000')).resolves.toBe(false);
  });

  it('非法 PIN 不落库、不开启锁', async () => {
    await expect(setupPin('123')).resolves.toBe(false);
    await expect(isLockEnabled()).resolves.toBe(false);
    await expect(hasPin()).resolves.toBe(false);
  });

  it('disableLock 后锁关闭，PIN 校验失败且本地无 PIN', async () => {
    await setupPin('654321');
    await disableLock();
    await expect(isLockEnabled()).resolves.toBe(false);
    await expect(hasPin()).resolves.toBe(false);
    await expect(verifyPin('654321')).resolves.toBe(false);
  });
});

describe('biometricAvailable 能力探测', () => {
  it('有硬件且已录入 → true', async () => {
    await expect(biometricAvailable()).resolves.toBe(true);
  });

  it('无硬件 / 未录入 → false', async () => {
    mockedHasHardware.mockResolvedValue(false);
    await expect(biometricAvailable()).resolves.toBe(false);

    mockedHasHardware.mockResolvedValue(true);
    mockedIsEnrolled.mockResolvedValue(false);
    await expect(biometricAvailable()).resolves.toBe(false);
  });
});

describe('authenticateBiometric 结构化结果', () => {
  it('识别成功 → success', async () => {
    await expect(authenticateBiometric()).resolves.toEqual({ status: 'success' });
  });

  it('识别失败 → failed 并带原因', async () => {
    mockedAuthenticate.mockResolvedValue({ success: false, error: 'user_cancel' });
    await expect(authenticateBiometric()).resolves.toEqual({
      status: 'failed',
      reason: 'user_cancel',
    });
  });

  it('能力不可用 → unavailable，不绕开', async () => {
    mockedHasHardware.mockResolvedValue(false);
    await expect(authenticateBiometric()).resolves.toEqual({ status: 'unavailable' });
  });
});

describe('lockGateView 应用锁门决策', () => {
  it('boot / login / consent / offline 不经过应用锁，直接放行内容', () => {
    for (const status of ['boot', 'login', 'consent', 'offline']) {
      expect(lockGateView(status, 'checking')).toBe('content');
      expect(lockGateView(status, 'locked')).toBe('content');
    }
  });

  it('ready 态才显示 checking / locked，unlocked 放行', () => {
    expect(lockGateView('ready', 'checking')).toBe('checking');
    expect(lockGateView('ready', 'locked')).toBe('locked');
    expect(lockGateView('ready', 'unlocked')).toBe('content');
  });
});