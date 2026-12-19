/**
 * 1.8.0 日记详情接口 + 适配器测试（复审 §4 表 #5）。
 * 后端依据 routes_insight_v18.py:228-237：GET /insights/diary/{entry_id}
 * 回 `{item: {id,date,character_id,summary}}`；不存在走 404 信封。
 */

import { getDiaryDetail } from '../src/api/insightApi';
import { request } from '../src/api/client';
import { adaptDiaryDetail, adaptDiaryEntry } from '../src/features/me/insightModel';

jest.mock('../src/api/client', () => ({ request: jest.fn() }));

const mockedRequest = jest.mocked(request);
beforeEach(() => mockedRequest.mockReset());

describe('日记详情接口', () => {
  it('GET /insights/diary/{id} 路径正确并映射 item', async () => {
    mockedRequest.mockResolvedValueOnce({
      item: { id: 'd1', date: '2026-12-18', character_id: 'c1', summary: '今天一起去散步。' },
    });
    const entry = await getDiaryDetail('d1');
    expect(mockedRequest).toHaveBeenCalledWith('/api/app/v1/insights/diary/d1');
    expect(entry).toMatchObject({
      id: 'd1',
      day: '2026-12-18',
      content: '今天一起去散步。',
      title: '',
    });
  });

  it('404 / 非 2xx 由 client 抛错，屏内回退列表摘要', async () => {
    mockedRequest.mockRejectedValueOnce(new Error('日记不存在'));
    await expect(getDiaryDetail('missing')).rejects.toThrow('日记不存在');
  });
});

describe('日记详情适配器', () => {
  it('缺 item / 缺 id → null', () => {
    expect(adaptDiaryDetail(null)).toBeNull();
    expect(adaptDiaryDetail({})).toBeNull();
    expect(adaptDiaryDetail({ item: { id: '', date: '2026-12-18' } })).toBeNull();
  });

  it('正常 item → DiaryEntry：date→day、summary→content', () => {
    expect(
      adaptDiaryDetail({ item: { id: 'd1', date: '2026-12-18', summary: '聊了很久。' } }),
    ).toMatchObject({ id: 'd1', day: '2026-12-18', content: '聊了很久。', title: '' });
  });

  it('adaptDiaryEntry：字段映射与 ts 折算', () => {
    const entry = adaptDiaryEntry({ id: 'd2', date: '2026-12-19', summary: '晚安。' });
    expect(entry).toMatchObject({ day: '2026-12-19', content: '晚安。', title: '' });
    expect(entry.ts).toBe(Math.floor(new Date(2026, 11, 19).getTime() / 1000));
  });
});
