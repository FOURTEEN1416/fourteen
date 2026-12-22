/**
 * 消息域共享模型与纯函数（messages 内部使用）。
 *
 * 单聊 / 多人共用一套 `ChatMessage`：一条消息可带多个气泡（同一 message_id 归属），
 * 引用、撤回墓碑、状态、提及都挂在同一条上；字段口径对齐 shared/contracts.ts。
 */

import type {
  AgentFile,
  AppMessage,
  GroupEventView,
  MessageStatus,
  MessageType,
  QuoteSnippet,
  SourceRef,
  VoicePayload,
} from '../../shared/contracts';

export type SenderKind = 'user' | 'character' | 'system';

/** 表情包本地内置图（与 app/assets/stickers/<id>.png 一一对应；契约 08 §2） */
export const STICKER_ASSETS: Record<string, number> = {
  hug: require('../../../assets/stickers/hug.png'),
  happy: require('../../../assets/stickers/happy.png'),
  love: require('../../../assets/stickers/love.png'),
  shy: require('../../../assets/stickers/shy.png'),
  angry: require('../../../assets/stickers/angry.png'),
  sad: require('../../../assets/stickers/sad.png'),
  night: require('../../../assets/stickers/night.png'),
  eat: require('../../../assets/stickers/eat.png'),
  ok: require('../../../assets/stickers/ok.png'),
  cheer: require('../../../assets/stickers/cheer.png'),
};

/** 取本地表情包图；目录内 id 才返回 require 资源，否则 null（回落服务端 url） */
export function stickerSource(id: string | null | undefined): number | null {
  return id ? STICKER_ASSETS[id] ?? null : null;
}

/** 统一会话消息（本地视图模型）。 */
export interface ChatMessage {
  /** 本地稳定键 */
  key: string;
  /** 服务端消息 ID（ack 后回填） */
  messageId: string | null;
  /** 幂等标识（重发时复用，服务端据此去重） */
  clientMsgId: string | null;
  sender: SenderKind;
  characterId: string;
  name: string;
  /** 同一条消息下的气泡分段；历史 / 单段为 [text]，多气泡按顺序上屏 */
  bubbles: string[];
  ts: number;
  status: MessageStatus;
  emotionTag: string;
  replyTo: string | null;
  replySnippet: QuoteSnippet | null;
  /** 撤回墓碑：>0 时正文不渲染 */
  recalledAt: number;
  recalledBy: 'user' | 'character' | '';
  mentions: string[];
  /** 仍在流式排队上屏 */
  streaming: boolean;
  /** 消息类型（契约 08 §5）；缺省 text */
  messageType: MessageType;
  /** 媒体 ID，指向 /media/{id} */
  mediaId: string | null;
  mediaMime: string;
  mediaDurationMs: number;
  /** 文件名（文件消息） */
  mediaFilename: string;
  /** 回复附带的依据 / 来源（气泡下方折叠小字） */
  sources: SourceRef[];
  stickerId: string | null;
  /** 语音转写文本；文本消息等同 bubbles 拼合 */
  voiceText: string;
  /** 她的语音回复（含多段短语音 segments）；null = 本轮无语音 */
  voice: VoicePayload | null;
  /** 本地乐观预览：file:// uri（图片 / 视频 / 录音） */
  localUri: string | null;
  /** 本地乐观预览：data: base64 URI（图片） */
  localBase64: string | null;
  /** 离线队列兜底：已入队等待重发的本地态标记（仅本地，不上服务端） */
  offline?: boolean;
}

/** 生成 App 侧消息幂等键 */
export function genClientMsgId(): string {
  return `c_${Date.now().toString(36)}_${Math.random().toString(36).slice(2, 10)}`;
}

/**
 * 兜底清洗：剥除模型思考标签块（`<think>…</think>`，含跨段未闭合与残留标签）。
 *
 * 服务端 provider / 路由已为主链路清洗，这里只是 App 最后防线；
 * 只作用于思考标签，不删除角色或用户的正常英文对话。
 */
export function sanitizeReasoningText(raw: string | null | undefined): string {
  let text = raw ?? "";
  // 完整思考块（跨行匹配）
  text = text.replace(/<think\b[^>]*>[\s\S]*?<\/think\b[^>]*>/gi, "");
  // 未闭合的开标签：其后到串尾都按思考内容丢弃
  text = text.replace(/<think\b[^>]*>[\s\S]*$/i, "");
  // 游离闭合标签 / 裸标签残留
  text = text.replace(/<\/?think\b[^>]*>/gi, "");
  return text.trim();
}

/** 是否已撤回（墓碑态） */
export function isRecalled(m: ChatMessage): boolean {
  return m.recalledAt > 0;
}

