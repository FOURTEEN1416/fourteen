/**
 * 统一聊天壳：单聊 / 多人共用一套列表、气泡、输入区与顶栏。
 *
 * 组合关系：
 * - ChatHeader   顶栏（返回 / 标题 / 副标题 / 唯一「⋯」→ 聊天信息页）
 * - MessageList  FlatList 虚拟化列表（含时间分隔、贴底跟随、上拉补历史、回到底部浮标）
 * - MessageBubble 统一气泡（引用块 / 墓碑 / 状态 / 多气泡归属同一条消息）
 * - Composer     输入栏（引用条 + 加号面板 + 发送 / 录音条）
 * - EmptyState   轻空态 + 可直接发送的 chip
 * - MessageActions 长按菜单（复制 / 引用 / 朗读 / 撤回 / 删除本地）
 *
 * 会话连续性：打开先 loadSessions() → getThread()，回包 session_id 落 rememberSession；
 * ack / done 回传的 session_id 再纠正一次；发送体带 session_id 与 reply_to；
 * 断线重试复用同一 client_msg_id（幂等）。
 */

import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Ionicons } from '@expo/vector-icons';
import { useFocusEffect } from '@react-navigation/native';
import { File, Paths } from 'expo-file-system';
import {
  Alert,
  AppState,
  KeyboardAvoidingView,
  Modal,
  Platform,
  Pressable,
  Share,
  StyleSheet,
  Text,
  View,
} from 'react-native';

import {
  getThread,
  getTranscript,
  recallMessage,
  recallGroupMessage,
  groupStreamPath,
  groupSimulatePath,
  tts,
  uploadMedia,
  type ModuleRunResult,
} from '../../api/appApi';
import {
  cancelToolConfirm,
  resolveToolConfirm as resolveConfirmApi,
  submitClientToolResult,
} from '../../api/toolConfirmApi';
import { ApiError } from '../../api/client';
import {
  aggregateBatch,
  batchMessages,
  clearThreadMessages,
  deleteMessage,
  exportThread,
  favoriteMessage,
  forwardMessage,
  shouldClearMessages,
  type TargetKind,
  type ThreadSearchHit,
} from '../../api/chatManageApi';
import { playBase64, playSegmentQueue, stopIfPlaying } from '../../api/audio';
import { streamRequest, type StreamHandle } from '../../api/sse';
import { ErrorState, Screen, Skeleton } from '../../components/ui';
import { chatBackgroundWash } from '../../lib/chatBackground';
import { loadPrefs } from '../../lib/threadPrefs';
import { useOfflineQueue } from '../../lib/offlineQueue';
import {
  directThreadId,
  groupThreadId,
  loadSessions,
  rememberSession,
  sessionOf,
} from '../../lib/threadSessions';
import { useApp } from '../../store/appStore';
import type {
  AgentContinuationResponse,
  AgentFile,
  GroupStreamEvent,
  SourceRef,
} from '../../shared/contracts';
import { useTheme } from '../../theme/ThemeProvider';
import { radius, space } from '../../theme/tokens';

import { ChatHeader } from './ChatHeader';
import { Composer, type ReplyDraft } from './Composer';
import { EmptyState } from './EmptyState';
import { EmojiPanel } from './EmojiPanel';
import { MessageActions, copyText } from './MessageActions';
import { ActionSheet } from './ActionSheet';
import { consumeThreadIntents } from './chatInfoBus';
import { MessageList, type ListRow, type MessageListHandle } from './MessageList';
import { PlusPanel } from './PlusPanel';
import { CapabilitySheet } from './CapabilitySheet';
import { ForwardSheet, type ForwardTarget } from './ForwardSheet';
import { type AtMember } from './AtPicker';
import { SelectionBar } from './SelectionBar';
import { ThreadSearchBar } from './ThreadSearchBar';
import {
  bodyText,
  genClientMsgId,
  lineFromGroupEvent,
  messageFromApp,
  sameSender,
  sanitizeReasoningText,
  summaryOf,
  timeBreak,
  buildFileChatMessage,
  type ChatMessage,
} from './model';
import { useChatStream, type ChatStreamHandle } from './useChatStream';
import { executeClientTool } from '../chat/agentClientTools';
import {
  isQueueableError,
  messageStatusForQueue,
  queueItemsForThread,
  queuedToChatMessage,
} from './offlineSendState';

const PAGE_SIZE = 30;

interface ChatShellProps {
  kind: 'direct' | 'multi';
  /** 单聊为角色 id，多人为房间 id */
  targetId: string;
  title: string;
  onBack: () => void;
  /** 右上角「⋯」→ 该会话的聊天信息页（单聊必传；群聊沿用自身覆盖层入口） */
  onOpenInfo?: () => void;
  /** 群信息入口（群聊顶栏右侧横排） */
  onGroupInfo?: () => void;
  onOpenCall?: () => void;
  onOpenVideoCall?: () => void;
}

interface Toast {
  id: number;
  text: string;
  retryable: boolean;
}

/** 会话内时间分隔文案：今天 HH:mm / 昨天 HH:mm / 日期 HH:mm */
function formatTimeLabel(ts: number): string {
  if (!ts) return '';
  const d = new Date(ts * 1000);
  const clock = d.toLocaleTimeString('zh-CN', { hour: '2-digit', minute: '2-digit', hour12: false });
  const now = new Date();
  if (d.toDateString() === now.toDateString()) return clock;
  const yesterday = new Date(now);
  yesterday.setDate(now.getDate() - 1);
  if (d.toDateString() === yesterday.toDateString()) return `昨天 ${clock}`;
  const date = d.toLocaleDateString('zh-CN', { month: '2-digit', day: '2-digit' });
  return `${date} ${clock}`;
}

