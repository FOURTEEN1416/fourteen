/**
 * messageFromApp 多气泡分段测试（1.5.1）。
 *
 * 覆盖：服务端 bubbles 优先、旧服务端换行拆分回退、空 / 空白 bubbles 回退、
 * 字段缺失兼容、撤回墓碑 bubbles 为空。不触网、不依赖原生模块。
 */

import type { AppMessage, GroupEventView } from '../src/shared/contracts';
import {
  lineFromGroupEvent,
  messageFromApp,
  sanitizeReasoningText,
} from '../src/features/messages/model';

function makeMsg(over: Partial<AppMessage> = {}): AppMessage {
  return {
    message_id: 'm1',
    thread_id: 't1',
    client_msg_id: 'c1',
    sender: { kind: 'character', id: 'shisi', name: '她', avatar_url: '' },
    text: '你好',
    ts: 1700000000,
    emotion_tag: '',
    reply_to: null,
    status: 'sent',
    mentions: [],
    visibility: 'private',
    ...over,
  };
}

describe('messageFromApp bubbles 分段', () => {
  it('优先使用服务端返回的非空 bubbles，不按 text 换行重拆', () => {
    const m = messageFromApp(
      makeMsg({ text: '一整段长文本\n不该被拆', bubbles: ['第一句短气泡', '第二句短气泡'] }),
    );
    expect(m.bubbles).toEqual(['第一句短气泡', '第二句短气泡']);
  });

  it('无 bubbles 字段时回退按 \\n+ 拆分 text（兼容旧服务端）', () => {
    const m = messageFromApp(makeMsg({ text: '第一句短气泡\n第二句短气泡\n\n第三句短气泡' }));
    expect(m.bubbles).toEqual(['第一句短气泡', '第二句短气泡', '第三句短气泡']);
  });

  it('bubbles 为空数组时回退按 text 换行拆分', () => {
    const m = messageFromApp(makeMsg({ text: '甲\n乙', bubbles: [] }));
    expect(m.bubbles).toEqual(['甲', '乙']);
  });

  it('bubbles 项 trim 并过滤空白串', () => {
    const m = messageFromApp(makeMsg({ text: '回退', bubbles: ['  ', ' 乙 ', ''] }));
    expect(m.bubbles).toEqual(['乙']);
  });

  it('字段缺失兼容：voice_text / mentions / 媒体字段缺省安全回落', () => {
    const m = messageFromApp(
      makeMsg({
        voice_text: undefined,
        mentions: undefined,
        media_id: undefined,
        media_mime: undefined,
        media_duration_ms: undefined,
        sticker_id: undefined,
        voice: undefined,
      }),
    );
    expect(m.voiceText).toBe('你好');
    expect(m.mentions).toEqual([]);
    expect(m.mediaId).toBeNull();
    expect(m.mediaMime).toBe('');
    expect(m.mediaDurationMs).toBe(0);
    expect(m.stickerId).toBeNull();
    expect(m.voice).toBeNull();
    expect(m.bubbles).toEqual(['你好']);
  });

  it('撤回墓碑：即使带 bubbles 也保持空分段', () => {
    const m = messageFromApp(makeMsg({ recalled_at: 1, text: '被撤', bubbles: ['被撤'] }));
    expect(m.recalledAt).toBe(1);
    expect(m.bubbles).toEqual([]);
  });

  it('text 与 bubbles 同时缺失时不崩，bubbles 为空', () => {
    const m = messageFromApp(makeMsg({ text: '', bubbles: undefined }));
    expect(m.bubbles).toEqual([]);
    expect(m.voiceText).toBe('');
  });
});

describe('群聊事件推理清洗（纵深防御）', () => {
  const boot = { characters: [{ id: 'shisi', name: '小思' }] };
  const ev = (sender_id: string, text: string): GroupEventView => ({
    id: 'e1',
    room_id: 'g1',
    ts: 1700000000,
    sender_id,
    text,
    mentions: [],
    reply_to: null,
    visibility: 'private',
    impulse: null,
    recalled_at: null,
  });

  it('角色消息剥除 <think>…</think>，只保留正文', () => {
    const m = lineFromGroupEvent(boot, ev('character:shisi', '<think>Let me reason this out</think>正文回复'));
    expect(m.bubbles).toEqual(['正文回复']);
  });

  it('纯正常中英文文本原样保留，不被清洗误伤', () => {
    const m = lineFromGroupEvent(boot, ev('character:shisi', '你好 hello 今天开心吗'));
    expect(m.bubbles).toEqual(['你好 hello 今天开心吗']);
  });

  it('系统消息仍走 humanizeSystemText，不被推理清洗改道', () => {
    const m = lineFromGroupEvent(boot, ev('system', 'shisi 被拉进同一群'));
    expect(m.bubbles[0]).not.toContain('shisi');
    expect(m.bubbles[0]).toContain('小思');
  });

  it('残留未闭合的 think 开标签及其后内容被剥离', () => {
    const m = lineFromGroupEvent(boot, ev('character:shisi', '<think>还在想 正文'));
    expect(m.bubbles).toEqual([]);
  });

  it('流式累积口径：跨片拼接后再剥标签，正常文本不误伤', () => {
    const chunks = ['<think>', 'reason hard', '</think>', '正文'];
    expect(sanitizeReasoningText(chunks.join(''))).toBe('正文');
    expect(sanitizeReasoningText('hello world')).toBe('hello world');
  });
});
