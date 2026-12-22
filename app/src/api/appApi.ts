/**
 * App BFF 的类型化调用封装。
 * 页面只用这里的函数，禁止在 feature 里拼 URL 字符串。
 */

import { getBaseUrl, request } from './client';
import { streamRequest, type StreamHandle } from './sse';
import type {
  AgentContinuationResponse,
  AppMessage,
  AppMoment,
  AppMomentComment,
  AppSettings,
  Bootstrap,
  CallSession,
  CallStreamEvent,
  CallTurnResult,
  CharacterDraft,
  CharacterSummary,
  DailyReport,
  GroupEventView,
  GroupSummary,
  InterviewDraft,
  InterviewResponse,
  InterviewTurn,
  KnowledgeHit,
  KnowledgeList,
  KnowledgeSource,
  MediaUploadResult,
  MemoryBankItem,
  MemoryBankList,
  PluginItem,
  PluginSettingsList,
  RelationWeb,
  ReplayEvent,
  StatusCenter,
  StickerItem,
  StyleProfile,
  TtsResult,
  UserProfile,
  WorldLife,
  WorldNow,
} from '../shared/contracts';

const V1 = '/api/app/v1';

// 兼容旧引用：页面此前从 appApi 直接 import 这些类型。
// 权威定义在 shared/contracts，这里只做再导出，避免两处写两份。
export type { AppMemory, AppMoment, AppMomentComment } from '../shared/contracts';

// ── 身份 ──────────────────────────────────────────────

export const getBootstrap = () => request<Bootstrap>(`${V1}/bootstrap`);

export const registerDevice = (payload: {
  device_id: string;
  platform: 'ios' | 'android' | 'web';
  push_token?: string;
  app_version?: string;
  model?: string;
}) => request<{ registered: boolean; server_time: number; device_count: number }>(`${V1}/devices`, {
  method: 'POST',
  body: payload,
});

export const unregisterDevice = (deviceId: string) =>
  request<{ registered: boolean }>(`${V1}/devices/${encodeURIComponent(deviceId)}`, { method: 'DELETE' });

export const getSettings = () => request<AppSettings>(`${V1}/me/settings`);

export const putSettings = (patch: Partial<AppSettings>) =>
  request<AppSettings>(`${V1}/me/settings`, { method: 'PUT', body: patch });

// ── 我的画像（账号级，P0-3）──────────────────────────

export const getProfile = () =>
  request<{ profile: UserProfile; empty: boolean }>(`${V1}/me/profile`);

export const putProfile = (patch: Partial<UserProfile>) =>
  request<{ profile: UserProfile; empty: boolean }>(`${V1}/me/profile`, {
    method: 'PUT',
    body: patch,
  });

/** 状态中心：情绪 / 亲密 / 记忆 / 主动消息（J05） */
export const getStatus = (cid: string) =>
  request<StatusCenter>(`${V1}/me/status`, { query: { cid } });

// ── 角色 ──────────────────────────────────────────────

export const listCharacters = () => request<CharacterSummary[]>(`${V1}/characters`);

export const getCharacter = (cid: string) =>
  request<CharacterSummary & { card?: Record<string, unknown>; now?: WorldNow | null }>(
    `${V1}/characters/${encodeURIComponent(cid)}`,
  );

export const activateCharacter = (cid: string) =>
  request<{ active_character_id: string }>(`${V1}/characters/${encodeURIComponent(cid)}/activate`, {
    method: 'POST',
  });

/** 新建角色（三模式共用出口，G07/G11） */
export const createCharacter = (draft: CharacterDraft) =>
  request<CharacterSummary & { created: boolean }>(`${V1}/characters`, {
    method: 'POST',
    body: draft,
  });

/** 导入角色卡（chara_card_v2 或扁平结构，G05） */
export const importCharacter = (card: Record<string, unknown>) =>
  request<CharacterSummary & { created: boolean }>(`${V1}/characters/import`, {
    method: 'POST',
    body: card,
  });

