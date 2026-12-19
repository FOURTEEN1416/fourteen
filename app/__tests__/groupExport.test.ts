/**
 * 群聊导出 API 测试（1.8.0 P0-4）：路径 / format 参数 / 文件名解析 / 错误状态。
 * 网络层用全局 fetch 桩替换，不触真实接口。
 */

import { exportGroup } from '../src/api/groupApi';

beforeEach(() => {
  jest.restoreAllMocks();
});

describe('exportGroup API', () => {
  it('GET 群导出路径带 format，解析 Content-Disposition 文件名', async () => {
    global.fetch = jest.fn().mockResolvedValue({
      ok: true,
      status: 200,
      text: async () => '# 群聊记录',
      headers: { get: () => 'attachment; filename="group-room1.md"' },
    });

    const res = await exportGroup('room1', 'md');
    expect(global.fetch).toHaveBeenCalledWith(
      expect.stringContaining('/groups/room1/export?format=md'),
      expect.objectContaining({ headers: expect.anything() }),
    );
    expect(res).toEqual({ format: 'md', filename: 'group-room1.md', content: '# 群聊记录' });
  });

  it('未带 Content-Disposition 时回退 group-{roomId}.{format} 文件名', async () => {
    global.fetch = jest.fn().mockResolvedValue({
      ok: true,
      status: 200,
      text: async (): Promise<string> => '[]',
      headers: { get: () => null },
    });

    const res = await exportGroup('room1', 'json');
    expect(res.filename).toBe('group-room1.json');
    expect(res.content).toBe('[]');
  });

  it('非 2xx 抛导出失败错误', async () => {
    global.fetch = jest.fn().mockResolvedValue({
      ok: false,
      status: 500,
      text: async () => '',
      headers: { get: () => null },
    });
    await expect(exportGroup('room1', 'md')).rejects.toThrow('导出失败（500）');
  });
});
