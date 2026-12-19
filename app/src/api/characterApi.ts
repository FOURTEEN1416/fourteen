/**
 * 角色人设 / 音色 / 资产域的 BFF 调用封装（1.8.0，P0-3 / P1-1 / P1-9）。
 *
 * 类型在本文件自有，不改 appApi.ts / shared/contracts.ts；
 * 页面只调这里的函数，禁止在 feature 里拼 URL。
 * 路径前缀与 appApi 同一族：`/api/app/v1`。
 * 字段口径以真实 BFF 路由为准（routes_characters / routes_voice / routes_assets_v18）。
 */

import type { AppMessage } from '../shared/contracts';
import { mediaUrl } from './appApi';
import { request } from './client';

const V1 = '/api/app/v1';

// ── 类型 ──────────────────────────────────────────────

/**
 * 人设投影（GET /persona）。
 * 注意：`personality` 是字典（键值来自角色卡），`example_dialogs` 是示例对话列表；
 * App 表单把字典折叠成文本，提交时再按创建链路口径写回 `{ 性格: 文本 }`。
 */
export interface PersonaPayload {
  name: string;
  description: string;
  personality: Record<string, unknown>;
  system_prompt: string;
  anchors: string[];
  example_dialogs: string[];
  speaking_style: Record<string, unknown>;
}

/** PUT /persona 请求体（局部更新，未传字段保留原值）。 */
export interface PersonaPatchBody {
  description?: string;
  personality?: Record<string, unknown>;
  system_prompt?: string;
  anchors?: string[];
  example_dialogs?: string[];
  speaking_style?: Record<string, unknown>;
}

/**
 * GET /persona-card 回包（扁平结构，routes_characters.py:1057-1072 `_chara_card_to_persona_data`）：
 * name / description / personality(str|dict) / scenario / first_mes / mes_example /
 * creator_notes / tags / spec / spec_version。
 */
export interface PersonaCardPayload {
  name?: string;
  description?: string;
  personality?: string | Record<string, unknown>;
  scenario?: string;
  first_mes?: string;
  mes_example?: string;
  creator_notes?: string;
  tags?: string[];
  spec?: string;
  spec_version?: string;
  [key: string]: unknown;
}

/**
 * PUT /persona-card 提交体里的 `card`（CharaCardV2 嵌套结构，models.py:60-63）：
 * `{ spec, spec_version, data: { CharacterData 字段 } }`；data 内只回填表单映射到的字段，
 * 其余由后端模型默认值补齐。
 */
export interface PersonaCardSubmit {
  spec: string;
  spec_version: string;
  data: {
    name: string;
    description: string;
    personality: string;
    scenario: string;
    first_mes: string;
    mes_example: string;
    creator_notes: string;
    tags: string[];
  };
}

/** PATCH /profile 请求体（基础字段局部更新）。 */
export interface ProfilePatch {
  name?: string;
  relationship?: string;
  description?: string;
  personality?: Record<string, unknown>;
  relation_tags?: string[];
}

/** PATCH /profile 回包：最新角色摘要 + 完整卡。 */
export type ProfilePatchResult = Record<string, unknown> & { card?: Record<string, unknown> };

/** 预设模板（GET /character-templates）。 */
export interface CharacterTemplate {
  id: string;
  name: string;
  description?: string;
  tags?: string[];
  preview_url?: string;
  [key: string]: unknown;
}

/** 音色目录条目（GET /voices）。 */
export interface VoiceItem {
  id: string;
  name: string;
  gender: string;
  preview_url?: string | null;
  kind?: string;
}

/** 音色试听合成结果（POST /voices/{id}/preview）。 */
export interface VoicePreviewResult {
  media_id: string;
  url: string;
  duration_ms: number;
  voice_id?: string;
  mime?: string;
  audio_base64?: string;
}

/** 当前角色音色绑定（GET/PUT/DELETE 回包；GET 未落地时降级为未绑定）。 */
export interface VoiceBinding {
  voice_id: string | null;
  voice_name?: string;
  engine?: string;
  character_id?: string;
  bound?: boolean;
  [key: string]: unknown;
}