/** AI 对话生成人设：描述（可带多轮补充）→ 一份可编辑草稿，不落库 */
export const previewCharacter = (payload: {
  description: string;
  archetype?: string;
  history?: Array<{ role: 'user' | 'her'; text: string }>;
}) =>
  request<{ reply: string; draft: CharacterDraft }>(`${V1}/characters/preview`, {
    method: 'POST',
    body: payload,
    timeoutMs: 45000,
  });

/** 引路人对话访谈：多轮采集 → 服务端抽取可编辑草稿（不落库，1.7.0） */
export const postCharacterInterview = (payload: {
  character_id?: string;
  turns: InterviewTurn[];
  draft: InterviewDraft;
}) =>
  request<InterviewResponse>(`${V1}/characters/interview`, {
    method: 'POST',
    body: payload,
    timeoutMs: 45000,
  });

/** 聊天记录复刻：上传 JSON → 得到草稿 + 提炼出的风格（不落库，G04/G08） */
export const cloneUpload = (payload: {
  name?: string;
  messages: unknown[] | Record<string, unknown>;
}) =>
  request<{
    draft: CharacterDraft;
    style: Partial<StyleProfile>;
    distill: {
      message_count: number;
      avg_chars: number;
      max_chars: number;
      punctuation_rate: number;
      emoji_rate: number;
      particles: string[];
      catchphrases: string[];
      samples: string[];
    };
    saved: boolean;
  }>(`${V1}/clone/upload`, { method: 'POST', body: payload, timeoutMs: 20000 });

export const getCharacterStyle = (cid: string) =>
  request<{ character_id: string; style: StyleProfile; customized: boolean }>(
    `${V1}/characters/${encodeURIComponent(cid)}/style`,
  );

export const putCharacterStyle = (cid: string, patch: Partial<StyleProfile>) =>
  request<{ character_id: string; style: StyleProfile; customized: boolean }>(
    `${V1}/characters/${encodeURIComponent(cid)}/style`,
    { method: 'PUT', body: patch },
  );

export const deleteCharacter = (cid: string) =>
  request<{
    deleted: string;
    receipt: { threads?: number; meta?: number };
    active_character_id: string;
  }>(`${V1}/characters/${encodeURIComponent(cid)}`, { method: 'DELETE', timeoutMs: 20000 });

// ── 单聊 ──────────────────────────────────────────────

export const getThread = (cid: string, beforeId = 0, limit = 30) =>
  request<{ messages: AppMessage[]; next_before_id: number | null; session_id: string }>(
    `${V1}/chat/${encodeURIComponent(cid)}/thread`,
    { query: { before_id: beforeId || undefined, limit } },
  );

export const sendMessage = (
  cid: string,
  text: string,
  clientMsgId: string,
  opts: {
    messageType?: string;
    sessionId?: string;
    replyTo?: string;
    mediaId?: string;
    stickerId?: string;
    durationMs?: number;
  } = {},
) =>
  request<{ message_id: string; session_id: string; duplicate: boolean; bubbles: string[] }>(
    `${V1}/chat/${encodeURIComponent(cid)}/messages`,
    {
      method: 'POST',
      body: {
        client_msg_id: clientMsgId,
        text,
        message_type: opts.messageType ?? 'text',
        session_id: opts.sessionId ?? '',
        reply_to: opts.replyTo ?? '',
        media_id: opts.mediaId ?? '',
        sticker_id: opts.stickerId ?? '',
        duration_ms: opts.durationMs ?? 0,
      },
    },
  );

// ── 媒体（契约 08 §2）─────────────────────────────────

/** 上传媒体：图片 ≤5MiB / 语音 ≤5MiB / 视频 ≤12MiB / 文件 ≤12MiB（超限服务端 422） */
export const uploadMedia = (
  kind: 'image' | 'voice' | 'video' | 'file',
  dataBase64: string,
  mime: string,
  durationMs = 0,
  filename = '',
) =>
  request<MediaUploadResult>(`${V1}/media/upload`, {
    method: 'POST',
    body: { kind, mime, data_base64: dataBase64, duration_ms: durationMs, filename },
    timeoutMs: 45000,
  });

/** 内置表情包目录（顺序即面板顺序） */
export const getStickers = () => request<{ items: StickerItem[] }>(`${V1}/stickers`);