/** 媒体消息的语义占位（契约 08 §1）；优先服务端转写 / 规范文本 */
function mediaSummary(m: ChatMessage): string {
  switch (m.messageType) {
    case 'sticker':
      return m.voiceText || (m.stickerId ? `[表情包：${m.stickerId}]` : '[表情包]');
    case 'image':
      return m.voiceText || '[图片]';
    case 'voice':
      return m.voiceText || '[语音]';
    case 'video':
      return m.voiceText || '[视频]';
    case 'file':
      return m.voiceText || (m.mediaFilename ? `[文件：${m.mediaFilename}]` : '[文件]');
    default:
      return '';
  }
}

/** 消息正文（多气泡拼合）；媒体消息返回语义文本；撤回后返回空串 */
export function bodyText(m: ChatMessage): string {
  if (isRecalled(m)) return '';
  if (m.messageType !== 'text') return mediaSummary(m);
  return m.bubbles.filter(Boolean).join('\n');
}

/** 会话列表 / 引用 / 复制用的摘要（与 bodyText 口径一致，媒体带类型前缀） */
export function summaryOf(m: ChatMessage): string {
  if (isRecalled(m)) return '';
  if (m.messageType !== 'text') return mediaSummary(m);
  return m.bubbles.filter(Boolean).join('\n');
}

/** 相邻两条消息间隔超过该阈值（秒），插入居中时间分隔 */
export const TIME_BREAK_SEC = 5 * 60;

/** 分组判定：同一发送者且同一角色，才并入同一条气泡组 */
export function sameSender(
  a: { sender: SenderKind; characterId: string },
  b: { sender: SenderKind; characterId: string },
): boolean {
  return a.sender === b.sender && a.characterId === b.characterId;
}

/** 是否需要在两条消息之间插时间分隔 */
export function timeBreak(prevTs: number, curTs: number): boolean {
  if (!prevTs || !curTs) return true;
  return curTs - prevTs > TIME_BREAK_SEC;
}

/** HH:mm */
export function formatClock(ts: number): string {
  if (!ts) return '';
  const d = new Date(ts * 1000);
  return d.toLocaleTimeString('zh-CN', { hour: '2-digit', minute: '2-digit', hour12: false });
}

/** 会话列表时间：今天 HH:mm，昨天「昨天」，更早 MM-DD */
export function formatListTime(ts: number): string {
  if (!ts) return '';
  const d = new Date(ts * 1000);
  const now = new Date();
  if (d.toDateString() === now.toDateString()) return formatClock(ts);
  const yesterday = new Date(now);
  yesterday.setDate(now.getDate() - 1);
  if (d.toDateString() === yesterday.toDateString()) return '昨天';
  return d.toLocaleDateString('zh-CN', { month: '2-digit', day: '2-digit' });
}

/** 解析事件 / 消息的发送方前缀：user:1 / character:shisi / system */
function splitSender(raw: string): { sender: SenderKind; id: string } {
  if (raw.startsWith('user:')) return { sender: 'user', id: raw.slice(5) };
  if (raw.startsWith('character:')) return { sender: 'character', id: raw.slice(10) };
  return { sender: 'system', id: raw || 'system' };
}

/** 单聊历史 DTO → 统一消息 */
export function messageFromApp(msg: AppMessage): ChatMessage {
  const mine = msg.sender.kind === 'user';
  const recalledAt = msg.recalled_at ?? 0;
  const messageType = msg.message_type ?? 'text';
  const voiceText = sanitizeReasoningText(msg.voice_text ?? msg.text ?? '');
  // 优先服务端分好的 bubbles；缺省 / 全空时按 text 换行拆分（兼容旧服务端）
  const fromBubbles = Array.isArray(msg.bubbles)
    ? msg.bubbles.map((s) => sanitizeReasoningText(s)).filter(Boolean)
    : [];
  const fromText = (sanitizeReasoningText(msg.text) || '')
    .split(/\n+/)
    .map((s) => s.trim())
    .filter(Boolean);
  const bubbles = recalledAt > 0 ? [] : fromBubbles.length > 0 ? fromBubbles : fromText;
  return {
    key: msg.message_id || msg.client_msg_id || genClientMsgId(),
    messageId: msg.message_id || null,
    clientMsgId: msg.client_msg_id,
    sender: mine ? 'user' : msg.sender.kind === 'system' ? 'system' : 'character',
    characterId: mine ? '' : msg.sender.id,
    name: msg.sender.name,
    bubbles,
    ts: msg.ts,
    status: msg.status,
    emotionTag: msg.emotion_tag,
    replyTo: msg.reply_to,
    replySnippet: msg.reply_snippet ?? null,
    recalledAt,
    recalledBy: msg.recalled_by ?? '',
    mentions: msg.mentions ?? [],
    streaming: false,
    messageType,
    mediaId: msg.media_id ?? null,
    mediaMime: msg.media_mime ?? '',
    mediaDurationMs: msg.media_duration_ms ?? 0,
    mediaFilename: msg.media_filename ?? '',
    sources: msg.sources ?? [],
    stickerId: msg.sticker_id ?? null,
    voiceText,
    voice: msg.voice ?? null,
    localUri: null,
    localBase64: null,
  };
}

