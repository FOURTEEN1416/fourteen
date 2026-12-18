/**
 * messageFromApp 多气泡分段测试（1.5.1）。
 *
 * 覆盖：服务端 bubbles 优先、旧服务端换行拆分回退、空 / 空白 bubbles 回退、
 * 字段缺失兼容、撤回墓碑 bubbles 为空。不触网、不依赖原生模块。
 */

import type { AppMessage } from '../src/shared/contracts';
import { messageFromApp } from '../src/features/messages/model';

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