/** 媒体读取地址（图片 / 语音 / 视频共用，配合 authHeaders()） */
export const mediaUrl = (mediaId: string): string =>
  `${getBaseUrl()}${V1}/media/${encodeURIComponent(mediaId)}`;

export const streamPath = (cid: string) => `${V1}/chat/${encodeURIComponent(cid)}/stream`;

/** 撤回自己的消息（D09/D10）：服务端打墓碑，返回墓碑时刻 */
export const recallMessage = (cid: string, messageId: string) =>
  request<{ message_id: string; recalled_at: number; recalled_by: string }>(
    `${V1}/chat/${encodeURIComponent(cid)}/messages/${encodeURIComponent(messageId)}/recall`,
    { method: 'POST', body: {} },
  );

/** 清空这段对话的记忆（换一个新 session，历史仍可回看） */
export const resetThread = (cid: string) =>
  request<{ thread_id: string; session_id: string; reset: boolean }>(
    `${V1}/chat/${encodeURIComponent(cid)}/reset`,
    { method: 'POST' },
  );

// ── 群聊 ──────────────────────────────────────────────

export const listGroups = () => request<{ groups: GroupSummary[] }>(`${V1}/groups`);

export const createGroup = (name: string, memberIds: string[]) =>
  request<GroupSummary>(`${V1}/groups`, { method: 'POST', body: { name, member_ids: memberIds } });

export const getTranscript = (roomId: string, beforeId = '', limit = 50) =>
  request<{ events: GroupEventView[]; next_before_id: string | null }>(
    `${V1}/groups/${encodeURIComponent(roomId)}/transcript`,
    { query: { before_id: beforeId || undefined, limit } },
  );

export const groupStreamPath = (roomId: string) => `${V1}/groups/${encodeURIComponent(roomId)}/messages`;
export const groupResumePath = (roomId: string) => `${V1}/groups/${encodeURIComponent(roomId)}/stream`;
export const groupSimulatePath = (roomId: string) => `${V1}/groups/${encodeURIComponent(roomId)}/simulate`;

/** 撤回自己发的一条群消息：服务端清正文、留墓碑 */
export const recallGroupMessage = (roomId: string, messageId: string) =>
  request<{ message_id: string; room_id: string; recalled_at: number }>(
    `${V1}/groups/${encodeURIComponent(roomId)}/messages/${encodeURIComponent(messageId)}/recall`,
    { method: 'POST', body: {} },
  );

// ── 世界 ──────────────────────────────────────────────

export const getNow = (cid: string) => request<WorldNow>(`${V1}/world/${encodeURIComponent(cid)}/now`);
export const getLife = (cid: string) => request<WorldLife>(`${V1}/world/${encodeURIComponent(cid)}/life`);
export const getRelations = (cid: string) => request<RelationWeb>(`${V1}/world/${encodeURIComponent(cid)}/relations`);
export const getDaily = (cid: string, day?: string) =>
  request<DailyReport>(`${V1}/world/${encodeURIComponent(cid)}/daily`, { query: { day } });
export const settleWorld = (cid: string) =>
  request<{ settled: number; events: ReplayEvent[] }>(`${V1}/world/${encodeURIComponent(cid)}/settle`, {
    method: 'POST',
  });

// ── 她的日常（朋友圈，P0-4）──────────────────────────

export const getMoments = (cid = '', limit = 6, beforeTs = 0) =>
  request<{ items: AppMoment[]; next_before_ts?: number | null }>(`${V1}/moments`, {
    query: { cid: cid || undefined, limit, before_ts: beforeTs || undefined },
  });

export const createMoment = (payload: {
  text: string;
  image_key?: string;
  place?: string;
  mood?: string;
  character_id?: string;
}) => request<AppMoment>(`${V1}/moments`, { method: 'POST', body: payload });

export const deleteMoment = (momentId: string) =>
  request<{ deleted: boolean; moment_id: string }>(
    `${V1}/moments/${encodeURIComponent(momentId)}`,
    { method: 'DELETE' },
  );

export const likeMoment = (momentId: string, on: boolean) =>
  request<{ moment_id: string; likes: number; liked: boolean }>(
    `${V1}/moments/${encodeURIComponent(momentId)}/like`,
    { method: 'POST', body: { on } },
  );

