/**
 * 离线发送队列 ↔ 本地会话消息的状态映射纯逻辑（可单测，不触网、不依赖原生模块）。
 *
 * 覆盖三件事：
 * 1) 发送错误是否应入队（网络 / 超时 / 5xx / 429 / 断网入队；业务 4xx 校验失败不入队）；
 * 2) 队列条目状态 → 气泡下小字文案与是否可手动重试；
 * 3) 本地临时消息与队列条目的 id 映射（队列 id 直接复用 client_msg_id，避免与服务端 message_id 冲突）。
 */

import type { QueueStatus, QueuedMessage } from '../../lib/offlineQueue';
import type { MessageType } from '../../shared/contracts';
import type { ChatMessage } from './model';

/**
 * 判定一次发送错误是否值得入队等待重发。
 *
 * 规则（与后端信封错误结构对齐）：
 * - 非 Error 对象 / 超时 / TypeError 等无法细分的网络异常 → 入队；
 * - 结构上带 `status`：0（断网 / 连不上）、≥500（服务端故障）、`retryable === true`（429 等）→ 入队；
 * - 其余 4xx（401 / 422 等业务校验失败，retryable 为 false）→ 不入队。
 */
export function isQueueableError(err: unknown): boolean {
  if (!(err instanceof Error)) return true;
  const maybe = err as Error & { status?: number; retryable?: boolean };
  const status = maybe.status;
  if (typeof status !== 'number') return true;
  if (status === 0) return true;
  if (status >= 500) return true;
  return maybe.retryable === true;
}

/** 队列状态 → 气泡下小字文案；sent 不展示。 */
export function queueStatusLabel(status: QueueStatus): string {
  switch (status) {
    case 'pending':
      return '待发送';
    case 'failed':
      return '发送失败，点此重试';
    case 'sent':
      return '';
  }
}

/** 该队列条目是否允许手动点按重试（sent 已成功移出，不可重试）。 */
export function isQueueItemRetryable(status: QueueStatus): boolean {
  return status === 'pending' || status === 'failed';
}

/**
 * 队列 id 映射：直接复用本地临时消息的 client_msg_id。
 * （临时 id 自带 `c_` 前缀，与服务端 message_id 命名空间不冲突；重试时服务端据此幂等去重。）
 */
export function queueIdForClient(clientMsgId: string): string {
  return clientMsgId;
}

/** 本地消息键 / 临时 id 是否对应某队列条目。 */
export function matchesQueueId(messageKey: string, queueId: string): boolean {
  return Boolean(messageKey) && messageKey === queueId;
}

/** 队列状态 → 本地气泡状态（离线队列条目一律带 offline 标记，由气泡渲染「待发送 / 发送失败，点此重试」）。 */
export function messageStatusForQueue(status: QueueStatus): {
  status: 'pending' | 'failed';
  offline: true;
} {
  return { status: status === 'failed' ? 'failed' : 'pending', offline: true };
}

/** 从队列条目还原一条本地会话消息（重进会话 / 恢复离线待发时使用）。 */
export function queuedToChatMessage(msg: QueuedMessage, name: string): ChatMessage {
  const mentions = Array.isArray(msg.payload?.mentions) ? msg.payload.mentions : [];
  const queueState = messageStatusForQueue(msg.status);
  return {
    key: msg.id,
    messageId: null,
    clientMsgId: msg.id,
    sender: 'user',
    characterId: '',
    name,
    bubbles: [msg.text],
    ts: Math.floor(msg.createdAt / 1000),
    status: queueState.status,
    offline: queueState.offline,
    emotionTag: '',
    replyTo: msg.replyTo || null,
    replySnippet: null,
    recalledAt: 0,
    recalledBy: '',
    mentions,
    streaming: false,
    messageType: (msg.messageType || 'text') as MessageType,
    mediaId: msg.mediaId || null,
    mediaMime: '',
    mediaDurationMs: 0,
    mediaFilename: typeof msg.payload?.mediaFilename === 'string' ? msg.payload.mediaFilename : '',
    sources: [],
    stickerId: null,
    voiceText: msg.text,
    voice: null,
    localUri: null,
    localBase64: null,
  };
}

/** 筛出归属指定线程的队列条目。 */
export function queueItemsForThread(queued: QueuedMessage[], threadId: string): QueuedMessage[] {
  return queued.filter((m) => m.threadId === threadId);
}
