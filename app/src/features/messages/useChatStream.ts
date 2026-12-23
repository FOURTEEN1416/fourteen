/**
 * 单聊 SSE 流（hook 层）。
 *
 * 事件序列（契约 §4）：ack(含 session_id) → typing{state:true} → emotion? →
 * typing{state:false} → bubble×N（带 delay_ms）→ done{bubbles, session_id} → [DONE]。
 *
 * - ack：把服务端用户消息 ID 绑回本地；回传的 session_id 由调用方落本地记忆；
 * - typing：驱动「她正在输入」；
 * - bubble：按 index 排队上屏（节奏 delay_ms 由壳层定时器执行）；
 * - done：权威 bubbles 校准全文并收起 typing；
 * - error：对应本地气泡置 failed；[DONE] 后连接自然关闭；abort() 主动断开。
 *
 * 幂等：打开流时带上 client_msg_id；重试复用同一键，服务端据此去重，不重复生成回复。
 * 发送体必带 session_id 与 reply_to，会话连续性由壳层从 threadSessions 取。
 */

import { useCallback, useEffect, useRef } from 'react';

import { streamPath } from '../../api/appApi';
import { ApiError } from '../../api/client';
import { streamRequest, type StreamHandle } from '../../api/sse';
import type {
  AgentConfirmInfo,
  AgentFile,
  ChatStreamEvent,
  SourceRef,
  VoicePayload,
} from '../../shared/contracts';
import { sanitizeReasoningText } from './model';

export interface StreamCallbacks {
  /** ack：本地待发送消息 ↔ 服务端消息 ID 绑定；session_id 用于纠正本地记忆 */
  onAck: (localId: string, messageId: string, ts: number, sessionId: string) => void;
  /** typing：对方输入态开关 */
  onTyping: (typing: boolean) => void;
  /** bubble：逐条上屏的分段（delay_ms 由壳层排队） */
  onBubble: (messageId: string, index: number, text: string, delayMs: number) => void;
  /** emotion：回复气泡情绪标签 */
  onEmotion: (messageId: string, label: string) => void;
  /** done：权威 bubbles 校准，ts 用服务端时间；sticker/voice 为本轮回复附带媒体；sources 为依据 / 来源 */
  onDone: (
    messageId: string,
    bubbles: string[],
    text: string,
    ts: number,
    sessionId: string,
    stickerId?: string | null,
    voice?: VoicePayload | null,
    sources?: SourceRef[],
    files?: AgentFile[],
    pendingConfirm?: AgentConfirmInfo,
  ) => void;
  /** 表情包回复事件（契约 08 §4） */
  onSticker: (messageId: string, stickerId: string, label: string) => void;
  /** 语音回复事件；audioBase64 存在时可直放，否则按 media_id 走 /media/{id}；segments 为多段短语音 */
  onVoice: (messageId: string, voice: VoicePayload, audioBase64?: string) => void;
  /** 工具执行状态：极轻状态文案；phase=done 时文案消失 */
  onToolStatus: (messageId: string | undefined, phase: 'start' | 'done', label: string) => void;
  /** 敏感操作待确认：弹浅色轻量确认框，回传 confirm_id 与选择 */
  onToolConfirm: (
    id: string,
    label: string,
    detail: string,
    extra?: { tool?: string | null; expires_in?: number },
  ) => void;
  /** 客户端工具调用：App 本地执行后把结果回传后端续轮 */
  onClientToolCall: (id: string, name: string, args: Record<string, unknown>, label: string) => void;
  /** error：本地气泡置 failed，携带是否可重试 */
  onError: (localId: string, detail: string, retryable: boolean) => void;
}

export interface StreamOpenOptions {
  sessionId?: string;
  replyTo?: string | null;
  messageType?: string;
  mediaId?: string;
  mediaFilename?: string;
  stickerId?: string;
  durationMs?: number;
}

