/**
 * api/base.ts 纯函数单元测试。
 *
 * 被测范围：地址形状校验、保存值读取、优先级解析（env > app 配置 > 内置兜底）、
 * 手动覆盖与清除。网络探测（loadApiBase / healthy）不在纯函数测试内 mock 时间线，
 * 这里只覆盖不触网的同步路径。
 *
 * 原生模块处理：expo-constants / expo-secure-store 用 jest.mock 替换为内存桩，
 * 不在源码里删测试或改实现。
 */

jest.mock('expo-constants', () => ({
  expoConfig: { extra: {} } as Record<string, unknown>,
}));

jest.mock('expo-secure-store', () => ({
  getItemAsync: jest.fn(async () => null as string | null),
  setItemAsync: jest.fn(async () => undefined),
  deleteItemAsync: jest.fn(async () => undefined),
}));

import Constants from 'expo-constants';
import {
  resolveApiBase,
  getSavedApiBase,
  setApiBase,
  isValidApiBase,
} from '../src/api/base';

const DEFAULT_API_BASE = 'http://139.199.199.174';

describe('isValidApiBase', () => {
  it('接受 http / https 地址', () => {
    expect(isValidApiBase('http://139.199.199.174')).toBe(true);
    expect(isValidApiBase('https://example.com:8000/')).toBe(true);
  });

  it('拒绝非 http(s) 协议与非法形状', () => {
    expect(isValidApiBase('ftp://example.com')).toBe(false);
    expect(isValidApiBase('not a url')).toBe(false);
    expect(isValidApiBase('127.0.0.1:8000')).toBe(false);
    expect(isValidApiBase('')).toBe(false);
    expect(isValidApiBase('   ')).toBe(false);
  });
});

describe('resolveApiBase（原生路径，无浏览器 location）', () => {
  const originalEnv = process.env.EXPO_PUBLIC_API_BASE;

  beforeEach(() => {
    delete process.env.EXPO_PUBLIC_API_BASE;
    (Constants as unknown as { expoConfig: { extra: Record<string, unknown> } }).expoConfig = {
      extra: {},
    };
  });

  afterAll(() => {
    if (originalEnv === undefined) delete process.env.EXPO_PUBLIC_API_BASE;
    else process.env.EXPO_PUBLIC_API_BASE = originalEnv;
  });

  it('无 env / 配置 / 保存值时回退到内置公网地址', () => {
    expect(resolveApiBase()).toBe(DEFAULT_API_BASE);
  });

  it('EXPO_PUBLIC_API_BASE 优先于 app 配置与兜底（去除尾部斜杠）', () => {
    process.env.EXPO_PUBLIC_API_BASE = 'http://10.0.0.5:9000/';
    expect(resolveApiBase()).toBe('http://10.0.0.5:9000');
  });

  it('app.json extra.apiBase 作为次级来源', () => {
    (Constants as unknown as { expoConfig: { extra: Record<string, unknown> } }).expoConfig = {
      extra: { apiBase: 'http://config.test:8080/' },
    };
    expect(resolveApiBase()).toBe('http://config.test:8080');
  });
});

describe('getSavedApiBase / setApiBase（原生内存态）', () => {
  it('初始无保存值返回 null', () => {
    expect(getSavedApiBase()).toBeNull();
  });

  it('setApiBase 写入后可读回，清除后回到 null', async () => {
    await setApiBase('http://saved.test/');
    expect(getSavedApiBase()).toBe('http://saved.test');

    await setApiBase('');
    expect(getSavedApiBase()).toBeNull();
  });
});
