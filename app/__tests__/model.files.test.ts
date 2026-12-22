/**
 * 本轮回复附带文件 → 本地消息归一化测试（2.0.0）。
 *
 * 覆盖：buildFileChatMessage 字段口径（file 类型、空 bubbles、voiceText 带文件名、
 * key 按序号唯一、messageId 透传 / 兜底）；isTextFile 文本类识别。
 * 不触网、不依赖原生模块；文件正文拉取由 MessageBubble 实机覆盖。
 */

import type { AgentFile } from '../src/shared/contracts';
import { buildFileChatMessage, isTextFile } from '../src/features/messages/model';

function makeFile(over: Partial<AgentFile> = {}): AgentFile {
  return {
    media_id: 'm-1',
    filename: '笔记.md',
    mime: 'text/markdown',
    size: 2048,
    ...over,
  };
}

describe('buildFileChatMessage', () => {
  it('文件字段原样带入，类型为 file，bubbles 为空，voiceText 带文件名', () => {
    const msg = buildFileChatMessage('c-1', '她', makeFile(), 0, 'msg-1');
    expect(msg.messageType).toBe('file');
    expect(msg.mediaId).toBe('m-1');
    expect(msg.mediaMime).toBe('text/markdown');
    expect(msg.mediaFilename).toBe('笔记.md');
    expect(msg.bubbles).toEqual([]);
    expect(msg.voiceText).toBe('笔记.md');
    expect(msg.sender).toBe('character');
    expect(msg.status).toBe('sent');
    expect(msg.name).toBe('她');
    expect(msg.characterId).toBe('c-1');
    expect(msg.messageId).toBe('msg-1');
  });

  it('多个文件 key 按序号唯一，messageId 为 null 时兜底 agt', () => {
    const a = buildFileChatMessage('c-1', '她', makeFile({ media_id: 'a' }), 0, null);
    const b = buildFileChatMessage('c-1', '她', makeFile({ media_id: 'b' }), 1, null);
    expect(a.key).toBe('agt-f-0');
    expect(b.key).toBe('agt-f-1');
    expect(a.key).not.toBe(b.key);
    expect(a.messageId).toBeNull();
  });

  it('其余视图字段齐全（撤回 / 提及 / 媒体占位）', () => {
    const msg = buildFileChatMessage('c-1', '她', makeFile(), 2, 'msg-9');
    expect(msg.recalledAt).toBe(0);
    expect(msg.recalledBy).toBe('');
    expect(msg.mentions).toEqual([]);
    expect(msg.streaming).toBe(false);
    expect(msg.sources).toEqual([]);
    expect(msg.stickerId).toBeNull();
    expect(msg.voice).toBeNull();
    expect(msg.localUri).toBeNull();
    expect(msg.localBase64).toBeNull();
    expect(msg.clientMsgId).toBeNull();
    expect(msg.mediaDurationMs).toBe(0);
  });
});

describe('isTextFile', () => {
  it('文本 / markdown / csv / json / log / txt 识别为可预览', () => {
    expect(isTextFile('text/plain', 'a.txt')).toBe(true);
    expect(isTextFile('text/markdown', 'a.md')).toBe(true);
    expect(isTextFile('application/json', 'a.json')).toBe(true);
    expect(isTextFile('text/csv', 'a.csv')).toBe(true);
    expect(isTextFile('text/plain', 'a.log')).toBe(true);
  });

  it('二进制类型不内联预览', () => {
    expect(isTextFile('application/pdf', 'a.pdf')).toBe(false);
    expect(isTextFile('image/png', 'a.png')).toBe(false);
    expect(isTextFile('video/mp4', 'a.mp4')).toBe(false);
    expect(isTextFile('', '')).toBe(false);
  });
});
