/**
 * 服务端 DTO 的 TS 镜像（冻结）。
 * 权威定义：api/app_v1/contracts.py + docs/app/contracts/02-app-v1-rest.md
 * 这里只放类型，不放逻辑；字段名与后端 JSON 一一对应（snake_case 保持原样）。
 */

export type ISODay = string;

export interface ApiUser {
  id: number;
  username: string;
  display_name: string;
  avatar_url?: string;
  role?: string;
}

export interface AppEnvelope {
  detail: string;
  error_code: string;
  retryable: boolean;
  retry_after_sec: number;
}

export interface LoginResponse {
  access_token: string;
  refresh_token: string;
  token_type: string;
  user: ApiUser;
  needs_consent: boolean;
  agreement_version: string;
  initial_character?: Record<string, unknown> | null;
}

export interface LastMessage {
  text: string;
  ts: number;
  sender?: string;
}

export interface CharacterSummary {
  id: string;
  name: string;
  avatar_url: string;
  relationship: string;
  tagline: string;
  chapter: string;
  active: boolean;
  current_character_id?: string;
  chat_ready?: boolean;
  /** 已建立可聊会话（区别于 active=当前选中） */
  activated?: boolean;
  unread: number;
  last_message: LastMessage | null;
  /** 资料页封面（生活照 key，见 CharacterPhotoKey） */
  cover_key?: CharacterPhotoKey | null;
  /** 当前生活照 key（presentance 用） */
  photo_key?: CharacterPhotoKey | null;
  /** 内置底座角色（不可删除）；自定义角色为 false */
  builtin?: boolean;
}

/** 角色素材 key（与 app/assets/characters/<cid>/<key>.jpg 一一对应） */
export type CharacterPhotoKey =
  | 'avatar'
  | 'portrait'
  | 'smile'
  | 'sleepy'
  | 'life-tomato'
  | 'life-desk'
  | 'life-dusk'
  | 'chat-bg';

export interface ConversationSummary {
  thread_id: string;
  kind: "direct" | "group" | "call";
  character_id: string;
  room_id?: string;
  title: string;
  avatar_url: string;
  unread: number;
  pinned: boolean;
  typing: boolean;
  last_message: LastMessage | null;
}

export interface GroupSummary {
  room_id: string;
  name: string;
  member_ids: string[];
  member_count: number;
  last_event_ts: number;
  unread: number;
  avatar_stack: string[];
  created_at: number;
}

export interface WorldTickItem {
  character_id: string;
  place: string;
  action: string;
  mood: number;
  energy: number;
}

export interface FeatureFlags {
  voice: boolean;
  group: boolean;
  push: boolean;
  calls: boolean;
  webrtc: boolean;
  /** 朋友圈库探针通过（A07：只认真实探针，不认 import 成功） */
  moments?: boolean;
  /** 能力模块表可读 */
  modules?: boolean;
  /** App 内可创建角色（P0-2） */
  create_character?: boolean;
}

/** 线程 ↔ session 绑定（P0-1/B02）：App 落本地，发送时带上 */
export interface ThreadSession {
  thread_id: string;
  kind: "direct" | "group" | "moment";
  target: string;
  character_id: string | null;
  room_id: string | null;
  session_id: string;
  gen?: number;
}

/** 账号级用户画像（P0-3）：主键是 user_id，不挂在 channel session 上 */
export interface UserProfile {
  self_intro: string;
  nickname: string;
  city: string;
  occupation: string;
  rhythm: string;
  preferences: string;
  boundaries: string;
  important_people: string;
  recent: string;
  updated_at: number;
}

export interface Bootstrap {
  server_time: number;
  user: ApiUser;
  needs_consent: boolean;
  agreement_version: string;
  active_character_id: string;
  characters: CharacterSummary[];
  conversations: ConversationSummary[];
  groups: GroupSummary[];
  world: { day: ISODay; characters: WorldTickItem[] } | null;
  features: FeatureFlags;
  /** 每个线程的 session_id（B02） */
  threads?: ThreadSession[];
  /** 账号级画像，冷启动一次拉齐（C01） */
  profile?: UserProfile;
  profile_filled?: boolean;
  unread: { total: number; by_thread: Record<string, number> };
}

