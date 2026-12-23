/**
 * openAppLink 客户端工具分支测试（W4）。
 * 不触网：Linking 与 integrationApi 均替身；覆盖直接拉起、TARGET_APP_MISSING 降级、
 * ticket 签发链路与签发失败分支。
 */

jest.mock('react-native', () => ({
  Alert: { alert: jest.fn() },
  Share: { share: jest.fn() },
  Linking: { openURL: jest.fn() },
  Platform: { OS: 'ios', select: <T,>(opts: Record<string, T>): T => opts.ios ?? opts.default },
  NativeModules: {},
}));

jest.mock('../src/api/integrationApi', () => ({
  createIntegrationTicket: jest.fn(),
}));

jest.mock('expo-secure-store', () => {
  const store: Record<string, string> = {};
  return {
    getItemAsync: async (key: string) => store[key] ?? null,
    setItemAsync: async (key: string, value: string) => {
      store[key] = value;
    },
    deleteItemAsync: async (key: string) => {
      delete store[key];
    },
  };
});

import { Linking } from 'react-native';
import { createIntegrationTicket } from '../src/api/integrationApi';
import {
  buildAppLinkUri,
  classifyLinkOpenError,
  executeClientTool,
} from '../src/features/chat/agentClientTools';

const mockOpenURL = Linking.openURL as jest.Mock;
const mockTicket = createIntegrationTicket as jest.Mock;

describe('buildAppLinkUri（纯函数）', () => {
  it('直接给 uri / launch_uri 时原样使用', () => {
    expect(buildAppLinkUri({ uri: 'https://example.com/x' })).toBe('https://example.com/x');
    expect(buildAppLinkUri({ launch_uri: 'aiy_test://open?src=aiy' })).toBe('aiy_test://open?src=aiy');
  });

  it('按 scheme://host 拼 problem / ticket / src=aiy', () => {
    expect(buildAppLinkUri({ scheme: 'aiy_test', host: 'open', problem_id: 'p-1', ticket: 't-1' })).toBe(
      'aiy_test://open?problem=p-1&ticket=t-1&src=aiy',
    );
  });

  it('payload 作为 problem_id 的兼容回退拼进 URI', () => {
    expect(buildAppLinkUri({ scheme: 'aiy_test', payload: 'p-payload' })).toBe(
      'aiy_test://open?problem=p-payload&src=aiy',
    );
  });

  it('缺 scheme 返回空串，不编造地址', () => {
    expect(buildAppLinkUri({})).toBe('');
    expect(buildAppLinkUri({ problem_id: 'p-1' })).toBe('');
  });
});

describe('classifyLinkOpenError', () => {
  it('统一映射为结构化 TARGET_APP_MISSING', () => {
    expect(classifyLinkOpenError(new Error('no app'))).toBe('TARGET_APP_MISSING');
    expect(classifyLinkOpenError(null)).toBe('TARGET_APP_MISSING');
  });
});

describe('executeClientTool(open_app_link)', () => {
  beforeEach(() => {
    mockOpenURL.mockReset();
    mockTicket.mockReset();
  });

  it('直接给 uri 且可拉起：返回 opened=true', async () => {
    mockOpenURL.mockResolvedValue(undefined);
    const res = await executeClientTool('open_app_link', { uri: 'aiy_test://open?ticket=t&src=aiy' });
    expect(res.ok).toBe(true);
    expect(res.result).toEqual({ uri: 'aiy_test://open?ticket=t&src=aiy', opened: true });
  });

  it('拉起失败：结构化 TARGET_APP_MISSING，带 fallback_url 与 WebView 兜底开关位（默认关）', async () => {
    mockOpenURL.mockRejectedValue(new Error('no app'));
    const res = await executeClientTool('open_app_link', {
      uri: 'aiy_test://open',
      fallback_url: 'https://dl.example.com/app.apk',
    });
    expect(res.ok).toBe(false);
    expect(res.error).toBe('TARGET_APP_MISSING');
    const result = res.result as Record<string, unknown>;
    expect(result.fallback_url).toBe('https://dl.example.com/app.apk');
    expect(result.webview_fallback_enabled).toBe(false);
  });

  it('入参带 problem_id：先向后端签 ticket，用后端 launch_uri 拉起', async () => {
    mockTicket.mockResolvedValue({
      ticket: 't-9',
      launch_uri: 'aiy_test://open?ticket=t-9&src=aiy',
      expires_at: '',
    });
    mockOpenURL.mockResolvedValue(undefined);
    const res = await executeClientTool('open_app_link', { scheme: 'aiy_test', problem_id: 'p-9' });
    expect(mockTicket).toHaveBeenCalledWith(expect.objectContaining({ problem_id: 'p-9' }));
    expect(res.ok).toBe(true);
    expect((res.result as Record<string, unknown>).uri).toBe('aiy_test://open?ticket=t-9&src=aiy');
  });

  it('传 payload 也能签票并把 ticket 拼进 URI（MessageBubble 入参兼容）', async () => {
    mockTicket.mockResolvedValue({
      ticket: 't-payload',
      launch_uri: 'aiy_test://open?ticket=t-payload&src=aiy',
      expires_at: '',
    });
    mockOpenURL.mockResolvedValue(undefined);
    const res = await executeClientTool('open_app_link', { scheme: 'aiy_test', payload: 'p-payload' });
    expect(mockTicket).toHaveBeenCalledWith(expect.objectContaining({ problem_id: 'p-payload' }));
    expect(res.ok).toBe(true);
    expect((res.result as Record<string, unknown>).uri).toBe('aiy_test://open?ticket=t-payload&src=aiy');
  });

  it('缺业务 id 不签发无效票：按 scheme 拼普通 URL 直接拉起', async () => {
    mockOpenURL.mockResolvedValue(undefined);
    const res = await executeClientTool('open_app_link', { scheme: 'aiy_test' });
    expect(mockTicket).not.toHaveBeenCalled();
    expect(res.ok).toBe(true);
    expect((res.result as Record<string, unknown>).uri).toBe('aiy_test://open?src=aiy');
  });

  it('ticket 签发失败：error=ticket_failed，不拉起应用', async () => {
    mockTicket.mockRejectedValue(new Error('network'));
    const res = await executeClientTool('open_app_link', { scheme: 'aiy_test', problem_id: 'p-1' });
    expect(res.ok).toBe(false);
    expect(res.error).toBe('ticket_failed');
    expect(mockOpenURL).not.toHaveBeenCalled();
  });
});
