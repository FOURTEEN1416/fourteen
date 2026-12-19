/**
 * 账号导出纯逻辑测试（1.8.0）：分页聚合、Markdown / JSON 文本生成、文件名。
 * 不触网、不读真实存储。
 */

import {
  accountExportFileName,
  buildAccountExportJson,
  buildAccountExportMarkdown,
  collectAllChatPages,
  type AccountExportData,
} from '../src/lib/exportFile';
import type { ExportChatItem, ExportManifest } from '../src/api/accountApi';

const item = (id: string, role: string, content: string, createdAt: number): ExportChatItem => ({
  message_id: id,
  role,
  content,
  created_at: createdAt,
});

const manifest: ExportManifest = {
  sections: [{ key: 'memories', name: '记忆', count: 2 }],
  session_keys: ['k1'],
  generated_at: '2026-12-19T00:00:00Z',
};

const data: AccountExportData = {
  manifest,
  sessions: {
    k1: [
      item('m1', 'user', '你好', 1700000000),
      item('m2', 'character', '你呀', 1700000001),
    ],
  },
};

describe('collectAllChatPages 分页聚合', () => {
  it('循环拉完所有页直到 next_cursor 为空', async () => {
    const fetchPage = jest
      .fn()
      .mockResolvedValueOnce({
        messages: [item('m1', 'user', '你好', 1)],
        next_cursor: 2,
      })
      .mockResolvedValueOnce({
        messages: [item('m2', 'character', '你呀', 2)],
        next_cursor: null,
      });

    const items = await collectAllChatPages(fetchPage, 'k1');
    expect(items.map((i) => i.message_id)).toEqual(['m1', 'm2']);
    expect(fetchPage).toHaveBeenCalledTimes(2);
    expect(fetchPage).toHaveBeenNthCalledWith(1, 'k1', null);
    expect(fetchPage).toHaveBeenNthCalledWith(2, 'k1', 2);
  });

  it('跨页重复下发的消息按 message_id 去重', async () => {
    const fetchPage = jest
      .fn()
      .mockResolvedValueOnce({ messages: [item('m1', 'user', 'a', 1), item('m2', 'character', 'b', 2)], next_cursor: 3 })
      .mockResolvedValueOnce({ messages: [item('m2', 'character', 'b', 2), item('m3', 'user', 'c', 3)], next_cursor: null });

    const items = await collectAllChatPages(fetchPage, 'k1');
    expect(items.map((i) => i.message_id)).toEqual(['m1', 'm2', 'm3']);
  });

  it('达到 maxPages 上限即停止，防止游标不前进导致死循环', async () => {
    let n = 0;
    const fetchPage = jest.fn().mockImplementation(async () => {
      n += 1;
      return { messages: [item(`mx${n}`, 'user', 'x', n)], next_cursor: 99 };
    });
    const items = await collectAllChatPages(fetchPage, 'k1', { maxPages: 3 });
    expect(fetchPage).toHaveBeenCalledTimes(3);
    expect(items).toHaveLength(3);
  });
});

describe('导出文本生成', () => {
  it('Markdown 含清单、角色标注与消息正文', () => {
    const md = buildAccountExportMarkdown(data);
    expect(md).toContain('# 我的账号数据导出');
    expect(md).toContain('记忆：2 条');
    expect(md).toContain('**我**');
    expect(md).toContain('你好');
    expect(md).toContain('你呀');
  });

  it('JSON 保持清单与会话消息原结构，可序列化回读', () => {
    const parsed = JSON.parse(buildAccountExportJson(data)) as {
      sections: unknown[];
      sessions: Array<{ session_key: string; messages: ExportChatItem[] }>;
    };
    expect(parsed.sections).toHaveLength(1);
    expect(parsed.sessions).toHaveLength(1);
    expect(parsed.sessions[0].session_key).toBe('k1');
    expect(parsed.sessions[0].messages).toHaveLength(2);
  });

  it('空会话也能生成合法文本', () => {
    const empty: AccountExportData = { manifest: { sections: [], session_keys: [], generated_at: null }, sessions: {} };
    expect(() => buildAccountExportMarkdown(empty)).not.toThrow();
    expect(() => buildAccountExportJson(empty)).not.toThrow();
    expect(JSON.parse(buildAccountExportJson(empty)).sessions).toEqual([]);
  });
});

describe('文件名', () => {
  it('带时间戳与格式后缀，md / json 均可', () => {
    expect(accountExportFileName('md')).toMatch(/^account-export-\d{8}-\d{4}\.md$/);
    expect(accountExportFileName('json')).toMatch(/^account-export-\d{8}-\d{4}\.json$/);
  });
});