export interface MessageSender {
  kind: "user" | "character" | "system";
  id: string;
  name: string;
  avatar_url: string;
}

export type MessageStatus = "pending" | "sent" | "streaming" | "failed";

/** 消息类型（契约 08 §1）；file 保留暂不支持 */
export type MessageType = "text" | "image" | "voice" | "sticker" | "video" | "file";

/** 语音媒体对象（done / 历史 AppMessage.voice） */
export interface VoiceMedia {
  media_id: string;
  mime: string;
  duration_ms: number;
}

/** 语音短段：一条长回复被切成多条短语音；实时段带 audio_base64，历史段只带 media_id */
export interface VoiceSegment {
  index: number;
  text: string;
  media_id: string;
  mime: string;
  duration_ms: number;
  audio_base64?: string;
}

/** 她的语音回复媒体（顶层字段兼容旧客户端；segments 为 1.6.0 多段短语音） */
export interface VoicePayload extends VoiceMedia {
  segments?: VoiceSegment[];
}

/** 表情包目录项（GET /api/app/v1/stickers） */
export interface StickerItem {
  id: string;
  label: string;
  emoji?: string;
  url?: string;
}

/** 媒体上传返回（POST /api/app/v1/media/upload） */
export interface MediaUploadResult {
  media_id: string;
  kind: "image" | "voice" | "video" | "file";
  mime: string;
  size: number;
  duration_ms: number;
  /** 文件名（kind=file 时回填，其余类型为空串） */
  filename?: string;
}

/** 回复附带的依据 / 来源条目（done.sources，气泡下方折叠小字） */
export interface SourceRef {
  title: string;
  url: string;
}

// ── 敏感确认 / 客户端工具（2.0.0）─────────────────────────

/** 待确认的敏感操作（tool_confirm 事件载荷 / confirm 响应内嵌结构） */
export interface AgentConfirmInfo {
  id: string;
  label: string;
  detail: string;
  tool?: string | null;
  kind?: string | null;
  expires_in?: number;
}

/** 需 App 本地执行的客户端工具调用（client_tool_call 事件 / client_call 响应内嵌结构） */
export interface AgentClientCall {
  id: string;
  name: string;
  args: Record<string, unknown>;
  label: string;
}

/** 本轮回复附带的文件（done 事件 / confirm·client-result 响应内嵌结构） */
export interface AgentFile {
  media_id: string;
  filename: string;
  mime: string;
  size: number;
  kind?: string;
}

/**
 * 确认 / 客户端工具回传后的续轮响应。
 * status：ok=放行并给回复；denied=用户拒绝；expired=确认已过期；
 * needs_client=还需执行下一个客户端工具；needs_confirm=还需弹下一个确认框。
 */
export interface AgentContinuationResponse {
  ok: boolean;
  status: "ok" | "denied" | "expired" | "needs_client" | "needs_confirm";
  reply?: string;
  text?: string;
  bubbles?: string[];
  message_id?: string;
  sources?: SourceRef[];
  files?: AgentFile[];
  client_call?: AgentClientCall;
  confirm?: AgentConfirmInfo;
}

/** 运行时状态（GET /chat/runtime-status）：如实暴露当前生效运行时，不假装 DSH 在跑。 */
export interface RuntimeStatus {
  active_runtime: 'native' | 'dsh';
  dsh_reachable: boolean;
  reason: string;
}

/** 引用块快照（引用一条消息时随气泡带下来，不依赖二次查询） */
export interface QuoteSnippet {
  message_id: string;
  text: string;
  sender: string;
}

