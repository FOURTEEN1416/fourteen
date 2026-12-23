/**
 * 敏感确认 / 客户端工具回执 API 封装测试（W9）。
 * 不触网：mock client.request，只断言路径与请求体契约。
 */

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

jest.mock('../src/api/client', () => ({ request: jest.fn() }));

import { request } from '../src/api/client';
import {
  cancelToolConfirm,
  listToolConfirms,
  resolveToolConfirm,
  submitClientToolResult,
} from '../src/api/toolConfirmApi';

const mockRequest = request as jest.Mock;

describe('resolveToolConfirm', () => {
  it('POST resolve 端点，body 带 approved 选择', async () => {
    mockRequest.mockResolvedValueOnce({ ok: true, status: 'ok' });
    await resolveToolConfirm('pc-1', true);
    expect(mockRequest).toHaveBeenCalledWith(
      '/api/app/v1/chat/tool-confirms/pc-1/resolve',
      { method: 'POST', body: { approved: true } },
    );

    await resolveToolConfirm('pc-2', false);
    expect(mockRequest).toHaveBeenLastCalledWith(
      '/api/app/v1/chat/tool-confirms/pc-2/resolve',
      { method: 'POST', body: { approved: false } },
    );
  });

  it('confirm_id 编码后再拼路径', async () => {
    mockRequest.mockResolvedValueOnce({ ok: true, status: 'ok' });
    await resolveToolConfirm('a b/1', true);
    expect(mockRequest).toHaveBeenCalledWith(
      '/api/app/v1/chat/tool-confirms/a%20b%2F1/resolve',
      { method: 'POST', body: { approved: true } },
    );
  });
});

describe('cancelToolConfirm', () => {
  it('POST cancel 端点，不执行副作用', async () => {
    mockRequest.mockResolvedValueOnce({ id: 'pc-1', status: 'cancelled' });
    await cancelToolConfirm('pc-1');
    expect(mockRequest).toHaveBeenCalledWith(
      '/api/app/v1/chat/tool-confirms/pc-1/cancel',
      { method: 'POST' },
    );
  });
});

describe('listToolConfirms', () => {
  it('GET 列表，带 session_id 查询参数', async () => {
    mockRequest.mockResolvedValueOnce({ items: [] });
    await listToolConfirms('s1');
    expect(mockRequest).toHaveBeenCalledWith('/api/app/v1/chat/tool-confirms', {
      query: { session_id: 's1' },
    });

    await listToolConfirms();
    expect(mockRequest).toHaveBeenLastCalledWith('/api/app/v1/chat/tool-confirms', {
      query: undefined,
    });
  });
});

describe('submitClientToolResult', () => {
  it('POST client-result，回传 ok / result / error', async () => {
    mockRequest.mockResolvedValueOnce({ ok: true, status: 'ok' });
    await submitClientToolResult('c1', true, { opened: true }, null);
    expect(mockRequest).toHaveBeenCalledWith('/api/app/v1/agent/client-result', {
      method: 'POST',
      body: { id: 'c1', ok: true, result: { opened: true }, error: null },
    });
  });
});