export const getMomentComments = (momentId: string, limit = 50) =>
  request<{ items: AppMomentComment[] }>(
    `${V1}/moments/${encodeURIComponent(momentId)}/comments`,
    { query: { limit } },
  );

export const addMomentComment = (momentId: string, text: string, replyTo = '') =>
  request<AppMomentComment>(`${V1}/moments/${encodeURIComponent(momentId)}/comments`, {
    method: 'POST',
    body: { text, reply_to: replyTo },
  });

/** 让她回一条评论（F08：带人设与这条动态的上下文，不是模板） */
export const aiReplyMoment = (momentId: string, text: string, replyTo = '') =>
  request<{ comment: AppMomentComment; bubbles: string[] }>(
    `${V1}/moments/${encodeURIComponent(momentId)}/reply`,
    { method: 'POST', body: { text, reply_to: replyTo }, timeoutMs: 45000 },
  );

// ── 记忆（她记得的，C06）─────────────────────────────

/** 按角色汇总记忆（2.0.0）：条数为过滤后的真实角色级计数，服务端不把用户级总数冒充角色级。 */
export interface MemorySummaryPayload {
  character_id: string;
  total: number;
  counts: { facts: number; episodes: number };
  by_category: Record<string, number>;
  recent: Array<{ id: string; kind: string; text: string; category: string; created_at: string }>;
}

export const getMemorySummary = (cid = '') =>
  request<MemorySummaryPayload>(`${V1}/memories/summary`, { query: { cid: cid || undefined } });

export const getMemories = (cid = '', limit = 20, offset = 0, category = '') =>
  request<{ items: import('../shared/contracts').AppMemory[]; total: number }>(`${V1}/memories`, {
    query: { cid: cid || undefined, limit, offset: offset || undefined, category: category || undefined },
  });

export const patchMemory = (
  memoryId: string,
  patch: { fact?: string; category?: string; confidence?: number },
) =>
  request<{ updated: boolean; id: string }>(`${V1}/memories/${encodeURIComponent(memoryId)}`, {
    method: 'PATCH',
    body: patch,
  });

export const deleteMemory = (memoryId: string) =>
  request<{ deleted: boolean; id: string }>(`${V1}/memories/${encodeURIComponent(memoryId)}`, {
    method: 'DELETE',
  });

// ── 能力层 ────────────────────────────────────────────

export interface AppModule {
  id: string;
  name: string;
  description: string;
  icon?: string;
  permissions?: string[];
  execute?: 'client' | 'server' | string;
  server_action?: string;
  engine?: string;
  runtime?: 'server' | 'client' | string;
  server_executable?: boolean;
}

export interface ModuleRunResult {
  action_id: string;
  status: 'ok' | 'failed' | string;
  result: string;
  written_message_id?: string | null;
}

export const getModules = () =>
  request<{ items: AppModule[]; capabilities?: Array<Record<string, unknown>> }>(`${V1}/modules`);

export const runModule = (
  actionId: string,
  payload: { module_id: string; character_id: string; arg?: string; label?: string },
) =>
  request<ModuleRunResult>(`${V1}/modules/actions/${encodeURIComponent(actionId)}/run`, {
    method: 'POST',
    body: payload,
    timeoutMs: 30000,
  });

// ── 语音 / 通话 ───────────────────────────────────────

export const listVoices = () =>
  request<{ voices: Array<{ id: string; name: string; gender: string; preview_url?: string }> }>(
    `${V1}/voice/voices`,
  );

export const tts = (cid: string, text: string, emotion = '') =>
  request<TtsResult>(`${V1}/voice/tts`, { method: 'POST', body: { character_id: cid, text, emotion } });

export const startCall = (cid: string, mode: 'audio' | 'video') =>
  request<CallSession>(`${V1}/calls`, { method: 'POST', body: { character_id: cid, mode } });