export interface ChatStreamHandle {
  open: (localId: string, text: string, opts?: StreamOpenOptions) => void;
  abort: () => void;
}

/** 生成消息幂等键：c_<时间戳>_<随机串> */
export function genClientMsgId(): string {
  return `c_${Date.now().toString(36)}_${Math.random().toString(36).slice(2, 10)}`;
}

export function useChatStream(cid: string, callbacks: StreamCallbacks): ChatStreamHandle {
  const handleRef = useRef<StreamHandle | null>(null);
  const callbacksRef = useRef(callbacks);
  callbacksRef.current = callbacks;
  const localIdRef = useRef<string>('');

  const abort = useCallback(() => {
    handleRef.current?.abort();
    handleRef.current = null;
  }, []);

  const open = useCallback(
    (localId: string, text: string, opts: StreamOpenOptions = {}) => {
      abort();
      localIdRef.current = localId;
      const cb = callbacksRef.current;
      handleRef.current = streamRequest({
        path: streamPath(cid),
        body: {
          client_msg_id: localId,
          text,
          message_type: opts.messageType ?? 'text',
          session_id: opts.sessionId ?? '',
          reply_to: opts.replyTo ?? '',
          media_id: opts.mediaId ?? '',
          media_filename: opts.mediaFilename ?? '',
          sticker_id: opts.stickerId ?? '',
          duration_ms: opts.durationMs ?? 0,
        },
        onEvent: (event) => {
          const ev = event as ChatStreamEvent | null;
          if (!ev) return;
          switch (ev.type) {
            case 'ack':
              cb.onAck(localId, ev.message_id, ev.ts, ev.session_id);
              break;
            case 'typing':
              cb.onTyping(ev.state);
              break;
            case 'bubble':
              cb.onBubble(
                ev.message_id,
                ev.index,
                sanitizeReasoningText(ev.text),
                ev.delay_ms,
              );
              break;
            case 'emotion':
              cb.onEmotion(ev.message_id, ev.emotion.label);
              break;
            case 'sticker':
              cb.onSticker(ev.message_id, ev.sticker_id, ev.label);
              break;
            case 'voice':
              cb.onVoice(
                ev.message_id,
                {
                  media_id: ev.media_id,
                  mime: ev.mime,
                  duration_ms: ev.duration_ms,
                  segments: ev.segments,
                },
                ev.audio_base64,
              );
              break;
            case 'tool_status':
              cb.onToolStatus(ev.message_id, ev.phase, ev.label);
              break;
            case 'tool_confirm':
              cb.onToolConfirm(ev.id, ev.label, ev.detail, {
                tool: ev.tool ?? null,
                expires_in: ev.expires_in,
              });
              break;
            case 'client_tool_call':
              cb.onClientToolCall(ev.id, ev.name, ev.args ?? {}, ev.label);
              break;
            case 'done':
              cb.onDone(
                ev.message_id,
                (ev.bubbles ?? []).map((b) => sanitizeReasoningText(b)),
                sanitizeReasoningText(ev.text),
                ev.ts,
                ev.session_id,
                ev.sticker_id ?? null,
                ev.voice ?? null,
                ev.sources ?? [],
                ev.files ?? [],
                ev.pending_confirm,
              );
              break;
            case 'error':
              cb.onError(localIdRef.current, ev.detail, ev.retryable);
              break;
            case 'token':
              // 单聊服务端攒批为 bubble，本 hook 不逐字渲染正文；
              // 群聊走独立 runtime 仍逐 delta 发 token，由群链路分支处理。
              break;
            case 'mirror':
              // 同一消息在别处已生成，本端不重复造气泡
              break;
          }
        },
        onError: (err) =>
          cb.onError(localIdRef.current, err.message, err instanceof ApiError ? err.retryable : true),
      });
    },
    [abort, cid],
  );

  useEffect(() => abort, [abort]);

  return { open, abort };
}
