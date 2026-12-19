/**
 * 1.8.0 记忆角色 scope 关联 / 移出接口封装测试（P1-4）。
 * 后端依据 routes_memories.py:431-458：POST body `{character_id}`；
 * DELETE query `character_id`。列表回包当前不返回 scope 字段（:393-401）。
 */

import { addMemoryScope, removeMemoryScope } from '../src/api/insightApi';
import { request } from '../src/api/client';
import { memoryForwardKind } from '../src/features/me/insightModel';

jest.mock('../src/api/client', () => ({ request: jest.fn() }));

const mockedRequest = jest.mocked(request);
beforeEach(() => mockedRequest.mockReset());

describe('记忆角色关联', () => {
  it('POST /memories/{id}/scope：路径 + body {character_id}', async () => {
    mockedRequest.mockResolvedValueOnce({ id: 'm1', character_id: 'c1' });
    await addMemoryScope('m1', 'c1');
    expect(mockedRequest).toHaveBeenCalledWith('/api/app/v1/memories/m1/scope', {
      method: 'POST',
      body: { character_id: 'c1' },
    });
  });

  it('DELETE /memories/{id}/scope：路径 + query character_id', async () => {
    mockedRequest.mockResolvedValueOnce({ id: 'm1', character_id: 'c1', unbound: true });
    await removeMemoryScope('m1', 'c1');
    expect(mockedRequest).toHaveBeenCalledWith('/api/app/v1/memories/m1/scope', {
      method: 'DELETE',
      query: { character_id: 'c1' },
    });
  });

  it('记忆转发口径不变：角色映射 chat，群保持 group', () => {
    expect(memoryForwardKind('character')).toBe('chat');
    expect(memoryForwardKind('group')).toBe('group');
  });
});
