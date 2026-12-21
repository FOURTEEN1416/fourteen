/**
 * 多模态消息模型纯函数测试（契约 08 §5 / §6）。
 *
 * 覆盖：messageFromApp 扩展字段映射、summaryOf / bodyText 语义文本、
 * 表情包本地 10 格映射完整性。不触网、不依赖原生模块。
 */

import type { AppMessage } from '../src/shared/contracts';
import {
  bodyText,
  messageFromApp,
  STICKER_ASSETS,
  stickerSource,
  summaryOf,
} from '../src/features/messages/model';

const STICKER_IDS = ['hug', 'happy', 'love', 'shy', 'angry', 'sad', 'night', 'eat', 'ok', 'cheer'];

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

describe('messageFromApp 多模态字段映射', () => {
  it('旧文本消息缺省 text，媒体字段为空 / null', () => {
    const m = messageFromApp(makeMsg());
    expect(m.messageType).toBe('text');
    expect(m.mediaId).toBeNull();
    expect(m.mediaMime).toBe('');
    expect(m.mediaDurationMs).toBe(0);
    expect(m.stickerId).toBeNull();
    expect(m.voice).toBeNull();
    expect(m.localUri).toBeNull();
    expect(m.localBase64).toBeNull();
  });

  it('历史 voice.segments 多段短语音完整透传到视图模型', () => {
    const m = messageFromApp(
      makeMsg({
        voice: {
          media_id: 'md_v',
          mime: 'audio/mp4',
          duration_ms: 1200,
          segments: [
            { index: 0, text: '第一句', media_id: 'md_v0', mime: 'audio/mp4', duration_ms: 600, audio_base64: 'AAA' },
            { index: 1, text: '第二句', media_id: 'md_v1', mime: 'audio/mp4', duration_ms: 600 },
          ],
        },
      }),
    );
    expect(m.voice?.segments?.length).toBe(2);
    expect(m.voice?.segments?.[0].audio_base64).toBe('AAA');
    expect(m.voice?.segments?.[1].media_id).toBe('md_v1');
  });

  it('映射 voice 扩展字段（media_id / mime / 时长 / 转写 / voice 对象）', () => {
    const m = messageFromApp(
      makeMsg({
        message_type: 'voice',
        media_id: 'md_voice',
        media_mime: 'audio/mpeg',
        media_duration_ms: 1800,
        sticker_id: null,
        voice_text: '今天吃了吗',
        voice: { media_id: 'md_voice', mime: 'audio/mpeg', duration_ms: 1800 },
      }),
    );
    expect(m.messageType).toBe('voice');
    expect(m.mediaId).toBe('md_voice');
    expect(m.mediaMime).toBe('audio/mpeg');
    expect(m.mediaDurationMs).toBe(1800);
    expect(m.voiceText).toBe('今天吃了吗');
    expect(m.voice?.media_id).toBe('md_voice');
    expect(m.voice?.duration_ms).toBe(1800);
  });

  it('文件消息映射 media_filename / sources，摘要带文件名', () => {
    const file = messageFromApp(
      makeMsg({
        message_type: 'file',
        media_id: 'md_file',
        media_mime: 'application/pdf',
        media_filename: '简历.pdf',
        voice_text: '简历.pdf',
        sources: [{ title: '来源 A', url: 'https://example.com/a' }],
      }),
    );
    expect(file.messageType).toBe('file');
    expect(file.mediaId).toBe('md_file');
    expect(file.mediaFilename).toBe('简历.pdf');
    expect(file.sources).toHaveLength(1);
    expect(file.sources[0].url).toBe('https://example.com/a');
    expect(summaryOf(file)).toBe('简历.pdf');
  });

  it('文件消息缺省摘要兜底 [文件] / [文件：文件名]', () => {
    const named = messageFromApp(
      makeMsg({ message_type: 'file', media_filename: '笔记.md', voice_text: '' }),
    );
    expect(summaryOf(named)).toBe('[文件：笔记.md]');
    const bare = messageFromApp(makeMsg({ message_type: 'file', text: '', voice_text: '' }));
    expect(summaryOf(bare)).toBe('[文件]');
  });

  it('映射 sticker / image / video 的 sticker_id 与类型', () => {
    const sticker = messageFromApp(
      makeMsg({
        message_type: 'sticker',
        sticker_id: 'hug',
        text: '[表情包：抱抱]',
        voice_text: '[表情包：抱抱]',
      }),
    );
    expect(sticker.messageType).toBe('sticker');
    expect(sticker.stickerId).toBe('hug');

    const image = messageFromApp(
      makeMsg({ message_type: 'image', media_id: 'md_img', media_mime: 'image/jpeg' }),
    );
    expect(image.messageType).toBe('image');
    expect(image.mediaId).toBe('md_img');

    const video = messageFromApp(
      makeMsg({
        message_type: 'video',
        media_id: 'md_vid',
        media_mime: 'video/mp4',
        media_duration_ms: 12000,
      }),
    );
    expect(video.messageType).toBe('video');
    expect(video.mediaDurationMs).toBe(12000);
  });
});

describe('summaryOf / bodyText 语义文本', () => {
  it('文本消息拼合 bubbles', () => {
    const m = messageFromApp(makeMsg({ text: '一句' }));
    expect(summaryOf(m)).toBe('一句');
    expect(bodyText(m)).toBe('一句');
  });

  it('历史文本按换行还原为多条气泡（服务端 reply_text 以换行拼接 bubbles）', () => {
    const m = messageFromApp(makeMsg({ text: '第一句短气泡\n第二句短气泡\n\n第三句短气泡' }));
    expect(m.bubbles).toEqual(['第一句短气泡', '第二句短气泡', '第三句短气泡']);
    expect(bodyText(m)).toContain('第一句短气泡');
  });

  it('媒体消息返回类型占位，优先服务端转写 / 规范文本', () => {
    const image = messageFromApp(makeMsg({ message_type: 'image', text: '', voice_text: '' }));
    expect(summaryOf(image)).toBe('[图片]');

    const voice = messageFromApp(
      makeMsg({ message_type: 'voice', text: '', voice_text: '转写内容' }),
    );
    expect(summaryOf(voice)).toBe('转写内容');

    const sticker = messageFromApp(
      makeMsg({
        message_type: 'sticker',
        sticker_id: 'love',
        text: '[表情包：比心]',
        voice_text: '[表情包：比心]',
      }),
    );
    expect(summaryOf(sticker)).toBe('[表情包：比心]');

    const video = messageFromApp(makeMsg({ message_type: 'video', text: '', voice_text: '' }));
    expect(summaryOf(video)).toBe('[视频]');
  });

  it('撤回消息返回空串', () => {
    const m = messageFromApp(makeMsg({ recalled_at: 1, text: '被撤' }));
    expect(summaryOf(m)).toBe('');
    expect(bodyText(m)).toBe('');
  });
});

describe('表情包本地映射', () => {
  it('10 个固定 id 全部有本地图资源', () => {
    expect(Object.keys(STICKER_ASSETS).sort()).toEqual([...STICKER_IDS].sort());
    for (const id of STICKER_IDS) {
      // 原生打包为 number 资源句柄；jest-expo 资产桩为 object，二者都视为已映射
      expect(stickerSource(id)).not.toBeNull();
    }
  });

  it('未知 id / null 返回 null（回落服务端 url）', () => {
    expect(stickerSource('nope')).toBeNull();
    expect(stickerSource(null)).toBeNull();
    expect(stickerSource(undefined)).toBeNull();
  });
});