export interface AppMessage {
  message_id: string;
  thread_id: string;
  client_msg_id: string | null;
  sender: MessageSender;
  text: string;
  ts: number;
  emotion_tag: string;
  reply_to: string | null;
  /** 引用快照；null = 不是引用回复 */
  reply_snippet?: QuoteSnippet | null;
  /** 撤回墓碑：>0 时 text 为空，渲染「你撤回了一条消息」 */
  recalled_at?: number;
  recalled_by?: "user" | "character" | "";
  status: MessageStatus;
  mentions: string[];
  visibility: "private" | "group";
  /** 消息类型；旧文本消息缺省 text（契约 08 §5） */
  message_type?: MessageType;
  /** 媒体 ID，指向 /media/{id} */
  media_id?: string | null;
  media_mime?: string;
  media_duration_ms?: number;
  /** 文件名（文件消息：docx/txt/md/pdf/csv） */
  media_filename?: string;
  /** 回复附带的依据 / 来源 */
  sources?: SourceRef[];
  /** 表情包 ID，取值见 /stickers 目录 */
  sticker_id?: string | null;
  /** 语音转写文本（与服务端落库 text 同值） */
  voice_text?: string;
  /** 服务端分好的气泡分段；缺省 / 空时前端按 text 换行拆分（兼容旧服务端） */
  bubbles?: string[];
  /** 她的语音回复；null = 本轮无语音 */
  voice?: VoicePayload | null;
}

// ── 世界 ──────────────────────────────────────────────

export interface PlaceView {
  id: string;
  name: string;
  kind: string;
}

export interface MoodView {
  value: number;
  label: string;
  reason_event_id: string | null;
}

export interface CauseView {
  event_id: string;
  text: string;
  cause: string;
  effect: string;
}

export interface ChapterView {
  id: string;
  title: string;
  stage: string;
}

export interface WorldNow {
  character_id: string;
  ts: number;
  day: ISODay;
  place: PlaceView;
  action: { id: string; text: string };
  mood: MoodView;
  energy: number;
  needs: Record<string, number>;
  cause: CauseView | null;
  next: { at: number; text: string } | null;
  chapter: ChapterView;
  updated_at: number;
}

export interface WorldLife {
  character_id: string;
  chapters: Array<{ id: string; title: string; stage: string; beats: Array<{ ts: number; text: string; event_id: string }> }>;
  today: Array<{ ts: number; text: string; event_id: string }>;
  tomorrow: Array<{ at: number; text: string }>;
}

export interface RelationEdgeView {
  from: string;
  to: string;
  close: number;
  tension: number;
  shared: number;
  last_event_id: string | null;
  last_ts: number;
  samples: Array<{ ts: number; text: string; event_id: string }>;
}

export interface RelationWeb {
  nodes: Array<{ id: string; name: string; avatar_url: string }>;
  edges: RelationEdgeView[];
}

export interface ReplayEvent {
  id: string;
  ts: number;
  day: ISODay;
  actors: string[];
  witnesses: string[];
  loc: string;
  action: string;
  cause: string;
  effect: string;
  salience: number;
  visibility: string;
  source: string;
  character_id?: string | null;
  room_id?: string | null;
}

export interface DailyReport {
  day: ISODay;
  character_id: string;
  headline: string;
  places: Array<{ id: string; name: string; minutes: number }>;
  people: Array<{ character_id: string; name: string; count: number }>;
  mood_curve: Array<{ ts: number; value: number }>;
  key_event_id: string | null;
}

// ── 群 / 语音 / 通话 ──────────────────────────────────

export interface GroupEventView {
  id: string;
  room_id: string;
  ts: number;
  sender_id: string;
  text: string;
  mentions: string[];
  reply_to: string | null;
  visibility: string;
  impulse: number | null;
  /** 撤回墓碑：非空即已撤回，text 已被清空 */
  recalled_at?: number | null;
}

export interface TtsSegment {
  index: number;
  text: string;
  audio_base64: string;
  mime: string;
  duration_ms: number;
}

export interface TtsResult {
  audio_base64: string;
  mime: string;
  duration_ms: number;
  engine: "mimo";
  voice_id: string;
  /** 多段朗读：逐段合成；缺省回退顶层单段 */
  segments?: TtsSegment[];
}

export interface CallSession {
  call_id: string;
  mode: "audio" | "video";
  transport: "sse-voice";
  webrtc: boolean;
  ice_servers: unknown[];
  expires_at: number;
  turn_limit: number;
}

export interface CallTurnResult {
  reply: string;
  /** 本轮用户语音转写文本（文字轮为原文） */
  transcript: string;
  /** 用户本轮上传媒体 ID；无媒体为 null */
  media_id: string | null;
  /** 用户本轮媒体时长毫秒；无媒体为 0 */
  media_duration_ms: number;
  audio_base64: string;
  mime: string;
  duration_ms: number;
  emotion: string;
  /** 本轮回复拆分的语音短段（SSE 段流兜底字段） */
  segments?: CallSegment[];
  /** 本轮各阶段耗时（毫秒） */
  timings?: CallTimings;
}