/** 聊天历史消息（配对语料用；只取会话内真实字段）。 */
export interface ThreadMessage {
  message_id: string;
  senderKind: 'user' | 'character' | 'system';
  text: string;
  ts: number;
  recalledAt?: number;
}

/** 训练状态（GET /characters/{cid}/training）。 */
export interface TrainingStatus {
  available: boolean;
  description: string;
  steps: string[];
  state: Record<string, unknown>;
}

/** 角色卡导出结果（GET /characters/{cid}/card/export）：JSON 直出 card；PNG 走 data_base64。 */
export interface CardExportResult {
  format: 'json' | 'png';
  filename: string;
  mime: string;
  size?: number;
  card?: Record<string, unknown>;
  data_base64?: string;
}

/** 克隆 / 数据集请求体（对话列表；空对话后端 422 拒绝）。 */
export interface CloneDatasetBody {
  conversations: Array<Record<string, unknown>>;
  name?: string;
}

// ── 人设（P0-3）──────────────────────────────────────

/** GET /characters/{cid}/persona */
export const getPersona = (cid: string): Promise<PersonaPayload> =>
  request<PersonaPayload>(`${V1}/characters/${encodeURIComponent(cid)}/persona`);

/** PUT /characters/{cid}/persona；回包以服务端为准，页面据此回读刷新。 */
export const putPersona = (cid: string, payload: PersonaPatchBody): Promise<PersonaPayload> =>
  request<PersonaPayload>(`${V1}/characters/${encodeURIComponent(cid)}/persona`, {
    method: 'PUT',
    body: payload,
  });

/** GET /characters/{cid}/persona-card */
export const getPersonaCard = (cid: string): Promise<PersonaCardPayload> =>
  request<PersonaCardPayload>(`${V1}/characters/${encodeURIComponent(cid)}/persona-card`);

/** PUT /characters/{cid}/persona-card；body 为 `{ card: CharaCardV2 }`（嵌套 data 结构）。 */
export const putPersonaCard = (
  cid: string,
  card: PersonaCardSubmit,
): Promise<{ status: string; character_id: string }> =>
  request<{ status: string; character_id: string }>(
    `${V1}/characters/${encodeURIComponent(cid)}/persona-card`,
    { method: 'PUT', body: { card } },
  );

/** PATCH /characters/{cid}/profile：名字 / 关系 / 描述 / 性格 / 关系标签。 */
export const patchProfile = (cid: string, patch: ProfilePatch): Promise<ProfilePatchResult> =>
  request<ProfilePatchResult>(`${V1}/characters/${encodeURIComponent(cid)}/profile`, {
    method: 'PATCH',
    body: patch,
  });

// ── 资产：导出 / 模板 / 克隆 / 训练（P1-9）────────────

/** GET /characters/{cid}/card/export：角色卡 JSON 或 PNG（base64）。 */
export const exportCharacterCard = (cid: string): Promise<CardExportResult> =>
  request<CardExportResult>(`${V1}/characters/${encodeURIComponent(cid)}/card/export`);

/** GET /character-templates：预设模板目录。 */
export const listTemplates = async (): Promise<{ items: CharacterTemplate[] }> => {
  const raw = await request<{ templates?: CharacterTemplate[]; items?: CharacterTemplate[] }>(
    `${V1}/character-templates`,
  );
  return { items: raw.templates ?? raw.items ?? [] };
};

/** POST /characters/from-template：按模板创建新角色。 */
export const createFromTemplate = (
  templateId: string,
  name?: string,
): Promise<{ id: string; name: string; status?: string }> => {
  const body = { template_id: templateId, name: name || undefined };
  return request<{ id?: string; character_id?: string; name?: string; status?: string }>(
    `${V1}/characters/from-template`,
    { method: 'POST', body },
  ).then((res) => ({
    id: String(res.character_id ?? res.id ?? ''),
    name: String(res.name ?? ''),
    status: res.status,
  }));
};

