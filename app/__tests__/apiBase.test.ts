/**
 * api/base.ts 纯函数单元测试。
 *
 * 被测范围：地址形状校验、保存值读取、优先级解析（env > app 配置 > 本机回环兜底）、
 * 手动覆盖与清除。网络探测（loadApiBase / healthy）不在纯函数测试内 mock 时间线，
 * 这里只覆盖不触网的同步路径。
 *
 * 生产地址不入源码：源码兜底只允许非敏感的本机回环地址（`http://127.0.0.1:8000`），
 * 生产地址由构建期 `EXPO_PUBLIC_API_BASE` / `EXPO_PUBLIC_API_BASE_URL` 或 app 配置 `extra.apiBase` 注入。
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

const DEFAULT_API_BASE = 'http://127.0.0.1:8000';

describe('isValidApiBase', () => {
  it('接受 http / https 地址', () => {
    expect(isValidApiBase('http://192.0.2.10')).toBe(true);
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
  const originalEnvAlt = process.env.EXPO_PUBLIC_API_BASE_URL;

  beforeEach(() => {
    delete process.env.EXPO_PUBLIC_API_BASE;
    delete process.env.EXPO_PUBLIC_API_BASE_URL;
    (Constants as unknown as { expoConfig: { extra: Record<string, unknown> } }).expoConfig = {
      extra: {},
    };
  });

  afterAll(() => {
    if (originalEnv === undefined) delete process.env.EXPO_PUBLIC_API_BASE;
    else process.env.EXPO_PUBLIC_API_BASE = originalEnv;
    if (originalEnvAlt === undefined) delete process.env.EXPO_PUBLIC_API_BASE_URL;
    else process.env.EXPO_PUBLIC_API_BASE_URL = originalEnvAlt;
  });

  it('无 env / 配置 / 保存值时回退到本机回环兜底（源码不含生产 IP）', () => {
    expect(resolveApiBase()).toBe(DEFAULT_API_BASE);
    expect(resolveApiBase()).not.toMatch(/^https?:\/\/(?!127\.0\.0\.1)/);
  });

  it('EXPO_PUBLIC_API_BASE 优先于 app 配置与兜底（去除尾部斜杠）', () => {
    process.env.EXPO_PUBLIC_API_BASE = 'http://10.0.0.5:9000/';
    expect(resolveApiBase()).toBe('http://10.0.0.5:9000');
  });

  it('EXPO_PUBLIC_API_BASE_URL 作为构建期别名同样生效', () => {
    process.env.EXPO_PUBLIC_API_BASE_URL = 'https://api.example.test/';
    expect(resolveApiBase()).toBe('https://api.example.test');
  });

  it('非 http(s) 的注入值被忽略，回落到下一级来源', () => {
    process.env.EXPO_PUBLIC_API_BASE = 'ftp://bad.test';
    (Constants as unknown as { expoConfig: { extra: Record<string, unknown> } }).expoConfig = {
      extra: { apiBase: 'http://config.test:8080' },
    };
    expect(resolveApiBase()).toBe('http://config.test:8080');
  });

  it('app.json extra.apiBase 作为次级来源', () => {
    (Constants as unknown as { expoConfig: { extra: Record<string, unknown> } }).expoConfig = {
      extra: { apiBase: 'http://config.test:8080/' },
    };
    expect(resolveApiBase()).toBe('http://config.test:8080');
  });

  it('app.json 的 extra.apiBase 为空串时不作为来源', () => {
    (Constants as unknown as { expoConfig: { extra: Record<string, unknown> } }).expoConfig = {
      extra: { apiBase: '' },
    };
    expect(resolveApiBase()).toBe(DEFAULT_API_BASE);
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