/** 把多人系统消息里的角色 id 换成人名，避免把 default / xiaoman 这种内部字段露给用户 */
export function humanizeSystemText(boot: { characters: { id: string; name: string }[] } | null, text: string): string {
  const raw = text || '';
  const chars = boot?.characters ?? [];
  const names = chars
    .filter((c) => new RegExp(`(^|[^a-zA-Z0-9_])${c.id}([^a-zA-Z0-9_]|$)`).test(raw))
    .map((c) => c.name);
  if (/被拉进同一/.test(raw)) {
    const list = names.length > 0 ? names.join('、') : raw.replace(/^.*成员[：:]\s*/, '');
    // 这是聊天，不是什么关系设定；只说「谁也在这儿」。
    return list ? `你、${list}，都在这里了` : '人齐了，都在这里了';
  }
  let out = raw;
  for (const c of chars) {
    out = out.replace(new RegExp(`(^|[^a-zA-Z0-9_])${c.id}(?=[^a-zA-Z0-9_]|$)`, 'g'), `$1${c.name}`);
  }
  return out;
}

/** 多人历史事件 DTO → 统一消息 */
export function lineFromGroupEvent(
  boot: { characters: { id: string; name: string }[] } | null,
  ev: GroupEventView,
): ChatMessage {
  const { sender, id } = splitSender(ev.sender_id);
  return {
    key: ev.id || genClientMsgId(),
    messageId: ev.id || null,
    clientMsgId: null,
    sender,
    characterId: sender === 'character' ? id : '',
    name: sender === 'character' ? boot?.characters.find((c) => c.id === id)?.name || id : '',
    bubbles:
      sender === 'system'
        ? [humanizeSystemText(boot, ev.text)]
        : [sanitizeReasoningText(ev.text)].filter(Boolean),
    ts: ev.ts,
    mentions: ev.mentions,
    status: 'sent',
    emotionTag: '',
    replyTo: ev.reply_to,
    replySnippet: null,
    recalledAt: ev.recalled_at ?? 0,
    recalledBy: ev.recalled_at ? (sender === 'character' ? 'character' : 'user') : '',
    streaming: false,
    messageType: 'text',
    mediaId: null,
    mediaMime: '',
    mediaDurationMs: 0,
    mediaFilename: '',
    sources: [],
    stickerId: null,
    voiceText: '',
    voice: null,
    localUri: null,
    localBase64: null,
  };
}

/** 可在内联预览的文本类文件（txt/md/csv/json/log/markdown）；其余二进制文件不在此弹正文。 */
export function isTextFile(mime: string, filename: string): boolean {
  const lower = `${mime} ${filename}`.toLowerCase();
  return (
    lower.includes('text') ||
    lower.includes('markdown') ||
    lower.endsWith('.md') ||
    lower.endsWith('.txt') ||
    lower.endsWith('.csv') ||
    lower.endsWith('.json') ||
    lower.endsWith('.log')
  );
}

/**
 * 由本轮回复附带文件构造本地文件消息（字段口径与上传文件消息一致）。
 * bubbles 为空、voiceText 带文件名；key 以 message_id 加文件序号保证唯一。
 */
export function buildFileChatMessage(
  characterId: string,
  name: string,
  f: AgentFile,
  index: number,
  messageId: string | null,
): ChatMessage {
  return {
    key: `${messageId || 'agt'}-f-${index}`,
    messageId: messageId ?? null,
    clientMsgId: null,
    sender: 'character',
    characterId,
    name,
    bubbles: [],
    ts: Math.floor(Date.now() / 1000),
    status: 'sent',
    emotionTag: '',
    replyTo: null,
    replySnippet: null,
    recalledAt: 0,
    recalledBy: '',
    mentions: [],
    streaming: false,
    messageType: 'file',
    mediaId: f.media_id,
    mediaMime: f.mime,
    mediaDurationMs: 0,
    mediaFilename: f.filename,
    sources: [],
    stickerId: null,
    voiceText: f.filename,
    voice: null,
    localUri: null,
    localBase64: null,
  };
}
