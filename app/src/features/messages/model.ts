/**
 * 消息域共享模型与纯函数（messages 内部使用）。
 *
 * 单聊 / 多人共用一套 `ChatMessage`：一条消息可带多个气泡（同一 message_id 归属），
 * 引用、撤回墓碑、状态、提及都挂在同一条上；字段口径对齐 shared/contracts.ts。
 */

import type {
  AppMessage,
  GroupEventView,
  MessageStatus,
  QuoteSnippet,
} from '../../shared/contracts';

export type SenderKind = 'user' | 'character' | 'system';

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
}

/** 生成 App 侧消息幂等键 */
export function genClientMsgId(): string {
  return `c_${Date.now().toString(36)}_${Math.random().toString(36).slice(2, 10)}`;
}

/** 是否已撤回（墓碑态） */
export function isRecalled(m: ChatMessage): boolean {
  return m.recalledAt > 0;
}

/** 消息正文（多气泡拼合）；撤回后返回空串 */
export function bodyText(m: ChatMessage): string {
  if (isRecalled(m)) return '';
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
  return {
    key: msg.message_id || msg.client_msg_id || genClientMsgId(),
    messageId: msg.message_id || null,
    clientMsgId: msg.client_msg_id,
    sender: mine ? 'user' : msg.sender.kind === 'system' ? 'system' : 'character',
    characterId: mine ? '' : msg.sender.id,
    name: msg.sender.name,
    bubbles: recalledAt > 0 ? [] : [msg.text].filter(Boolean),
    ts: msg.ts,
    status: msg.status,
    emotionTag: msg.emotion_tag,
    replyTo: msg.reply_to,
    replySnippet: msg.reply_snippet ?? null,
    recalledAt,
    recalledBy: msg.recalled_by ?? '',
    mentions: msg.mentions ?? [],
    streaming: false,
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
    bubbles: sender === 'system' ? [humanizeSystemText(boot, ev.text)] : [ev.text].filter(Boolean),
    ts: ev.ts,
    mentions: ev.mentions,
    status: 'sent',
    emotionTag: '',
    replyTo: ev.reply_to,
    replySnippet: null,
    recalledAt: ev.recalled_at ?? 0,
    recalledBy: ev.recalled_at ? (sender === 'character' ? 'character' : 'user') : '',
    streaming: false,
  };
}