/** 通话回复语音短段（与聊天 VoiceSegment 同构，通话域独立命名） */
export interface CallSegment {
  index: number;
  text: string;
  media_id: string;
  mime: string;
  duration_ms: number;
  audio_base64?: string;
}

/** 通话轮次耗时探针：各段缺省为 undefined，前端不展示未测项 */
export interface CallTimings {
  asr_ms?: number;
  llm_first_token_ms?: number;
  tts_first_ms?: number;
  first_segment_ms?: number;
  total_ms?: number;
}

/** 通话 SSE 流事件：transcript（我的转写）→ segment（她的语音短段，按序播放）→ done / error */
export type CallStreamEvent =
  | {
      type: "transcript";
      text: string;
      media_id: string | null;
      media_duration_ms: number;
      timings?: CallTimings;
    }
  | {
      type: "segment";
      index: number;
      text: string;
      audio_base64: string;
      mime: string;
      duration_ms: number;
      media_id: string;
      timings?: CallTimings;
    }
  | {
      type: "done";
      reply: string;
      emotion: string;
      segments: CallSegment[];
      timings: CallTimings;
    }
  | { type: "error"; error_code: string; detail: string; retryable?: boolean };

export interface AppSettings {
  theme: "daylight" | "paper";
  font_scale: number;
  reduce_motion: boolean;
  notifications_enabled: boolean;
  language: "zh" | "en";
  /** 守护分支：off / guard = 未成年人守护模式开启，on / unguarded = 完整模式（默认） */
  roleplay_mode?: "on" | "off" | "guard" | "unguarded";
}

// ── 实时事件 ──────────────────────────────────────────

export type ChatStreamEvent =
  | {
      type: "ack";
      thread_id: string;
      message_id: string;
      client_msg_id: string;
      session_id: string;
      ts: number;
    }
  | { type: "typing"; state: boolean }
  /** 兼容位：服务端已不再逐字外发，前端不应依赖它渲染正文 */
  | { type: "token"; message_id: string; delta: string }
  | { type: "emotion"; message_id: string; emotion: { label: string; intensity: number } }
  /** 一条条「发过来」的气泡；delay_ms 用于逐条上屏的节奏 */
  | {
      type: "bubble";
      message_id: string;
      index: number;
      total: number;
      text: string;
      delay_ms: number;
      reply_to: string | null;
      reply_snippet: QuoteSnippet | null;
    }
  | {
      type: "done";
      message_id: string;
      session_id: string;
      text: string;
      bubbles: string[];
      ts: number;
      sticker_id?: string | null;
      voice?: VoicePayload | null;
      sources?: SourceRef[];
      files?: AgentFile[];
      /** 本轮挂起等确认 / 客户端回执；挂起轮无气泡 */
      pending?: boolean;
      /** 挂起轮携带的确认卡载荷（刷新 / 续跑恢复用） */
      pending_confirm?: AgentConfirmInfo;
    }
  /** 工具执行状态（极轻状态文案，仅在打字指示 / 气泡内展示；phase=done 文案消失） */
  | { type: "tool_status"; message_id?: string; phase: "start" | "done"; label: string }
  /** 敏感操作待确认：弹浅色轻量确认框，回传 confirm_id 与选择 */
  | {
      type: "tool_confirm";
      id: string;
      label: string;
      detail: string;
      tool?: string | null;
      expires_in?: number;
    }
  /** 需 App 本地执行的客户端工具；执行后把结果回传后端继续续轮 */
  | {
      type: "client_tool_call";
      id: string;
      name: string;
      args: Record<string, unknown>;
      label: string;
    }
  /** 表情包回复（契约 08 §4）：bubble 之后、done 之前可选下发 */
  | { type: "sticker"; message_id: string; sticker_id: string; label: string }
  /** 语音回复：可带 audio_base64 直放；否则按 media_id 走 /media/{id}；segments 为多段短语音 */
  | {
      type: "voice";
      message_id: string;
      media_id: string;
      mime: string;
      duration_ms: number;
      audio_base64?: string;
      segments?: VoiceSegment[];
    }
  | { type: "mirror"; of_message_id: string }
  | { type: "error"; error_code: string; detail: string; retryable: boolean };

