/**
 * 1.8.0 账号自服务 / 通知中心纯逻辑测试。
 *
 * 覆盖：
 * - 导出聊天分页累积（追加 + 按 message_id 去重）；
 * - 注销二次确认门槛（逐字输入确认文案才放行）；
 * - LLM 密钥掩码回显（只取掩码，明文不落到界面）；
 * - 未读汇总（total 优先，回落 by_kind 分类计数，夹紧非负）。
 *
 * 网络层不触网；expo-constants / expo-secure-store 用内存桩替换。
 */

jest.mock('expo-constants', () => ({
  expoConfig: { extra: {} } as Record<string, unknown>,
}));

jest.mock('expo-secure-store', () => ({
  getItemAsync: jest.fn(async () => null as string | null),
  setItemAsync: jest.fn(async () => undefined),
  deleteItemAsync: jest.fn(async () => undefined),
}));

import {
  accumulateChats,
  passDeleteGate,
  CONFIRM_DELETE_TEXT,
  type ExportChatItem,
} from '../src/api/accountApi';
import { maskedApiKey, type LlmProviderEntry } from '../src/api/diagApi';
import { unreadTotal, type UnreadSummary } from '../src/api/noticeApi';

const chat = (messageId: string, createdAt: number): ExportChatItem => ({
  message_id: messageId,
  role: 'her',
  content: `消息 ${messageId}`,
  created_at: createdAt,
});

function entry(overrides: Partial<LlmProviderEntry>): LlmProviderEntry {
  return {
    key: 'deepseek',
    name: 'DeepSeek',
    model: 'deepseek-chat',
    api_base: 'https://example.com',
    enabled: true,
    is_special: false,
    is_preset: false,
    has_key: false,
    api_key: '',
    ...overrides,
  };
}

describe('导出聊天分页累积', () => {
  it('第一批落库，第二批追加在其后，条目不被覆盖', () => {
    const page1 = [chat('m1', 1), chat('m2', 2)];
    const page2 = [chat('m3', 3)];

    const afterFirst = accumulateChats([], page1);
    expect(afterFirst).toHaveLength(2);

    const afterSecond = accumulateChats(afterFirst, page2);
    expect(afterSecond).toHaveLength(3);
    expect(afterSecond.map((item) => item.message_id)).toEqual(['m1', 'm2', 'm3']);
  });

  it('重复下发的同一条按 message_id 去重，不重复计入', () => {
    const page1 = [chat('m1', 1), chat('m2', 2)];
    const page2 = [chat('m2', 2), chat('m3', 3)];

    const merged = accumulateChats(accumulateChats([], page1), page2);
    expect(merged).toHaveLength(3);
    expect(merged.map((item) => item.message_id)).toEqual(['m1', 'm2', 'm3']);
  });

  it('空批次不改变已有条目', () => {
    const existing = [chat('m1', 1)];
    expect(accumulateChats(existing, [])).toEqual(existing);
  });
});

describe('注销二次确认门槛', () => {
  it('逐字输入确认文案才通过（允许首尾空格）', () => {
    expect(passDeleteGate(CONFIRM_DELETE_TEXT)).toBe(true);
    expect(passDeleteGate(`  ${CONFIRM_DELETE_TEXT}  `)).toBe(true);
  });

  it('空、错词、多写一字都不通过', () => {
    expect(passDeleteGate('')).toBe(false);
    expect(passDeleteGate('删除')).toBe(false);
    expect(passDeleteGate(`${CONFIRM_DELETE_TEXT}账号`)).toBe(false);
  });
});

describe('LLM 密钥掩码回显', () => {
  it('已保存密钥时只回显服务端给的掩码串，不拼接明文', () => {
    const e = entry({ has_key: true, api_key: 'sk-****1234' });
    expect(maskedApiKey(e)).toBe('sk-****1234');
  });

  it('未保存密钥时回显空串，即使传入明文也不展示', () => {
    expect(maskedApiKey(entry({ has_key: false }))).toBe('');
    expect(maskedApiKey(entry({ has_key: false, api_key: 'sk-secret-xyz' }))).toBe('');
  });

  it('掩码字段缺失时回落空串', () => {
    expect(maskedApiKey(entry({ has_key: true, api_key: '' }))).toBe('');
  });
});

describe('未读汇总', () => {
  it('优先使用 total', () => {
    expect(unreadTotal({ total: 5 })).toBe(5);
    expect(unreadTotal({ total: 0, by_kind: { notice: 2, message: 3 } })).toBe(0);
  });

  it('total 缺失时回落 by_kind 各分类计数', () => {
    expect(unreadTotal({ by_kind: { notice: 2, message: 3 } })).toBe(5);
    expect(unreadTotal({})).toBe(0);
  });

  it('负数被夹紧到 0', () => {
    expect(unreadTotal({ total: -4 })).toBe(0);
    expect(unreadTotal({ by_kind: { notice: -1, message: -2 } })).toBe(0);
  });
});

// 类型守卫：确保 UnreadSummary 形状与契约一致
const _shape: UnreadSummary = { total: 1, by_kind: { notice: 1, message: 0 } };
void _shape;