export default function ChatShell({
  kind,
  targetId,
  title,
  onBack,
  onOpenInfo,
  onGroupInfo,
  onOpenCall,
  onOpenVideoCall,
}: ChatShellProps) {
  const { theme, type } = useTheme();
  const boot = useApp((s) => s.boot);
  const me = boot?.user;

  const threadId = kind === 'direct' ? directThreadId(targetId) : groupThreadId(targetId);

  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [hasMore, setHasMore] = useState(false);
  const [prepending, setPrepending] = useState(false);
  const [typing, setTyping] = useState(false);
  const [input, setInput] = useState('');
  const [reply, setReply] = useState<(ReplyDraft & { messageId: string }) | null>(null);
  const [actionMsg, setActionMsg] = useState<ChatMessage | null>(null);
  const [plusOpen, setPlusOpen] = useState(false);
  const [emojiOpen, setEmojiOpen] = useState(false);
  const [capOpen, setCapOpen] = useState(false);
  const [toast, setToast] = useState<Toast | null>(null);
  const [silenceNotice, setSilenceNotice] = useState(false);
  const [streamError, setStreamError] = useState<string | null>(null);
  const [sending, setSending] = useState(false);
  /** 工具执行极轻状态文案（如「正在查天气…」）；无工具状态时为 null */
  const [toolLabel, setToolLabel] = useState<string | null>(null);
  /** 待确认的敏感操作；回传 confirm_id 与选择，续轮可能再弹确认框 */
  const [confirmReq, setConfirmReq] = useState<{
    id: string;
    label: string;
    detail: string;
    tool?: string | null;
    expires_in?: number;
  } | null>(null);
  /** 确认请求进行中：防重复点击 / 并发回传 */
  const confirmBusyRef = useRef(false);

  // 1.8.0：线程内搜索 / 多选 / 转发 / 收藏（导出与清空在聊天信息页）
  const [searchOpen, setSearchOpen] = useState(false);
  const [selectMode, setSelectMode] = useState(false);
  const [selectedIds, setSelectedIds] = useState<string[]>([]);
  const [highlightId, setHighlightId] = useState<string | null>(null);
  const [forwardOpen, setForwardOpen] = useState(false);
  const [forwardSingleId, setForwardSingleId] = useState<string | null>(null);
  /** 群聊保留原有的「更多」菜单（导出 / 清空）；单聊这两项在聊天信息页 */
  const [moreOpen, setMoreOpen] = useState(false);
  /** 该会话的纸感背景膜（聊天信息页所选，跨端同步） */
  const [bgWash, setBgWash] = useState('transparent');

  const listRef = useRef<MessageListHandle>(null);
  const highlightTimer = useRef<ReturnType<typeof setTimeout> | null>(null);

  const nextBeforeRef = useRef<number | string | null>(null);
  const timersRef = useRef<ReturnType<typeof setTimeout>[]>([]);
  const multiStreamRef = useRef<StreamHandle | null>(null);
  const busyRef = useRef(false);
  const spokeRef = useRef(false);
  const bootRef = useRef(boot);
  bootRef.current = boot;

  // 离线队列接线：刚发出、尚未落状态的本地消息（连接被秒拒时 onError 早于 React 提交）；
  // flushingRef 标记正在由队列重发的条目（错误交给 flush 计数，不重复入队）；
  // flushWaitersRef 把每次重发挂成「ack 才 resolve / error 才 reject」的 Promise，串行 FIFO。
  const outgoingRef = useRef<Map<string, ChatMessage>>(new Map());
  const flushingRef = useRef<Set<string>>(new Set());
  const offlineFlushRunningRef = useRef(false);
  const flushWaitersRef = useRef<Map<string, { resolve: () => void; reject: (err: Error) => void }>>(
    new Map(),
  );
  const resolveFlushWaiter = useCallback((localId: string) => {
    const waiter = flushWaitersRef.current.get(localId);
    if (!waiter) return;
    flushWaitersRef.current.delete(localId);
    waiter.resolve();
  }, []);
  const rejectFlushWaiter = useCallback((localId: string, detail: string) => {
    const waiter = flushWaitersRef.current.get(localId);
    if (!waiter) return;
    flushWaitersRef.current.delete(localId);
    waiter.reject(new Error(detail || '发送失败'));
  }, []);

  // ── 离线发送队列：发送异常入队，回前台 / 定时按 FIFO 重发 ──
  const { queued, enqueueSend, flush, retryFailed: retryQueueFailed, reload: reloadQueue } =
    useOfflineQueue();
  const queueById = useMemo(
    () => new Map(queued.map((q) => [q.id, q] as const)),
    [queued],
  );

  /** 发送异常入队：复用本地临时消息 id，同一条不重复入队 */
  const enqueueOfflineFromMessage = useCallback(
    async (m: ChatMessage) => {
      const localId = m.clientMsgId ?? m.key;
      if (!localId || queueById.has(localId)) return;
      await enqueueSend({
        id: localId,
        threadId,
        cid: targetId,
        text: bodyText(m),
        messageType: m.messageType,
        sessionId: sessionOf(threadId),
        replyTo: m.replyTo ?? '',
        mediaId: m.mediaId ?? '',
        payload: {
          text: bodyText(m),
          mentions: m.mentions,
          stickerId: m.stickerId,
          mediaId: m.mediaId,
          mediaFilename: m.mediaFilename,
        },
      });
    },
    [enqueueSend, queueById, threadId, targetId],
  );

  const character = boot?.characters.find((c) => c.id === targetId);
  const worldNow = boot?.world?.characters?.find((c) => c.character_id === targetId);
  const directPresence = worldNow?.action ? `这会儿${worldNow.action}` : character?.tagline || '她刚好也在想你';

  const memberIds = boot?.groups.find((g) => g.room_id === targetId)?.member_ids ?? [];
  const memberNames = memberIds
    .map((id) => boot?.characters.find((c) => c.id === id)?.name)
    .filter((n): n is string => Boolean(n));
  const multiSubtitle = memberNames.length > 0 ? memberNames.join('、') : `${memberIds.length} 人`;

  // 1.8.0：@ 成员（多人会话可提到房间里的角色；单聊不显示入口）
  const atMembers: AtMember[] = memberIds
    .map((id) => boot?.characters.find((c) => c.id === id))
    .filter((c): c is NonNullable<typeof c> => Boolean(c))
    .map((c) => ({ character_id: c.id, name: c.name }));
  const [mentions, setMentions] = useState<AtMember[]>([]);

  const prompts =
    kind === 'direct'
      ? ['在干嘛', '今天过得怎么样', '我想你了']
      : ['在吗？', '今天怎么样？', '晚上有空吗？'];

  const clearTimers = useCallback(() => {
    timersRef.current.forEach((t) => clearTimeout(t));
    timersRef.current = [];
  }, []);

  // ── 历史 ──────────────────────────────────────────────
  const reloadRef = useRef<() => void>(() => {});

  const loadHistory = useCallback(
    async (prepend: boolean) => {
      if (prepend && prepending) return;
      if (prepend) setPrepending(true);
      setLoadError(null);
      try {
        if (kind === 'direct') {
          const before = prepend ? (nextBeforeRef.current as number | null) ?? 0 : 0;
          const res = await getThread(targetId, before, PAGE_SIZE);
          const mapped = res.messages.map(messageFromApp);
          setMessages((prev) => (prepend ? [...mapped, ...prev] : mapped));
          nextBeforeRef.current = res.next_before_id;
          setHasMore(res.next_before_id != null);
          // 打开会话：用返回的 session_id 校准本地记忆
          if (res.session_id) void rememberSession(threadId, res.session_id);
        } else {
          const before = prepend ? (nextBeforeRef.current as string | null) ?? '' : '';
          const res = await getTranscript(targetId, before, PAGE_SIZE);
          const boot = bootRef.current;
          // 历史里带 reply_to 的，尽量把被引那句还原成气泡内的引用块；
          // 被引的若在更早一页，就不硬造，只留 replyTo 让后端 prompt 仍能接上。
          const byId = new Map(res.events.map((ev) => [ev.id, ev]));
          const nameOf = (senderId: string) => {
            if (senderId.startsWith('character:')) {
              const cid = senderId.slice('character:'.length);
              return boot?.characters.find((c) => c.id === cid)?.name || '她';
            }
            if (senderId.startsWith('user:')) return '我';
            return '系统';
          };
          const mapped = res.events.map((ev) => {
            const line = lineFromGroupEvent(boot, ev);
            if (line.replyTo) {
              const q = byId.get(line.replyTo);
              if (q && !q.recalled_at) {
                line.replySnippet = {
                  message_id: q.id,
                  sender: nameOf(q.sender_id),
                  text: q.text,
                };
              }
            }
            return line;
          });
          setMessages((prev) => (prepend ? [...mapped, ...prev] : mapped));
          nextBeforeRef.current = res.next_before_id;
          setHasMore(res.next_before_id != null);
        }
      } catch (err) {
        if (!prepend) setLoadError(err instanceof Error ? err.message : '她还没连上');
      } finally {
        if (prepend) setPrepending(false);
        else setLoading(false);
      }
    },
    [kind, prepending, targetId, threadId],
  );

  reloadRef.current = () => {
    void loadHistory(false);
  };

  /**
   * 从「聊天信息」页回到聊天页时的两件事：
   * 1) 重读该会话的背景偏好（信息页可能刚改过；跨端同步也可能刚合并下来）；
   * 2) 消费一次性意图：「查找聊天记录」→ 打开线程内搜索；「清空记录」→ 重新拉历史。
   */
  useFocusEffect(
    useCallback(() => {
      let alive = true;
      void loadPrefs().then((map) => {
        if (alive) setBgWash(chatBackgroundWash(map[threadId]?.background));
      });
      const intents = consumeThreadIntents(threadId);
      if (intents.includes('reload')) reloadRef.current();
      if (intents.includes('search')) setSearchOpen(true);
      void reloadQueue();
      return () => {
        alive = false;
      };
    }, [threadId, reloadQueue]),
  );

  useEffect(() => {
    let alive = true;
    void (async () => {
      await loadSessions();
      if (alive) await loadHistory(false);
    })();
    return () => {
      alive = false;
      clearTimers();
      multiStreamRef.current?.abort();
      stopIfPlaying();
    };
  }, [loadHistory, clearTimers]);

  // Toast 自动收起
  useEffect(() => {
    if (!toast) return;
    const t = setTimeout(() => setToast(null), 3500);
    return () => clearTimeout(t);
  }, [toast]);

  /** 追加一条她的消息（确认 / 客户端工具续写回复共用）；字段口径对齐 handleCapabilityResult。 */
  const appendCharacterMessage = useCallback(
    (messageId: string | null, bubbles: string[], sources: SourceRef[] = []) => {
      const finalBubbles = bubbles.length > 0 ? bubbles : [''];
      const localId = messageId || `agt_${Date.now().toString(36)}`;
      setMessages((prev) => [
        ...prev,
        {
          key: localId,
          messageId: messageId ?? null,
          clientMsgId: null,
          sender: 'character',
          characterId: targetId,
          name: character?.name || title,
          bubbles: finalBubbles,
          ts: Math.floor(Date.now() / 1000),
          status: 'sent',
          emotionTag: '',
          replyTo: null,
          replySnippet: null,
          recalledAt: 0,
          recalledBy: '',
          mentions: [],
          streaming: false,
          messageType: 'text',
          mediaId: null,
          mediaMime: '',
          mediaDurationMs: 0,
          mediaFilename: '',
          sources,
          stickerId: null,
          voiceText: '',
          voice: null,
          localUri: null,
          localBase64: null,
        },
      ]);
    },
    [character?.name, targetId, title],
  );

  /** 追加本轮回复附带的文件（逐条独立消息，字段口径与文件消息一致）。 */
  const appendFileMessages = useCallback(
    (messageId: string | null, files: AgentFile[]) => {
      if (files.length === 0) return;
      setMessages((prev) => [
        ...prev,
        ...files.map((f, i) =>
          buildFileChatMessage(targetId, character?.name || title, f, i, messageId),
        ),
      ]);
    },
    [character?.name, targetId, title],
  );

  /**
   * 确认 / 客户端工具回传后的续轮归一化：
   * ok/denied/expired → 追加回复并收起输入态；needs_client → 执行下一个客户端工具后递归；
   * needs_confirm → 弹下一个确认框。任何一环出错 toast，不崩溃。
   */
  async function handleAgentContinuation(res: AgentContinuationResponse | null): Promise<void> {
    if (!res) return;
    switch (res.status) {
      case 'ok':
      case 'denied':
      case 'expired': {
        const bubbles = res.bubbles?.length
          ? res.bubbles.map((b) => sanitizeReasoningText(b))
          : res.text
            ? [sanitizeReasoningText(res.text)]
            : res.reply
              ? [sanitizeReasoningText(res.reply)]
              : [];
        const meaningful = bubbles.filter((b) => b.length > 0);
        if (meaningful.length > 0) {
          appendCharacterMessage(res.message_id ?? null, meaningful, res.sources ?? []);
        }
        appendFileMessages(res.message_id ?? null, res.files ?? []);
        setTyping(false);
        setToolLabel(null);
        break;
      }
      case 'needs_confirm': {
        const c = res.confirm;
        if (c) {
          setConfirmReq({
            id: c.id,
            label: c.label,
            detail: c.detail,
            tool: c.tool ?? null,
            expires_in: c.expires_in,
          });
        }
        break;
      }
      case 'needs_client': {
        const call = res.client_call;
        if (!call) break;
        const executed = await executeClientTool(call.name, call.args ?? {});
        try {
          const next = await submitClientToolResult(
            call.id,
            executed.ok,
            executed.result,
            executed.error ?? null,
          );
          await handleAgentContinuation(next);
        } catch (err) {
          setToast({
            id: Date.now(),
            text: err instanceof Error ? err.message : '客户端工具回传失败',
            retryable: false,
          });
          setTyping(false);
          setToolLabel(null);
        }
        break;
      }
    }
  }

  // ── 单聊 SSE 回执 ───────────────────────────────────────
  const stream: ChatStreamHandle = useChatStream(targetId, {
    onAck: (localId, messageId, ts, sessionId) => {
      outgoingRef.current.delete(localId);
      resolveFlushWaiter(localId);
      setMessages((prev) =>
        prev.map((m) => (m.clientMsgId === localId ? { ...m, messageId, status: 'sent', ts } : m)),
      );
      if (sessionId) void rememberSession(threadId, sessionId);
    },
    onTyping: (v) => setTyping(v),
    onToolStatus: (_messageId, phase, label) => {
      setToolLabel(phase === 'start' ? label : null);
    },
    onToolConfirm: (id, label, detail, extra) =>
      setConfirmReq({ id, label, detail, tool: extra?.tool ?? null, expires_in: extra?.expires_in }),
    onClientToolCall: async (id, name, args, label) => {
      setToolLabel(label || '正在处理');
      const executed = await executeClientTool(name, args);
      try {
        const res = await submitClientToolResult(
          id,
          executed.ok,
          executed.result,
          executed.error ?? null,
        );
        await handleAgentContinuation(res);
      } catch (err) {
        setToast({
          id: Date.now(),
          text: err instanceof Error ? err.message : '客户端工具回传失败',
          retryable: false,
        });
        setTyping(false);
        setToolLabel(null);
      }
    },
    onBubble: (messageId, index, text, delayMs) => {
      const apply = () =>
        setMessages((prev) => {
          const idx = prev.findIndex((m) => m.messageId === messageId && m.sender === 'character');
          if (idx >= 0) {
            const copy = [...prev];
            const bubbles = [...copy[idx].bubbles];
            bubbles[index] = text;
            copy[idx] = {
              ...copy[idx],
              bubbles,
              streaming: true,
            };
            return copy;
          }
          const bubbles: string[] = Array.from({ length: index }, () => '');
          bubbles[index] = text;
          const placeholder: ChatMessage = {
            key: messageId,
            messageId,
            clientMsgId: null,
            sender: 'character',
            characterId: targetId,
            name: character?.name || title,
            bubbles,
            ts: Math.floor(Date.now() / 1000),
            status: 'streaming',
            emotionTag: '',
            replyTo: null,
            replySnippet: null,
            recalledAt: 0,
            recalledBy: '',
            mentions: [],
            streaming: true,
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
          return [...prev, placeholder];
        });
      if (index === 0) apply();
      else timersRef.current.push(setTimeout(apply, delayMs));
    },
    onEmotion: (messageId, label) =>
      setMessages((prev) => prev.map((m) => (m.messageId === messageId ? { ...m, emotionTag: label } : m))),
    onSticker: (messageId, stickerId, label) =>
      setMessages((prev) =>
        prev.map((m) =>
          m.messageId === messageId
            ? { ...m, stickerId, voiceText: m.voiceText || `[表情包：${label}]` }
            : m,
        ),
      ),
    onVoice: (messageId, voice, audioBase64) =>
      setMessages((prev) =>
        prev.map((m) =>
          m.messageId === messageId
            ? {
                ...m,
                voice,
                ...(audioBase64
                  ? { localBase64: `data:${voice.mime};base64,${audioBase64}` }
                  : {}),
              }
            : m,
        ),
      ),
    onDone: (
      messageId,
      bubbles,
      text,
      ts,
      sessionId,
      stickerId,
      voice,
      sources,
      files,
      pendingConfirm,
    ) => {
      clearTimers();
      const isPending = pendingConfirm != null;
      setMessages((prev) =>
        prev.map((m) =>
          m.messageId === messageId
            ? {
                ...m,
                bubbles: bubbles.length > 0 ? bubbles : isPending ? [] : [text],
                ts,
                status: 'sent',
                streaming: false,
                stickerId: stickerId ?? m.stickerId,
                voice: voice ?? m.voice,
                voiceText: text || m.voiceText,
                sources: sources ?? m.sources,
              }
            : m,
        ),
      );
      appendFileMessages(messageId, files ?? []);
      setTyping(false);
      setToolLabel(null);
      // 兜底：tool_confirm 事件若早于 done 丢失，done 内嵌的确认卡仍可恢复弹层。
      if (pendingConfirm) {
        setConfirmReq({
          id: pendingConfirm.id,
          label: pendingConfirm.label,
          detail: pendingConfirm.detail,
          tool: pendingConfirm.tool ?? null,
          expires_in: pendingConfirm.expires_in,
        });
      }
      if (sessionId) void rememberSession(threadId, sessionId);
    },
    onError: (localId, detail, retryable) => {
      clearTimers();
      // 秒拒（断网 / 连接被拒）时 onError 可能早于乐观消息提交进 messages，回退刚发出的本地快照
      const target = messages.find((m) => m.clientMsgId === localId) ?? outgoingRef.current.get(localId);
      const fromQueueFlush = flushingRef.current.has(localId);
      if (retryable && target && !fromQueueFlush) void enqueueOfflineFromMessage(target);
      outgoingRef.current.delete(localId);
      if (fromQueueFlush) rejectFlushWaiter(localId, detail);
      setMessages((prev) =>
        prev.map((m) =>
          m.clientMsgId === localId
            ? retryable
              ? { ...m, status: 'pending', offline: true }
              : { ...m, status: 'failed' }
            : m,
        ),
      );
      setTyping(false);
      setToolLabel(null);
      setToast({ id: Date.now(), text: detail || '她走神了一下', retryable });
    },
  });

  // ── 多人流事件适配 ────────────────────────────────────
  const applyMultiEvent = useCallback(
    (ev: GroupStreamEvent, clientMsgId: string) => {
      switch (ev.type) {
        case 'ack':
          outgoingRef.current.delete(clientMsgId);
          resolveFlushWaiter(clientMsgId);
          setMessages((prev) =>
            prev.map((m) =>
              m.clientMsgId === clientMsgId ? { ...m, messageId: ev.event_id || m.messageId, status: 'sent' } : m,
            ),
          );
          break;
        case 'consider':
          break;
        case 'speech_start': {
          spokeRef.current = true;
          const placeholder: ChatMessage = {
            key: ev.event_id,
            messageId: ev.event_id,
            clientMsgId: null,
            sender: 'character',
            characterId: ev.character_id,
            name: boot?.characters.find((c) => c.id === ev.character_id)?.name || ev.character_id,
            bubbles: [''],
            ts: Math.floor(Date.now() / 1000),
            status: 'pending',
            emotionTag: '',
            replyTo: null,
            replySnippet: null,
            recalledAt: 0,
            recalledBy: '',
            mentions: [],
            streaming: true,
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
          setMessages((prev) => [...prev, placeholder]);
          break;
        }
        case 'token':
          setMessages((prev) => {
            const idx = prev.findIndex((m) => m.messageId === ev.event_id);
            if (idx < 0) return prev;
            const copy = [...prev];
            const tail = copy[idx].bubbles[copy[idx].bubbles.length - 1] ?? '';
            const bubbles = [...copy[idx].bubbles];
            // 在累积文本上清洗（与单聊同口径），避免逐片切标签误伤正常文本
            bubbles[bubbles.length - 1] = sanitizeReasoningText(tail + ev.delta);
            copy[idx] = { ...copy[idx], bubbles, status: 'streaming' };
            return copy;
          });
          break;
        case 'speech_end':
          setMessages((prev) =>
            prev.map((m) => {
              const cleaned = sanitizeReasoningText(ev.text || bodyText(m));
              return m.messageId === ev.event_id
                ? {
                    ...m,
                    bubbles: [cleaned || bodyText(m)],
                    ts: ev.ts,
                    mentions: ev.mentions,
                    status: 'sent',
                    streaming: false,
                  }
                : m;
            }),
          );
          break;
        case 'round_end':
          break;
        case 'silence':
          if (!spokeRef.current) setSilenceNotice(true);
          busyRef.current = false;
          setSending(false);
          break;
        case 'sync':
          setMessages((prev) => {
            const fresh = ev.events.map((e) => lineFromGroupEvent(bootRef.current, e));
            const known = new Set(prev.map((m) => m.key));
            return [...prev, ...fresh.filter((f) => !known.has(f.key))];
          });
          break;
        case 'done':
          busyRef.current = false;
          setSending(false);
          break;
        case 'error': {
          setStreamError(ev.detail || '这边有点卡');
          const failedMsg =
            messages.find((m) => m.clientMsgId === clientMsgId) ?? outgoingRef.current.get(clientMsgId);
          const fromQueueFlush = flushingRef.current.has(clientMsgId);
          if (ev.retryable && failedMsg && !fromQueueFlush) void enqueueOfflineFromMessage(failedMsg);
          outgoingRef.current.delete(clientMsgId);
          if (fromQueueFlush) rejectFlushWaiter(clientMsgId, ev.detail || '发送失败');
          setMessages((prev) =>
            prev.map((m) =>
              m.clientMsgId === clientMsgId
                ? ev.retryable
                  ? { ...m, status: 'pending', offline: true }
                  : { ...m, status: 'failed' }
                : m,
            ),
          );
          busyRef.current = false;
          setSending(false);
          break;
        }
      }
    },
    [boot, enqueueOfflineFromMessage, messages, rejectFlushWaiter, resolveFlushWaiter],
  );

  const startMultiStream = useCallback(
    (path: string, body: Record<string, unknown>) => {
      const clientMsgId = String(body.client_msg_id || '');
      const handle = streamRequest({
        path,
        body,
        onEvent: (event) => applyMultiEvent(event as GroupStreamEvent, clientMsgId),
        onError: (err) => {
          setStreamError(err.message || '这边有点卡');
          const fromQueueFlush = flushingRef.current.has(clientMsgId);
          if (isQueueableError(err)) {
            const failedMsg =
              messages.find((m) => m.clientMsgId === clientMsgId) ?? outgoingRef.current.get(clientMsgId);
            if (failedMsg && !fromQueueFlush) void enqueueOfflineFromMessage(failedMsg);
            setMessages((prev) =>
              prev.map((m) =>
                m.clientMsgId === clientMsgId ? { ...m, status: 'pending', offline: true } : m,
              ),
            );
          }
          outgoingRef.current.delete(clientMsgId);
          if (fromQueueFlush) rejectFlushWaiter(clientMsgId, err.message || '发送失败');
          busyRef.current = false;
        },
      });
      multiStreamRef.current = handle;
    },
    [applyMultiEvent, enqueueOfflineFromMessage, messages, rejectFlushWaiter],
  );

  // ── 发送 / 重试 ───────────────────────────────────────
  const pushMine = useCallback(
    (text: string, clientMsgId: string, override: Partial<ChatMessage> = {}): ChatMessage => ({
      key: clientMsgId,
      messageId: null,
      clientMsgId,
      sender: 'user',
      characterId: '',
      name: me?.display_name || me?.username || '我',
      bubbles: [text],
      ts: Math.floor(Date.now() / 1000),
      status: 'pending',
      emotionTag: '',
      replyTo: reply?.messageId ?? null,
      replySnippet: reply
        ? { message_id: reply.messageId, text: reply.snippet, sender: reply.name }
        : null,
      recalledAt: 0,
      recalledBy: '',
      mentions: [],
      streaming: false,
      messageType: 'text',
      mediaId: null,
      mediaMime: '',
      mediaDurationMs: 0,
      mediaFilename: '',
      sources: [],
      stickerId: null,
      voiceText: text,
      voice: null,
      localUri: null,
      localBase64: null,
      ...override,
    }),
    [me, reply],
  );

  /** 打开单聊流：带媒体 / 表情字段，会话连续性由 threadSessions 取 */
  const openDirectStream = useCallback(
    (
      localId: string,
      text: string,
      extra: {
        messageType?: string;
        mediaId?: string;
        mediaFilename?: string;
        stickerId?: string;
        durationMs?: number;
      } = {},
    ) => {
      const sessionId = sessionOf(threadId);
      stream.open(localId, text, {
        sessionId,
        replyTo: reply?.messageId ?? null,
        ...extra,
      });
    },
    [stream, threadId, reply],
  );

  /** 按 FIFO 重发队列里属于本会话的条目；复用既有流链路，ack 后由回执绑定服务端消息 */
  /**
   * 按 FIFO 重发队列里属于本会话的条目；复用既有流链路，ack 才 resolve（队列才移除），
   * error / 超时才 reject（队列累加 attempts，满 MAX_ATTEMPTS 标 failed）；同一时刻只跑一轮。
   */
  const flushOffline = useCallback(async () => {
    if (offlineFlushRunningRef.current) return;
    const mine = queueItemsForThread(queued, threadId);
    if (mine.length === 0) return;
    offlineFlushRunningRef.current = true;
    try {
      await flush(async (msg) => {
        flushingRef.current.add(msg.id);
        try {
          await new Promise<void>((resolve, reject) => {
            const timer = setTimeout(() => {
              if (flushWaitersRef.current.delete(msg.id)) reject(new Error('发送超时'));
            }, 20000);
            flushWaitersRef.current.set(msg.id, {
              resolve: () => {
                clearTimeout(timer);
                resolve();
              },
              reject: (err) => {
                clearTimeout(timer);
                reject(err);
              },
            });
            try {
              if (kind === 'multi') {
                const mentions = Array.isArray(msg.payload?.mentions) ? msg.payload.mentions : [];
                startMultiStream(groupStreamPath(targetId), {
                  client_msg_id: msg.id,
                  text: msg.text,
                  mentions,
                  reply_to: msg.replyTo,
                });
                return;
              }
              openDirectStream(msg.id, msg.text, {
                messageType: msg.messageType,
                mediaId: msg.mediaId || undefined,
                stickerId: typeof msg.payload?.stickerId === 'string' ? msg.payload.stickerId : undefined,
              });
            } catch (err) {
              rejectFlushWaiter(msg.id, err instanceof Error ? err.message : '发送失败');
            }
          });
        } finally {
          flushingRef.current.delete(msg.id);
          flushWaitersRef.current.delete(msg.id);
        }
      });
    } finally {
      offlineFlushRunningRef.current = false;
    }
  }, [
    queued,
    flush,
    threadId,
    kind,
    startMultiStream,
    targetId,
    openDirectStream,
    rejectFlushWaiter,
  ]);

  // 回前台 / 定时（20s）按 FIFO 重发本会话离线队列；无待发条目时不空转
  useEffect(() => {
    const onState = (state: string) => {
      if (state === 'active') void flushOffline();
    };
    const sub = AppState.addEventListener('change', onState);
    const timer = setInterval(() => void flushOffline(), 20000);
    return () => {
      sub.remove();
      clearInterval(timer);
    };
  }, [flushOffline]);

  // 历史加载后，把仍在队列里的本会话条目还原到本地列表（重启 / 重进会话不丢）
  useEffect(() => {
    if (loading) return;
    setMessages((prev) => {
      const known = new Set(prev.map((m) => m.clientMsgId ?? m.key));
      const fresh = queueItemsForThread(queued, threadId)
        .filter((q) => !known.has(q.id))
        .map((q) => queuedToChatMessage(q, me?.display_name || me?.username || '我'));
      return fresh.length > 0 ? [...prev, ...fresh] : prev;
    });
  }, [queued, loading, threadId, me]);

  // 队列状态回流本地气泡：pending → 待发送；failed → 发送失败，点此重试（点按走 handleQueuedRetry）
  useEffect(() => {
    const mine = queueItemsForThread(queued, threadId);
    if (mine.length === 0) return;
    const byId = new Map(mine.map((q) => [q.id, q] as const));
    setMessages((prev) => {
      let changed = false;
      const next = prev.map((m) => {
        const q = byId.get(m.clientMsgId ?? m.key);
        if (!q) return m;
        const state = messageStatusForQueue(q.status);
        if (m.status === state.status && m.offline === state.offline) return m;
        changed = true;
        return { ...m, ...state };
      });
      return changed ? next : prev;
    });
  }, [queued, threadId]);

  /** 表情包：本地乐观上屏，再带 sticker_id 打开流 */
  const sendSticker = useCallback(
    (stickerId: string) => {
      const localId = genClientMsgId();
      const preview = `[表情包：${stickerId}]`;
      setMessages((prev) => [
        ...prev,
        pushMine('', localId, {
          messageType: 'sticker',
          stickerId,
          bubbles: [preview],
          voiceText: preview,
        }),
      ]);
      openDirectStream(localId, '', { messageType: 'sticker', stickerId });
    },
    [openDirectStream, pushMine],
  );

  /** 媒体统一流程：先 uploadMedia 拿 media_id，再打开流；失败置 failed 并 toast */
  const sendMedia = useCallback(
    async (
      kind: 'image' | 'voice' | 'video' | 'file',
      base64: string,
      mime: string,
      durationMs: number,
      filename = '',
    ) => {
      const localId = genClientMsgId();
      const placeholder =
        kind === 'image'
          ? '[图片]'
          : kind === 'voice'
            ? '[语音]'
            : kind === 'video'
              ? '[视频]'
              : `[文件：${filename}]`;
      setMessages((prev) => [
        ...prev,
        pushMine('', localId, {
          messageType: kind,
          mediaMime: mime,
          mediaDurationMs: durationMs,
          mediaFilename: filename,
          localBase64: `data:${mime};base64,${base64}`,
          bubbles: [placeholder],
          // 媒体气泡不展示占位说明；摘要缺省由 mediaSummary 兜底，语音转写等服
          // 务端结果在历史刷新后回填。
          voiceText: kind === 'file' ? filename : '',
        }),
      ]);
      try {
        const up = await uploadMedia(kind, base64, mime, durationMs, filename);
        const upFilename = up.filename || filename;
        setMessages((prev) =>
          prev.map((m) =>
            m.key === localId
              ? {
                  ...m,
                  mediaId: up.media_id,
                  mediaMime: up.mime,
                  mediaDurationMs: up.duration_ms,
                  mediaFilename: upFilename,
                }
              : m,
          ),
        );
        openDirectStream(localId, '', {
          messageType: kind,
          mediaId: up.media_id,
          mediaFilename: upFilename,
          durationMs: up.duration_ms,
        });
      } catch (err) {
        setMessages((prev) =>
          prev.map((m) => (m.key === localId ? { ...m, status: 'failed' } : m)),
        );
        setToast({
          id: Date.now(),
          text: err instanceof Error ? err.message : '媒体没发出去',
          retryable: true,
        });
      }
    },
    [openDirectStream, pushMine],
  );

  const send = useCallback(
    (raw: string, retryMsg?: ChatMessage) => {
      const trimmed = raw.trim();
      if (!trimmed) return;
      const localId = retryMsg?.clientMsgId ?? genClientMsgId();
      const replyTo = reply?.messageId ?? null;
      // 提到谁：文本里真的还留着 `@名字` 才算（删掉 @ 文本就不再提），重试按原消息还原
      const picked =
        kind === 'multi'
          ? (retryMsg ? atMembers.filter((m) => retryMsg.mentions.includes(m.name)) : mentions).filter(
              (m) => trimmed.includes(`@${m.name}`),
            )
          : [];
      const mentionNames = picked.map((m) => m.name);

      if (kind === 'multi') {
        if (busyRef.current) return;
        spokeRef.current = false;
        setSilenceNotice(false);
        if (!retryMsg) {
          const mineMsg = pushMine(trimmed, localId, { mentions: mentionNames });
          outgoingRef.current.set(localId, mineMsg);
          setMessages((prev) => [...prev, mineMsg]);
        } else {
          outgoingRef.current.set(localId, { ...retryMsg, mentions: mentionNames, status: 'pending' });
          setMessages((prev) =>
            prev.map((m) => (m.key === retryMsg.key ? { ...m, status: 'pending' } : m)),
          );
        }
        setInput('');
        setReply(null);
        setMentions([]);
        setStreamError(null);
        busyRef.current = true;
        setSending(true);
        startMultiStream(groupStreamPath(targetId), {
          client_msg_id: localId,
          text: trimmed,
          mentions: picked.map((m) => m.character_id),
          reply_to: replyTo ?? '',
        });
        return;
      }

      if (!retryMsg) {
        const mineMsg = pushMine(trimmed, localId);
        outgoingRef.current.set(localId, mineMsg);
        setMessages((prev) => [...prev, mineMsg]);
      } else {
        outgoingRef.current.set(localId, { ...retryMsg, status: 'pending' });
        setMessages((prev) =>
          prev.map((m) => (m.key === retryMsg.key ? { ...m, status: 'pending' } : m)),
        );
      }
      const sessionId = sessionOf(threadId);
      setInput('');
      setReply(null);
      setToast(null);
      // 重试复用同一 client_msg_id，服务端据此幂等去重
      stream.open(localId, trimmed, { sessionId, replyTo });
    },
    [kind, pushMine, reply, startMultiStream, stream, targetId, threadId, atMembers, mentions],
  );

  /** 重试：媒体消息复用已上传 media_id；上传阶段失败则提示重选；文本走原链路 */
  const retryMessage = useCallback(    (msg: ChatMessage) => {
      if (msg.messageType !== 'text') {
        if (!msg.mediaId) {
          setToast({ id: Date.now(), text: '媒体上传失败，请重新选择', retryable: false });
          return;
        }
        setMessages((prev) =>
          prev.map((m) => (m.key === msg.key ? { ...m, status: 'pending' } : m)),
        );
        openDirectStream(msg.clientMsgId ?? msg.key, summaryOf(msg), {
          messageType: msg.messageType,
          mediaId: msg.mediaId,
          mediaFilename: msg.mediaFilename || undefined,
          stickerId: msg.stickerId ?? undefined,
          durationMs: msg.mediaDurationMs,
        });
        return;
      }
      send(bodyText(msg), msg);
    },
    [openDirectStream, send],
  );

  const retryFailed = useCallback(() => {
    const failed = [...messages].reverse().find((m) => m.sender === 'user' && m.status === 'failed');
    if (failed) retryMessage(failed);
  }, [messages, retryMessage]);

  /** 手动点按状态重试：先把 failed 重置为 pending，再 flush 重发；非队列条目走原重试链路 */
  const handleQueuedRetry = useCallback(
    async (msg: ChatMessage) => {
      await retryQueueFailed();
      const stillQueued = queueById.has(msg.clientMsgId ?? msg.key);
      if (stillQueued) await flushOffline();
      else retryMessage(msg);
    },
    [retryQueueFailed, queueById, flushOffline, retryMessage],
  );

  // 多人：都没接话时推一下
  const nudge = useCallback(() => {
    if (busyRef.current) return;
    setSilenceNotice(false);
    setStreamError(null);
    busyRef.current = true;
    setSending(true);
    startMultiStream(groupSimulatePath(targetId), { rounds: 2, seed_text: '' });
  }, [startMultiStream, targetId]);

  // ── 引用 / 撤回 / 删除本地 ───────────────────────────
  const handleCopy = useCallback(async (msg: ChatMessage) => {
    const ok = await copyText(bodyText(msg));
    setToast({ id: Date.now(), text: ok ? '已复制' : '复制没成功', retryable: false });
  }, []);

  /** 朗读：TTS 合成后本地顺序播放（同一时刻只播一条）；多段时逐段接续，失败 toast */
  const handleRead = useCallback(
    async (msg: ChatMessage) => {
      const text = bodyText(msg);
      if (!text) return;
      try {
        const res = await tts(targetId, text);
        if (res.segments && res.segments.length > 0) {
          void playSegmentQueue(
            res.segments.map((s) => ({
              audio_base64: s.audio_base64,
              mime: s.mime,
              duration_ms: s.duration_ms,
            })),
          );
        } else {
          playBase64(res.audio_base64, res.mime);
        }
      } catch (err) {
        setToast({
          id: Date.now(),
          text: err instanceof Error ? err.message : '朗读没合成出来',
          retryable: false,
        });
      }
    },
    [targetId],
  );

  const handleQuote = useCallback((msg: ChatMessage) => {
    setReply({
      messageId: msg.messageId ?? msg.key,
      // 与历史回包口径一致：自己的消息统一署名「我」，对方署名角色名。
      name: msg.sender === 'user' ? '我' : msg.name || '对方',
      snippet: bodyText(msg),
    });
    setActionMsg(null);
  }, []);

  const handleRecall = useCallback(
    async (msg: ChatMessage) => {
      if (!msg.messageId) return;
      try {
        if (kind === 'multi') {
          await recallGroupMessage(targetId, msg.messageId);
        } else {
          await recallMessage(targetId, msg.messageId);
        }
      } catch {
        /* 接口失败仍本地置墓碑，下一次拉历史以服务端为准 */
      }
      setMessages((prev) =>
        prev.map((m) =>
          m.key === msg.key
            ? {
                ...m,
                recalledAt: Math.floor(Date.now() / 1000),
                recalledBy: m.sender === 'user' ? 'user' : 'character',
                bubbles: [],
              }
            : m,
        ),
      );
      setActionMsg(null);
    },
    [targetId, kind],
  );

  // ── 1.8.0 搜索定位 / 多选 / 转发 / 收藏 / 导出清空 ──────────────────────

  const forwardTargets = useMemo<ForwardTarget[]>(() => {
    const direct = (boot?.conversations ?? [])
      .filter((c) => c.kind === 'direct')
      .map((c) => {
        const character = boot?.characters.find((x) => x.id === c.character_id);
        return {
          kind: 'chat' as TargetKind,
          id: c.character_id,
          title: c.title || character?.name || c.character_id,
          subtitle: character?.tagline || '',
        };
      });
    const groups = (boot?.groups ?? []).map((g) => ({
      kind: 'group' as TargetKind,
      id: g.room_id,
      title: g.name,
      subtitle: `${g.member_count} 人`,
      stack: g.avatar_stack,
    }));
    return [...direct, ...groups];
  }, [boot]);

  const clearHighlight = useCallback(() => {
    if (highlightTimer.current) clearTimeout(highlightTimer.current);
    highlightTimer.current = null;
    setHighlightId(null);
  }, []);

  const locateHit = useCallback((hit: ThreadSearchHit) => {
    const ok = listRef.current?.scrollToMessage(hit.message_id) ?? false;
    if (!ok) {
      setToast({ id: Date.now(), text: '未在当前加载的消息中找到', retryable: false });
      return;
    }
    setHighlightId(hit.message_id);
    if (highlightTimer.current) clearTimeout(highlightTimer.current);
    highlightTimer.current = setTimeout(() => setHighlightId(null), 2000);
  }, []);

  const enterSelectMode = useCallback((msg: ChatMessage) => {
    setActionMsg(null);
    setSelectMode(true);
    setSelectedIds([msg.messageId ?? msg.key]);
  }, []);

  const toggleSelect = useCallback((id: string) => {
    setSelectedIds((prev) => (prev.includes(id) ? prev.filter((x) => x !== id) : [...prev, id]));
  }, []);

  const exitSelectMode = useCallback(() => {
    setSelectMode(false);
    setSelectedIds([]);
  }, []);

  const handleLongPress = useCallback(
    (msg: ChatMessage) => {
      if (selectMode) toggleSelect(msg.messageId ?? msg.key);
      else setActionMsg(msg);
    },
    [selectMode, toggleSelect],
  );

  const handleFavorite = useCallback(
    async (msg: ChatMessage) => {
      setActionMsg(null);
      if (!msg.messageId) {
        setToast({ id: Date.now(), text: '这条消息还不能收藏', retryable: false });
        return;
      }
      try {
        await favoriteMessage(targetId, msg.messageId);
        setToast({ id: Date.now(), text: '已收藏', retryable: false });
      } catch (err) {
        setToast({ id: Date.now(), text: err instanceof Error ? err.message : '收藏没成功', retryable: false });
      }
    },
    [targetId],
  );

  const handleForward = useCallback((msg: ChatMessage) => {
    setActionMsg(null);
    setForwardSingleId(msg.messageId);
    setForwardOpen(true);
  }, []);

  const handleForwardTarget = useCallback(
    async (target: ForwardTarget) => {
      setForwardOpen(false);
      const ids = forwardSingleId ? [forwardSingleId] : selectedIds;
      if (ids.length === 0) return;
      try {
        if (forwardSingleId) {
          await forwardMessage(targetId, forwardSingleId, target.kind, target.id);
          setToast({ id: Date.now(), text: '已转发', retryable: false });
        } else {
          const res = await batchMessages(targetId, 'forward', selectedIds, {
            targetKind: target.kind,
            targetId: target.id,
          });
          const agg = aggregateBatch(res.results);
          setToast({
            id: Date.now(),
            text: `已转发 ${agg.ok_count} 条${agg.fail_count ? `，${agg.fail_count} 条失败` : ''}`,
            retryable: false,
          });
          exitSelectMode();
        }
      } catch (err) {
        setToast({ id: Date.now(), text: err instanceof Error ? err.message : '转发没成功', retryable: false });
      }
    },
    [forwardSingleId, selectedIds, targetId, exitSelectMode],
  );

  const handleBatchDelete = useCallback(async () => {
    if (selectedIds.length === 0) return;
    try {
      const res = await batchMessages(targetId, 'delete', selectedIds);
      const agg = aggregateBatch(res.results);
      setMessages((prev) => prev.filter((m) => !selectedIds.includes(m.messageId ?? m.key)));
      setToast({
        id: Date.now(),
        text: `已删除 ${agg.ok_count} 条${agg.fail_count ? `，${agg.fail_count} 条失败` : ''}`,
        retryable: false,
      });
      exitSelectMode();
    } catch (err) {
      setToast({ id: Date.now(), text: err instanceof Error ? err.message : '删除没成功', retryable: false });
    }
  }, [selectedIds, targetId, exitSelectMode]);

  const handleBatchFavorite = useCallback(async () => {
    if (selectedIds.length === 0) return;
    try {
      const res = await batchMessages(targetId, 'favorite', selectedIds);
      const agg = aggregateBatch(res.results);
      setToast({
        id: Date.now(),
        text: `已收藏 ${agg.ok_count} 条${agg.fail_count ? `，${agg.fail_count} 条失败` : ''}`,
        retryable: false,
      });
      exitSelectMode();
    } catch (err) {
      setToast({ id: Date.now(), text: err instanceof Error ? err.message : '收藏没成功', retryable: false });
    }
  }, [selectedIds, targetId, exitSelectMode]);

  const handleHideMessage = useCallback(
    async (msg: ChatMessage) => {
      setActionMsg(null);
      if (msg.messageId) {
        try {
          await deleteMessage(targetId, msg.messageId);
        } catch {
          /* 失败仍本地移除，下次拉历史以服务端为准 */
        }
      }
      setMessages((prev) => prev.filter((m) => m.key !== msg.key));
    },
    [targetId],
  );

  /** 群聊顶栏「更多」里的导出（单聊的导出在聊天信息页） */
  const handleExport = useCallback(async () => {
    setMoreOpen(false);
    try {
      const res = await exportThread(targetId, 'md');
      const fileName = res.filename || `chat-${targetId}.md`;
      const file = new File(Paths.cache, fileName);
      await file.write(res.content);
      await Share.share({ title: fileName, message: '聊天记录导出', url: file.uri });
    } catch (err) {
      setToast({ id: Date.now(), text: err instanceof Error ? err.message : '导出没成功', retryable: false });
    }
  }, [targetId]);

  /** 群聊顶栏「更多」里的清空（单聊的清空在聊天信息页） */
  const handleClear = useCallback(() => {
    setMoreOpen(false);
    Alert.alert('清空聊天记录', '只清空这段聊天里的消息记录，不会清除她记住的事实与情景记忆。确定清空吗？', [
      { text: '取消', style: 'cancel' },
      {
        text: '清空记录',
        style: 'destructive',
        onPress: async () => {
          if (!shouldClearMessages(true, messages.length)) return;
          try {
            await clearThreadMessages(targetId);
            setMessages([]);
            setToast({ id: Date.now(), text: '聊天记录已清空', retryable: false });
          } catch (err) {
            setToast({ id: Date.now(), text: err instanceof Error ? err.message : '清空没成功', retryable: false });
          }
        },
      },
    ]);
  }, [messages.length, targetId]);

  /**
   * 敏感操作确认：回传 confirm_id 与选择，按续轮响应递归处理
   * （放行回复 / 拒绝 / 过期 / 下一客户端工具 / 下一确认框）。busy ref 防重复点击与并发。
   * 可重试错误保留确认卡，便于再次提交；409 / 404 不重试。
   */
  const handleConfirmResolve = useCallback(
    async (accepted: boolean) => {
      if (!confirmReq || confirmBusyRef.current) return;
      confirmBusyRef.current = true;
      const req = confirmReq;
      setConfirmReq(null);
      try {
        const res = await resolveConfirmApi(req.id, accepted);
        await handleAgentContinuation(res);
      } catch (err) {
        const retryable = err instanceof ApiError ? err.retryable : true;
        if (retryable) setConfirmReq(req);
        setToast({
          id: Date.now(),
          text: err instanceof Error ? err.message : '确认操作失败',
          retryable,
        });
      } finally {
        confirmBusyRef.current = false;
      }
    },
    [confirmReq, handleAgentContinuation],
  );

  /** 弹层关闭（背景 / 返回键）：服务端标记取消，不执行副作用。 */
  const handleConfirmCancel = useCallback(async () => {
    if (!confirmReq || confirmBusyRef.current) return;
    const req = confirmReq;
    setConfirmReq(null);
    confirmBusyRef.current = true;
    try {
      await cancelToolConfirm(req.id);
    } catch {
      /* 取消失败按本地关闭处理；服务端 TTL 到期也会自动结案。 */
    } finally {
      confirmBusyRef.current = false;
    }
  }, [confirmReq]);

  const handleCapabilityResult = useCallback(
    (result: ModuleRunResult) => {
      if (!result.result) return;
      const localId = result.written_message_id || `mod_${Date.now()}`;
      setMessages((prev) => [
        ...prev,
        {
          key: localId,
          messageId: result.written_message_id || null,
          clientMsgId: null,
          sender: 'character',
          characterId: targetId,
          name: character?.name || title,
          bubbles: [result.result],
          ts: Math.floor(Date.now() / 1000),
          status: 'sent',
          emotionTag: '',
          replyTo: null,
          replySnippet: null,
          recalledAt: 0,
          recalledBy: '',
          mentions: [],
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
        },
      ]);
    },
    [character?.name, targetId, title],
  );

  // ── 列表行（含时间分隔与分组上下文） ───────────────────
  const rows = useMemo<ListRow[]>(() => {
    const out: ListRow[] = [];
    messages.forEach((m, i) => {
      const prev = messages[i - 1];
      if (!prev || timeBreak(prev.ts, m.ts)) {
        out.push({ kind: 'divider', key: `d-${m.ts}-${i}`, label: formatTimeLabel(m.ts) });
      }
      const inGroup = Boolean(prev && sameSender(prev, m) && !timeBreak(prev.ts, m.ts));
      out.push({
        kind: 'msg',
        key: m.key,
        msg: m,
        showAvatar: true,
        showName: !inGroup,
        inGroup,
      });
    });
    return out;
  }, [messages]);

  const hasChat = messages.some((m) => m.sender !== 'system');

  const multiFooter = (
    <>
      {silenceNotice ? (
        <View style={[styles.silenceBox, { backgroundColor: theme.surface2, borderColor: theme.line }]}>
          <Ionicons name="moon-outline" size={15} color={theme.text3} />
          <Text style={[type.meta, { color: theme.text3, flex: 1 }]}>她们这会儿都没接话</Text>
          <Pressable onPress={nudge} hitSlop={8} accessibilityRole="button" accessibilityLabel="推她们一下">
            <Text style={[type.meta, { color: theme.brand, fontWeight: '600' }]}>推她们一下</Text>
          </Pressable>
        </View>
      ) : null}
      {streamError ? (
        <View style={[styles.silenceBox, { borderColor: theme.danger }]}>
          <Text style={[type.meta, { color: theme.danger, flex: 1 }]}>{streamError}</Text>
          <Pressable onPress={nudge} hitSlop={8}>
            <Text style={[type.meta, { color: theme.brand, fontWeight: '600' }]}>重试</Text>
          </Pressable>
        </View>
      ) : null}
    </>
  );

  // 顶栏动作按会话类型分档：单聊只有一个「⋯」→ 聊天信息页；群聊沿用原有搜索 / 更多
  const headerActions =
    kind === 'direct'
      ? { onInfo: onOpenInfo }
      : {
          onSearch: () => setSearchOpen((v) => !v),
          ...(onGroupInfo ? { onGroupInfo } : {}),
          onMore: () => setMoreOpen((v) => !v),
        };

  // ── 三态 ─────────────────────────────────────────────
  if (loading) {
    return (
      <Screen padded={false} paperCalm>
        <ChatHeader
          title={title}
          subtitle={kind === 'multi' ? multiSubtitle : directPresence}
          onBack={onBack}
          {...headerActions}
        />
        <View style={styles.skeleton}>
          <Skeleton height={18} width="62%" />
          <Skeleton height={18} width="48%" />
          <Skeleton height={18} width="70%" />
          <Skeleton height={18} width="40%" />
        </View>
      </Screen>
    );
  }

  if (loadError) {
    return (
      <Screen padded={false} paperCalm>
        <ChatHeader
          title={title}
          subtitle={kind === 'multi' ? multiSubtitle : directPresence}
          onBack={onBack}
          {...headerActions}
        />
        <ErrorState message={loadError} onRetry={() => void loadHistory(false)} />
      </Screen>
    );
  }

  return (
    <Screen padded={false} paperCalm>
      {/* 该会话的纸感背景膜：聊天信息页所选，压在最底层、不吃触摸 */}
      {bgWash !== 'transparent' ? (
        <View pointerEvents="none" style={[StyleSheet.absoluteFill, { backgroundColor: bgWash }]} />
      ) : null}
      <KeyboardAvoidingView
        style={{ flex: 1 }}
        behavior={Platform.OS === 'ios' ? 'padding' : undefined}
      >
        <ChatHeader
          title={title}
          subtitle={kind === 'multi' ? multiSubtitle : directPresence}
          onBack={onBack}
          {...headerActions}
        />

        {searchOpen ? (
          <ThreadSearchBar cid={targetId} onClose={() => setSearchOpen(false)} onLocate={locateHit} />
        ) : null}

        {selectMode ? (
          <SelectionBar
            count={selectedIds.length}
            onForward={() => {
              setForwardSingleId(null);
              setForwardOpen(true);
            }}
            onDelete={handleBatchDelete}
            onFavorite={handleBatchFavorite}
            onCancel={exitSelectMode}
          />
        ) : null}

        {!hasChat ? (
          <EmptyState
            cid={targetId}
            name={character?.name || title}
            status={kind === 'multi' ? '她们都在，只是还没人先开口。' : directPresence}
            prompts={prompts}
            onPick={(text) => send(text)}
          />
        ) : (
          <MessageList
            ref={listRef}
            kind={kind}
            rows={rows}
            typing={typing}
            toolLabel={toolLabel}
            hasMore={hasMore}
            prepending={prepending}
            onPrepend={() => void loadHistory(true)}
            onLongPress={handleLongPress}
            onRetry={handleQueuedRetry}
            footer={kind === 'multi' ? multiFooter : undefined}
            highlightId={highlightId}
            selectMode={selectMode}
            selectedIds={selectedIds}
            onToggleSelect={toggleSelect}
          />
        )}

        <Composer
          value={input}
          onChange={setInput}
          onSend={() => send(input)}
          onPlus={() => setPlusOpen(true)}
          reply={reply}
          onClearReply={() => setReply(null)}
          draftKey={threadId}
          disabled={sending}
          sending={sending}
          placeholder=""
          direct={kind === 'direct'}
          onSendVoice={(base64, mime, durationMs) => void sendMedia('voice', base64, mime, durationMs)}
          onRecordingError={(text) => setToast({ id: Date.now(), text, retryable: false })}
          atMembers={kind === 'multi' ? atMembers : undefined}
          onMention={(member) =>
            setMentions((prev) =>
              prev.some((m) => m.character_id === member.character_id) ? prev : [...prev, member],
            )
          }
        />

        <PlusPanel
          visible={plusOpen}
          onClose={() => setPlusOpen(false)}
          onCall={() => onOpenCall?.()}
          onOpenVideoCall={() => onOpenVideoCall?.()}
          onAction={() => setTimeout(() => setCapOpen(true), 220)}
          direct={kind === 'direct'}
          onPickImage={(base64, mime) => void sendMedia('image', base64, mime, 0)}
          onPickVideo={(base64, mime, durationMs) => void sendMedia('video', base64, mime, durationMs)}
          onPickFile={(base64, mime, filename) => void sendMedia('file', base64, mime, 0, filename)}
          onEmoji={() => setEmojiOpen(true)}
          onMediaError={(text) => setToast({ id: Date.now(), text, retryable: false })}
        />

        <EmojiPanel
          visible={emojiOpen}
          onClose={() => setEmojiOpen(false)}
          onPick={(stickerId) => sendSticker(stickerId)}
        />

        <CapabilitySheet
          visible={capOpen}
          cid={targetId}
          onClose={() => setCapOpen(false)}
          onCall={() => onOpenCall?.()}
          onResult={handleCapabilityResult}
        />

        <MessageActions
          message={actionMsg}
          allowRecall={true}
          onClose={() => setActionMsg(null)}
          onCopy={handleCopy}
          onQuote={handleQuote}
          onRecall={handleRecall}
          onDeleteLocal={handleHideMessage}
          onRead={handleRead}
          onFavorite={handleFavorite}
          onForward={handleForward}
          onMultiSelect={enterSelectMode}
        />

        <ForwardSheet
          visible={forwardOpen}
          targets={forwardTargets}
          onClose={() => setForwardOpen(false)}
          onSelect={handleForwardTarget}
        />

        <Modal
          visible={confirmReq != null}
          transparent
          animationType="fade"
          onRequestClose={() => void handleConfirmCancel()}
        >
          <View style={styles.confirmBackdrop}>
            <View
              style={[
                styles.confirmCard,
                { backgroundColor: theme.surface, borderColor: theme.line },
              ]}
            >
              <Text style={[type.nav, { color: theme.text }]}>{confirmReq?.label}</Text>
              {confirmReq?.detail ? (
                <Text style={[type.meta, { color: theme.text2, marginTop: space.sm }]}>
                  {confirmReq.detail}
                </Text>
              ) : null}
              <View style={styles.confirmActions}>
                <Pressable
                  onPress={() => void handleConfirmResolve(false)}
                  hitSlop={8}
                  accessibilityRole="button"
                  accessibilityLabel="拒绝"
                  style={[styles.confirmBtn, { borderColor: theme.line }]}
                >
                  <Text style={[type.meta, { color: theme.text2 }]}>拒绝</Text>
                </Pressable>
                <Pressable
                  onPress={() => void handleConfirmResolve(true)}
                  hitSlop={8}
                  accessibilityRole="button"
                  accessibilityLabel="允许"
                  style={[
                    styles.confirmBtn,
                    { backgroundColor: theme.accentSoft, borderColor: theme.accent },
                  ]}
                >
                  <Text style={[type.meta, { color: theme.accent, fontWeight: '600' }]}>允许</Text>
                </Pressable>
              </View>
            </View>
          </View>
        </Modal>

        {kind === 'multi' ? (
          <ActionSheet
            visible={moreOpen}
            title="聊天记录"
            actions={[
              { label: '搜索聊天记录', onPress: () => { setMoreOpen(false); setSearchOpen(true); } },
              { label: '导出聊天记录', onPress: () => void handleExport() },
              { label: '清空聊天记录', danger: true, onPress: handleClear },
            ]}
            onClose={() => setMoreOpen(false)}
          />
        ) : null}

        {toast ? (
          <View style={[styles.toast, { backgroundColor: theme.surface2, borderColor: theme.line }]}>
            <Text style={[type.meta, { color: theme.danger, flex: 1 }]} numberOfLines={2}>
              {toast.text}
            </Text>
            {toast.retryable ? (
              <Pressable onPress={retryFailed} hitSlop={8} accessibilityRole="button" accessibilityLabel="重试">
                <Text style={[type.meta, { color: theme.brand, fontWeight: '600' }]}>重试</Text>
              </Pressable>
            ) : null}
          </View>
        ) : null}
      </KeyboardAvoidingView>
    </Screen>
  );
}

const styles = StyleSheet.create({
  skeleton: { padding: space.lg, gap: space.sm },
  silenceBox: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: space.sm,
    marginHorizontal: space.xl,
    marginVertical: space.sm,
    padding: space.md,
    borderRadius: radius.md,
    borderWidth: StyleSheet.hairlineWidth,
  },
  toast: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: space.sm,
    marginHorizontal: space.lg,
    marginBottom: space.sm,
    padding: space.md,
    borderRadius: radius.md,
    borderWidth: StyleSheet.hairlineWidth,
  },
  confirmBackdrop: {
    flex: 1,
    alignItems: 'center',
    justifyContent: 'center',
    paddingHorizontal: space.xl,
    backgroundColor: 'rgba(0,0,0,0.28)',
  },
  confirmCard: {
    width: '100%',
    maxWidth: 320,
    padding: space.lg,
    borderRadius: radius.md,
    borderWidth: StyleSheet.hairlineWidth,
    gap: space.sm,
  },
  confirmActions: {
    flexDirection: 'row',
    justifyContent: 'flex-end',
    gap: space.sm,
    marginTop: space.sm,
  },
  confirmBtn: {
    minHeight: 44,
    paddingHorizontal: space.md,
    borderRadius: radius.input,
    borderWidth: StyleSheet.hairlineWidth,
    alignItems: 'center',
    justifyContent: 'center',
  },
});