export type GroupStreamEvent =
  | { type: "ack"; room_id: string; event_id: string; client_msg_id: string }
  | { type: "round_start"; round: number }
  | { type: "consider"; character_id: string; impulse: number; decided: "speak" | "decline" | "silent" }
  | { type: "speech_start"; event_id: string; character_id: string }
  | { type: "token"; event_id: string; character_id: string; delta: string }
  | { type: "speech_end"; event_id: string; character_id: string; text: string; ts: number; mentions: string[] }
  | { type: "round_end"; round: number; spoke: string[]; silent: string[]; declined: string[] }
  | { type: "silence"; rounds: number; reason: string }
  | { type: "done"; room_id: string; rounds: number; spoke_total: number }
  | { type: "sync"; events: GroupEventView[] }
  | { type: "error"; error_code: string; detail: string; retryable: boolean };

// ── v17 新增（docs/app/2026-12-14-并行契约冻结.md §2.2）──────────

/** GET /presence/{cid} */
export interface AppPresence {
  character_id: string;
  sentence: string;
  place: string;
  action: string;
  mood_word: string;
  energy_word: string;
  photo_key: CharacterPhotoKey | null;
  ts: number;
}

/** GET /relationship/{cid} */
export interface AppRelationship {
  character_id: string;
  days_together: number;
  message_count: number;
  first_chat_at: number | null;
  stage: string;
}

/** GET /memories?cid= */
export interface AppMemory {
  id: string;
  fact: string;
  category: "偏好" | "习惯" | "关系" | "经历" | "约定" | string;
  created_at: number;
  confidence: number;
  /** 用户可改（C06） */
  editable?: boolean;
  source?: string;
}

export interface AppMemoryList {
  items: AppMemory[];
  total?: number;
}

/** GET /moments?cid= */
export interface AppMoment {
  id: string;
  character_id: string;
  /** character = 她发的；user = 我发的 */
  author_kind?: "character" | "user";
  text: string;
  image_key: CharacterPhotoKey | null;
  image_url?: string | null;
  ts: number;
  likes: number;
  liked: boolean;
  place?: string;
  mood?: string;
  comment_count?: number;
  /** 点赞人名单（微信式「♡ A，B，C」展示；长度与 likes 对齐） */
  likers?: string[];
  /** 内联评论（列表接口一次下发，避免每行再拉一次） */
  comments?: AppMomentComment[];
}

export interface AppMomentList {
  items: AppMoment[];
  next_before_ts?: number | null;
}

export interface AppMomentComment {
  id: string;
  moment_id: string;
  author_kind: "user" | "character";
  author_name: string;
  text: string;
  reply_to: string;
  ts: number;
}

/** GET /me/status（状态中心） */
export interface StatusCenter {
  character_id: string;
  emotion: { label: string; sentence: string; energy: string } | null;
  intimacy: {
    days_together: number;
    message_count: number;
    first_chat_at: number | null;
    stage: string;
  } | null;
  memory: { total: number };
  profile_filled: boolean;
  profile_updated_at: number;
  proactive: { available: boolean; items: Array<Record<string, unknown>> };
  style: Partial<StyleProfile>;
  server_time: number;
}

/** 角色级语言风格（H01–H08） */
export interface StyleProfile {
  punctuation_rate: number;
  max_chars: number;
  max_bubbles: number;
  multi_max_chars: number;
  multi_max_bubbles: number;
  emoji_rate: number;
  particles: string[];
  address_terms: string[];
  reply_delay: number;
}

/** 角色草稿（三种创建方式共用，G01） */
export interface CharacterDraft {
  name: string;
  description: string;
  relationship: string;
  personality: string;
  speaking_style: string;
  anchors: string[];
  example_dialogues: string[];
  source: "ai-chat" | "wechat-clone" | "file-import";
  avatar_url: string;
}

/** 模块权限（闭集；phone_control 本轮只声明不实现） */
export type ModulePermission =
  | "notifications"
  | "linking"
  | "share"
  | "camera"
  | "microphone"
  | "phone_control";