export const callTurn = (
  callId: string,
  args: { text?: string; mediaId?: string; durationMs?: number; turnIndex: number },
) =>
  request<CallTurnResult>(`${V1}/calls/${encodeURIComponent(callId)}/turn`, {
    method: 'POST',
    body: {
      text: args.text ?? '',
      media_id: args.mediaId ?? '',
      duration_ms: args.durationMs ?? 0,
      turn_index: args.turnIndex,
    },
    // 兼容同步接口（旧客户端/回放兜底）；1.6.0 起通话页走 callTurnStream 低延迟 SSE
    timeoutMs: 120000,
  });

/**
 * 通话轮次 SSE 流：transcript → segment×N → done / error。
 * 与 callTurn 同一后端端点族；流可随时 abort（挂断 / 打断）。
 */
export const callTurnStream = (
  callId: string,
  args: { text?: string; mediaId?: string; durationMs?: number; turnIndex: number },
  onEvent: (ev: CallStreamEvent) => void,
  onError?: (err: Error) => void,
): StreamHandle =>
  streamRequest({
    path: `${V1}/calls/${encodeURIComponent(callId)}/turn/stream`,
    body: {
      text: args.text ?? '',
      media_id: args.mediaId ?? '',
      duration_ms: args.durationMs ?? 0,
      turn_index: args.turnIndex,
    },
    onEvent: (event) => onEvent(event as CallStreamEvent),
    onError,
  });

export const endCall = (callId: string) =>
  request<{ ended: boolean }>(`${V1}/calls/${encodeURIComponent(callId)}/end`, { method: 'POST' });

// ── 1.7.0 设置：插件与能力 / 记忆库 / 知识库 ────────────────────────────

/** GET /settings/plugins：按 category 分组的能力插件清单 */
export const getPlugins = () => request<PluginSettingsList>(`${V1}/settings/plugins`);

/** PATCH /settings/plugins/{id}：开关或保存配置；成功返回更新后的条目 */
export const patchPlugin = (
  pluginId: string,
  patch: { enabled?: boolean; config?: Record<string, unknown> },
) =>
  request<{ item: PluginItem }>(`${V1}/settings/plugins/${encodeURIComponent(pluginId)}`, {
    method: 'PATCH',
    body: patch,
  });

/** GET /memories：记忆库（事实 / 情景），q 走服务端检索，category 服务端过滤 */
export const getMemoryBank = (params: {
  kind?: 'all' | 'fact' | 'episode';
  q?: string;
  category?: string;
  limit?: number;
  offset?: number;
}) =>
  request<MemoryBankList>(`${V1}/memories`, {
    query: {
      kind: params.kind ?? 'all',
      q: params.q || undefined,
      category: params.category || undefined,
      limit: params.limit ?? 50,
      offset: params.offset || undefined,
    },
  });

/** PATCH /memories/{id}：改正文 / 分类 / 置信度（记忆库页；与旧 C06 patchMemory 并存） */
export const patchMemoryEntry = (
  memoryId: string,
  patch: { text?: string; category?: string; confidence?: number },
) =>
  request<{ updated: boolean; id: string }>(`${V1}/memories/${encodeURIComponent(memoryId)}`, {
    method: 'PATCH',
    body: patch,
  });

/** DELETE /memories/{id}：删一条记忆（记忆库页） */
export const deleteMemoryEntry = (memoryId: string) =>
  request<{ deleted: boolean; id: string }>(`${V1}/memories/${encodeURIComponent(memoryId)}`, {
    method: 'DELETE',
  });

/** DELETE /memories：清空全部记忆 */
export const clearMemories = () => request<{ deleted: number }>(`${V1}/memories`, { method: 'DELETE' });

/** GET /knowledge：当前角色已入库的知识来源与块数 */
export const getKnowledge = (characterId: string) =>
  request<KnowledgeList>(`${V1}/knowledge`, { query: { character_id: characterId } });

/** POST /knowledge/documents：粘贴文本入库 */
export const postKnowledgeDocument = (payload: {
  character_id: string;
  title: string;
  content: string;
}) =>
  request<{ ok: boolean; source: KnowledgeSource; total_chunks: number }>(`${V1}/knowledge/documents`, {
    method: 'POST',
    body: payload,
    timeoutMs: 45000,
  });

