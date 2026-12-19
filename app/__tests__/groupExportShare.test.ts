/**
 * 群聊导出「写文件 + 系统分享」动作测试（1.8.0 P0-4）。
 * expo-file-system 与两个 api 模块用桩替换；Share 断言调用参数，不触真实存储 / 网络。
 */

import { Share } from 'react-native';

import { exportGroup } from '../src/api/groupApi';
import { exportGroupAndShare } from '../src/features/messages/chatThreadActions';

jest.mock('expo-file-system', () => {
  const write = jest.fn();
  return {
    Paths: { cache: 'cache' },
    File: jest.fn().mockImplementation((_dir: string, name: string) => ({
      uri: `file://cache/${name}`,
      write,
    })),
    __write: write,
  };
});

jest.mock('react-native', () => ({
  Share: { share: jest.fn().mockResolvedValue({}) },
}));

jest.mock('../src/api/chatManageApi', () => ({
  clearThreadMessages: jest.fn(),
  exportThread: jest.fn(),
}));

jest.mock('../src/api/groupApi', () => ({
  exportGroup: jest.fn(),
}));

// eslint-disable-next-line @typescript-eslint/no-var-requires
const FileSystem = require('expo-file-system') as { __write: jest.Mock };
const mockWrite = FileSystem.__write;
const mockedExportGroup = jest.mocked(exportGroup);

beforeEach(() => {
  jest.clearAllMocks();
});

describe('exportGroupAndShare', () => {
  it('写缓存文件并拉起系统分享，返回文件名与字节数', async () => {
    mockedExportGroup.mockResolvedValue({
      format: 'md',
      filename: 'group-room1.md',
      content: '# 群聊记录',
    });

    const outcome = await exportGroupAndShare('room1', 'md');

    expect(mockWrite).toHaveBeenCalledWith('# 群聊记录');
    expect(Share.share).toHaveBeenCalledWith({
      title: 'group-room1.md',
      message: '群聊记录导出',
      url: 'file://cache/group-room1.md',
    });
    expect(outcome).toEqual({ filename: 'group-room1.md', bytes: '# 群聊记录'.length });
  });

  it('导出失败时向上抛错，不写文件不调分享', async () => {
    mockedExportGroup.mockRejectedValue(new Error('导出失败（500）'));
    await expect(exportGroupAndShare('room1', 'md')).rejects.toThrow('导出失败（500）');
    expect(mockWrite).not.toHaveBeenCalled();
    expect(Share.share).not.toHaveBeenCalled();
  });
});