/** GET /modules */
export interface AppModule {
  id: string;
  name: string;
  description: string;
  icon: string;
  permissions: ModulePermission[];
  instructions: Array<{ pattern: string; description: string }>;
  execute?: "client" | "server";
  server_action?: string;
  engine?: string;
  runtime?: "server" | "client";
  server_executable?: boolean;
}

export interface AppModuleList {
  items: AppModule[];
}

/** 客户端解析出的能力指令 */
export interface ActionTag {
  module_id: string;
  arg: string;
  label: string;
  raw: string;
  start: number;
  end: number;
  action_id: string;
}

/** 能力卡状态机 */
export type ActionCardState = "pending" | "running" | "ok" | "failed" | "cancelled" | "denied";

/** GET /portal/config */
export interface PortalConfig {
  server_name: string;
  min_app_version: string;
  latest_app_version: string;
  force_update: boolean;
  notice: string;
  server_time: number;
  features: {
    voice: boolean;
    group: boolean;
    moments: boolean;
    modules: boolean;
    calls: boolean;
    push: boolean;
  };
}

/** 连接诊断结果（真实测量，不编造） */
export interface ConnectionReport {
  base_url: string;
  reachable: boolean;
  latency_ms: number | null;
  server_time: number | null;
  server_name: string | null;
  version_ok: boolean | null;
  checked_at: number;
  error_code?: string;
}

// ── 1.7.0 设置三域：插件 / 记忆库 / 知识库 ─────────────────────────────

/** 插件配置 schema 字段（轻量镜像；type 决定渲染控件） */
export interface PluginConfigSchemaField {
  key: string;
  label?: string;
  type: 'text' | 'boolean' | 'number' | 'select' | string;
  placeholder?: string;
  options?: Array<{ value: string; label: string }>;
  min?: number;
  max?: number;
  default?: unknown;
  help?: string;
}

export interface PluginConfigSchema {
  fields?: PluginConfigSchemaField[];
}

/** GET /settings/plugins 条目 */
export interface PluginItem {
  id: string;
  name: string;
  description: string;
  icon?: string;
  category: string;
  enabled: boolean;
  configurable: boolean;
  config: Record<string, unknown>;
  config_schema?: PluginConfigSchema;
  /** 执行侧：server=云端执行，client=本机执行；缺省按 engine / server_executable 兜底。 */
  runtime?: 'server' | 'client' | string;
  server_executable?: boolean;
  engine?: string;
}

export interface PluginSettingsList {
  items: PluginItem[];
  updated_at?: number;
}

/** GET /memories 条目（事实 / 情景） */
export interface MemoryBankItem {
  id: string;
  kind: 'fact' | 'episode';
  text: string;
  fact?: string;
  category: string;
  confidence: number;
  created_at: number;
  source?: string;
  editable?: boolean;
}

export interface MemoryBankList {
  items: MemoryBankItem[];
  total: number;
  counts: { facts: number; episodes: number };
}

/** GET /knowledge 来源条目 */
export interface KnowledgeSource {
  source_id: string;
  source: string;
  kind: string;
  title: string;
  url?: string;
  count: number;
  preview?: string;
}

export interface KnowledgeList {
  character_id: string;
  total_chunks: number;
  sources: KnowledgeSource[];
}

/** POST /knowledge/search 命中片段 */
export interface KnowledgeHit {
  text: string;
  source: string;
  source_id: string;
  score: number;
}

// ── 1.7.0 引路人对话访谈（POST /characters/interview）────────────────────

/** 访谈草稿：对话采集的角色设定，服务端返回为准合并；不落库 */
export interface InterviewDraft {
  name: string;
  relationship: string;
  description: string;
  personality: string;
  speaking_style: string;
  catchphrases: string[];
  boundaries: string[];
  world: string;
}

/** 访谈对话轮次：guide = 引路人，user = 我 */
export interface InterviewTurn {
  role: 'guide' | 'user';
  text: string;
}

/** 访谈响应：回复 + 合并后草稿 + 是否信息够了 + 缺项 + 总结 */
export interface InterviewResponse {
  reply: string;
  draft: InterviewDraft;
  ready: boolean;
  missing: string[];
  summary: string | null;
}