/** POST /knowledge/crawl：网址抓取入库 */
export const crawlKnowledge = (payload: { character_id: string; url: string }) =>
  request<{ ok: boolean; source: KnowledgeSource; total_chunks: number }>(`${V1}/knowledge/crawl`, {
    method: 'POST',
    body: payload,
    timeoutMs: 60000,
  });

/** DELETE /knowledge/sources/{source_id}：删一个知识来源 */
export const deleteKnowledgeSource = (sourceId: string, characterId: string) =>
  request<{ deleted: boolean; total_chunks: number }>(
    `${V1}/knowledge/sources/${encodeURIComponent(sourceId)}`,
    { method: 'DELETE', query: { character_id: characterId } },
  );

/** POST /knowledge/search：检索测试，返回命中片段 / 来源 / 分数 */
export const searchKnowledge = (payload: { character_id: string; query: string; top_k?: number }) =>
  request<{ hits: KnowledgeHit[] }>(`${V1}/knowledge/search`, { method: 'POST', body: payload });

// ── 敏感确认 / 客户端工具（2.0.0）──────────────────────────

/** 回传敏感操作确认结果；响应可能继续要求客户端工具或下一个确认框 */
export const confirmAgentAction = (confirmId: string, allow: boolean) =>
  request<AgentContinuationResponse>(`${V1}/agent/confirm`, {
    method: 'POST',
    body: { confirm_id: confirmId, allow },
  });

/** 回传客户端工具执行结果；响应可能继续 needs_client / needs_confirm / ok / denied / expired */
export const submitAgentClientResult = (
  id: string,
  ok: boolean,
  result: unknown,
  error?: string | null,
) =>
  request<AgentContinuationResponse>(`${V1}/agent/client-result`, {
    method: 'POST',
    body: { id, ok, result, error: error ?? null },
  });

// ── 设备感知（2.0.0）：手机状态采集，只上报摘要，不上传屏幕内容 / 密码 ──

/** 三项独立采集开关；false 对应项不采集、不上报 */
export interface DeviceConsent {
  battery: boolean;
  location: boolean;
  usage: boolean;
}

export interface DeviceBatteryInfo {
  level: number;
  charging: boolean;
  temperature_c?: number | null;
}

export interface DeviceLocationInfo {
  lat?: number | null;
  lon?: number | null;
  city?: string | null;
}

export interface DeviceUsageApp {
  package: string;
  label?: string | null;
  minutes: number;
  launches: number;
}

export interface DeviceUsageSummary {
  window_minutes: number;
  top_apps: DeviceUsageApp[];
  total_minutes: number;
}

/** POST /device/context 上报体；未授权 / 关闭的项对应字段为 null */
export interface DeviceContextPayload {
  device_id: string;
  platform: 'ios' | 'android' | 'web';
  consent: DeviceConsent;
  battery: DeviceBatteryInfo | null;
  location: DeviceLocationInfo | null;
  usage: DeviceUsageSummary | null;
  screen_on?: boolean | null;
  network?: string | null;
  collected_at: number;
}

/** PUT /device/preferences：保存本机三项采集开关 */
export const putDevicePreferences = (deviceId: string, consent: DeviceConsent) =>
  request<{ ok: boolean; consent: DeviceConsent }>(`${V1}/device/preferences`, {
    method: 'PUT',
    body: { device_id: deviceId, consent },
  });

/** GET /device/preferences：读取本机已存的采集开关 */
export const getDevicePreferences = (deviceId: string) =>
  request<{ consent: DeviceConsent }>(`${V1}/device/preferences`, { query: { device_id: deviceId } });

/** POST /device/context：上报最近一次手机状态摘要 */
export const postDeviceContext = (payload: DeviceContextPayload) =>
  request<{ ok: boolean }>(`${V1}/device/context`, { method: 'POST', body: payload });

/** GET /device/context：读取最近一次上报的状态摘要 */
export const getDeviceContext = (deviceId: string) =>
  request<DeviceContextPayload | null>(`${V1}/device/context`, { query: { device_id: deviceId } });

// 再导出类型，便于页面从 appApi 引用（权威定义仍在 shared/contracts）
export type {
  AgentContinuationResponse,
  KnowledgeSource,
  KnowledgeHit,
  PluginItem,
  MemoryBankItem,
} from '../shared/contracts';