/** GET /chat/{cid}/thread：拉取该角色最近消息，供克隆 / 数据集配对语料。 */
export const fetchThread = async (cid: string, limit = 60): Promise<ThreadMessage[]> => {
  const res = await request<{ messages: AppMessage[] }>(
    `${V1}/chat/${encodeURIComponent(cid)}/thread`,
    { query: { limit } },
  );
  return (res.messages ?? []).map((m) => ({
    message_id: m.message_id,
    senderKind: m.sender?.kind ?? 'system',
    text: m.text ?? '',
    ts: m.ts ?? 0,
    recalledAt: m.recalled_at ?? undefined,
  }));
};

/** POST /characters/{cid}/voice-clone：聊天记录复刻（风格 / 声音克隆）。 */
export const cloneVoice = (
  cid: string,
  body: CloneDatasetBody,
): Promise<{ person_id?: string; persisted?: boolean; sample_count?: number; message?: string }> =>
  request<{ person_id?: string; persisted?: boolean; sample_count?: number; message?: string }>(
    `${V1}/characters/${encodeURIComponent(cid)}/voice-clone`,
    { method: 'POST', body, timeoutMs: 45000 },
  );

/** GET /characters/{cid}/training：训练状态与管线可用性。 */
export const getTraining = (cid: string): Promise<TrainingStatus> =>
  request<TrainingStatus>(`${V1}/characters/${encodeURIComponent(cid)}/training`);

/** POST /characters/{cid}/training/datasets：登记风格训练数据集。 */
export const postTrainingDatasets = (
  cid: string,
  body: CloneDatasetBody,
): Promise<{ person_id?: string; persisted?: boolean; sample_count?: number; message?: string }> =>
  request<{ person_id?: string; persisted?: boolean; sample_count?: number; message?: string }>(
    `${V1}/characters/${encodeURIComponent(cid)}/training/datasets`,
    { method: 'POST', body, timeoutMs: 45000 },
  );

// ── 音色（P1-1）──────────────────────────────────────

/** GET /voices：音色目录。 */
export const listVoices = async (): Promise<{ items: VoiceItem[] }> => {
  const raw = await request<{ voices?: VoiceItem[]; items?: VoiceItem[] }>(`${V1}/voices`);
  return { items: raw.voices ?? raw.items ?? [] };
};

/** POST /voices/{id}/preview：合成一条试听。 */
export const previewVoice = (voiceId: string): Promise<VoicePreviewResult> =>
  request<VoicePreviewResult>(`${V1}/voices/${encodeURIComponent(voiceId)}/preview`, {
    method: 'POST',
    body: {},
  });

/** GET /characters/{cid}/voice：当前绑定音色；404/501 等未落地情况由调用方静默降级。 */
export const getVoiceBinding = (cid: string): Promise<VoiceBinding> =>
  request<VoiceBinding>(`${V1}/characters/${encodeURIComponent(cid)}/voice`);

/** PUT /characters/{cid}/voice：绑定音色。 */
export const bindVoice = (cid: string, voiceId: string): Promise<VoiceBinding> =>
  request<VoiceBinding>(`${V1}/characters/${encodeURIComponent(cid)}/voice`, {
    method: 'PUT',
    body: { voice_id: voiceId },
  });

/** DELETE /characters/{cid}/voice：解绑当前音色。 */
export const unbindVoice = (cid: string): Promise<{ unbound?: boolean; status?: string }> =>
  request<{ unbound?: boolean; status?: string }>(
    `${V1}/characters/${encodeURIComponent(cid)}/voice`,
    { method: 'DELETE' },
  );

/**
 * 解析试听播放地址：优先 media_id 走鉴权媒体地址（后端 url 是路径前缀），
 * 其次直链 url / 目录条目 preview_url，最后兜底 audio_base64 数据地址。
 */
export function resolvePreviewUrl(
  source: VoicePreviewResult | VoiceItem | null | undefined,
): string {
  if (!source) return '';
  const mediaId = String((source as VoicePreviewResult).media_id ?? '');
  if (mediaId) return mediaUrl(mediaId);
  const url = String(
    (source as VoicePreviewResult).url ?? (source as VoiceItem).preview_url ?? '',
  );
  if (url) return url;
  const audioBase64 = String((source as VoicePreviewResult).audio_base64 ?? '');
  if (audioBase64) {
    const mime = String((source as VoicePreviewResult).mime ?? 'audio/mpeg');
    return `data:${mime};base64,${audioBase64}`;
  }
  return '';
}
