/**
 * 群管理纯逻辑测试（1.8.0 P0-4）：@ 插入文本、成员过滤、接口路径、退群门槛。
 * 网络层用 jest.mock 替换，不打真实接口。
 */

import { request } from '../src/api/client';
import {
  canLeaveGroup,
  getGroup,
  getGroupMembers,
  leaveGroup,
  renameGroup,
} from '../src/api/groupApi';
import { filterAtMembers, mentionTag, type AtMember } from '../src/features/messages/AtPicker';

jest.mock('../src/api/client', () => ({
  request: jest.fn(),
  getBaseUrl: () => 'http://localhost:8000',
}));

const mockedRequest = jest.mocked(request);
beforeEach(() => mockedRequest.mockReset());

describe('@ 插入文本', () => {
  it('生成 @名字 + 末尾空格', () => {
    expect(mentionTag('十四')).toBe('@十四 ');
  });
});

describe('成员过滤', () => {
  const members: AtMember[] = [
    { character_id: 'a', name: '十四' },
    { character_id: 'b', name: '阿岚' },
    { character_id: 'c', name: '小满' },
  ];
  it('大小写不敏感按名字匹配', () => {
    expect(filterAtMembers(members, '十四')).toEqual([members[0]]);
  });
  it('空查询 / 纯空格返回全量', () => {
    expect(filterAtMembers(members, '')).toEqual(members);
    expect(filterAtMembers(members, '   ')).toEqual(members);
  });
  it('无匹配返回空', () => {
    expect(filterAtMembers(members, 'alan')).toEqual([]);
  });
});

describe('群管理接口路径', () => {
  it('GET 群资料 / 成员列表', async () => {
    mockedRequest.mockResolvedValueOnce({});
    await getGroup('room1');
    expect(mockedRequest).toHaveBeenCalledWith('/api/app/v1/groups/room1');
    await getGroupMembers('room1');
    expect(mockedRequest).toHaveBeenCalledWith('/api/app/v1/groups/room1/members');
  });
  it('PATCH 改名带 body，DELETE 退群走 members/me', async () => {
    mockedRequest.mockResolvedValueOnce({});
    await renameGroup('room1', '我们的小群');
    expect(mockedRequest).toHaveBeenCalledWith('/api/app/v1/groups/room1', {
      method: 'PATCH',
      body: { name: '我们的小群' },
    });
    await leaveGroup('room1');
    expect(mockedRequest).toHaveBeenCalledWith('/api/app/v1/groups/room1/members/me', {
      method: 'DELETE',
    });
  });
});

describe('退群确认门槛', () => {
  it('未确认 / 处理中拦截，确认且空闲放行', () => {
    expect(canLeaveGroup({ confirmed: false, leaving: false })).toBe(false);
    expect(canLeaveGroup({ confirmed: true, leaving: true })).toBe(false);
    expect(canLeaveGroup({ confirmed: false, leaving: true })).toBe(false);
    expect(canLeaveGroup({ confirmed: true, leaving: false })).toBe(true);
  });
});
