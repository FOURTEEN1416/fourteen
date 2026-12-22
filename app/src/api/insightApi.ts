/**
 * 洞察 / 记忆增强 / 知识库增强 类型化调用封装（1.8.0）。
 *
 * 端点契约与后端并行实现对齐；页面只用这里的函数，不在 feature 拼 URL。
 */

import { request } from './client';
import {
  adaptAchievements,
  adaptDiary,
  adaptDiaryDetail,
  adaptEmotionTrend,
  adaptPsychSnapshot,
  type BackendAchievement,
  type BackendDiaryEntry,
  type BackendPsychSnapshot,
  type BackendTrendResponse,
} from '../features/me/insightModel';

const V1 = '/api/app/v1';

// ── 洞察：情绪趋势 / 心理快照 / 成就 / 日记 ──────────────

/** 情绪趋势单点：按天聚合，value 为情绪向数值（-100..100）。 */
export interface EmotionTrendPoint {
  day: string;
  label: string;
  value: number;
  energy?: number;
}

/** GET /insights/emotion/trend 响应。 */
export interface EmotionTrend {
  trend: EmotionTrendPoint[];
  days: number;
}

/** 心理快照：一句话画像 + 特质条 + 强弱项。 */
export interface PsychSnapshot {
  summary: string;
  traits: Array<{ key: string; label: string; value: number }>;
  strengths: string[];
  concerns: string[];
  updated_at?: number;
}

/** 成就项。 */
export interface Achievement {
  id: string;
  title: string;
  description: string;
  icon?: string;
  unlocked_at: number;
  progress?: number;
  threshold?: number;
}

/** 日记条目。 */
export interface DiaryEntry {
  id: string;
  day: string;
  title: string;
  content: string;
  mood?: string;
  ts: number;
}

/** 日记分页：cursor 为空表示没有下一页。 */
export interface DiaryPage {
  entries: DiaryEntry[];
  cursor: string | null;
}

/**
 * 情绪趋势（days 1–30）。后端回 `{items:[{date,score,label}],days}`，
 * 这里适配为视图模型 `{trend,days}`（date→day、score 0..1 强度→value 0..100）。
 */
export async function getEmotionTrend(days = 7, cid?: string): Promise<EmotionTrend> {
  const raw = await request<BackendTrendResponse>(`${V1}/insights/emotion/trend`, {
    query: { days, cid: cid || undefined },
  });
  return adaptEmotionTrend(raw);
}

/** 心理快照（可选 cid 按角色隔离）。后端回 `{status,stability,snapshots,ocean{...},last_updated}`，无画像时返回 null。 */
export async function getPsychSnapshot(cid?: string): Promise<PsychSnapshot | null> {
  const raw = await request<BackendPsychSnapshot>(`${V1}/insights/psych/snapshot`, {
    query: { cid: cid || undefined },
  });
  return adaptPsychSnapshot(raw);
}

/** 成就墙。后端回 `{items:[{achievement_id,name,description,target,progress,unlocked_at}],...}`。
 *  `characterId` 为当前激活/可见角色 id；缺省由后端取 active_character_id，不在可见名单时回 ERR_CHARACTER。 */
export async function getAchievements(characterId?: string): Promise<{ achievements: Achievement[] }> {
  const raw = await request<{ items?: BackendAchievement[] }>(`${V1}/insights/achievements`, {
    query: { character_id: characterId || undefined },
  });
  return { achievements: adaptAchievements(raw) };
}

/** 日记分页列表。后端回 `{items:[{id,date,character_id,summary}],next_cursor}`。 */
export async function getDiary(limit = 20, cursor?: string, cid?: string): Promise<DiaryPage> {
  const raw = await request<{ items?: BackendDiaryEntry[]; next_cursor?: string | null }>(
    `${V1}/insights/diary`,
    { query: { limit, cursor: cursor || undefined, cid: cid || undefined } },
  );
  return adaptDiary(raw);
}

/** 单篇日记详情（GET /insights/diary/{entry_id}）；404 / 缺 item 返回 null，由屏内回退列表摘要。 */
export async function getDiaryDetail(entryId: string): Promise<DiaryEntry | null> {
  const raw = await request<{ item?: BackendDiaryEntry }>(
    `${V1}/insights/diary/${encodeURIComponent(entryId)}`,
  );
  return adaptDiaryDetail(raw);
}

// ── 知识库增强：角色切换 / 来源编辑 / 抓取任务 / 检索定位 ──

/** 可切换角色（知识索引隔离维度）。 */
export interface KnowledgeCharacter {
  id: string;
  name: string;
}

/** 检索命中块：带块序号与字符偏移，可展开原文。 */
export interface KnowledgeHitV2 {
  text: string;
  source: string;
  source_id: string;
  score: number;
  chunk_index: number;
  offset: number;
}

/** 来源分块原文。 */
export interface KnowledgeChunk {
  chunk_index: number;
  offset: number;
  text: string;
  source_id: string;
}

/** 抓取任务态：pending / running / done / failed / cancelled。 */
export interface KnowledgeTask {
  task_id: string;
  status: 'pending' | 'running' | 'done' | 'failed' | 'cancelled';
  message?: string;
  chunks?: number;
}

/** 可入库知识的角色清单。 */
export const listKnowledgeCharacters = () =>
  request<{ characters: KnowledgeCharacter[] }>(`${V1}/knowledge/characters`);

/** 编辑来源标题 / 正文（正文改动会重切块）。 */
export const updateKnowledgeSource = (
  sourceId: string,
  body: { title?: string; content?: string },
) =>
  request<{ source_id: string; title: string; content: string; total_chunks: number }>(
    `${V1}/knowledge/sources/${encodeURIComponent(sourceId)}`,
    { method: 'PUT', body },
  );

/** 提交网址抓取，返回任务 id；进度轮询 getKnowledgeTask。 */
export const submitKnowledgeCrawl = (payload: { character_id: string; url: string }) =>
  request<{ task_id: string }>(`${V1}/knowledge/crawl`, {
    method: 'POST',
    body: payload,
    timeoutMs: 30000,
  });

/** 查询抓取任务进度。 */
export const getKnowledgeTask = (taskId: string) =>
  request<KnowledgeTask>(`${V1}/knowledge/tasks/${encodeURIComponent(taskId)}`);

/** 取消抓取任务。 */
export const cancelKnowledgeTask = (taskId: string) =>
  request<KnowledgeTask>(`${V1}/knowledge/tasks/${encodeURIComponent(taskId)}/cancel`, {
    method: 'POST',
  });

/** 检索测试：命中带 chunk_index / offset 定位。 */
export const searchKnowledgeV2 = (payload: {
  character_id: string;
  query: string;
  top_k?: number;
}) => request<{ hits: KnowledgeHitV2[] }>(`${V1}/knowledge/search`, { method: 'POST', body: payload });

/** 来源分块原文分页（检索命中展开用）。 */
export const getKnowledgeSourceChunks = (
  sourceId: string,
  offset = 0,
  limit = 20,
) =>
  request<{ chunks: KnowledgeChunk[]; total: number }>(
    `${V1}/knowledge/sources/${encodeURIComponent(sourceId)}/chunks`,
    { query: { offset, limit } },
  );

// ── 记忆增强：收藏 / 转发 / 按角色筛选 / 按角色清空 ──────

/** 记忆条目（收藏态 + 角色归属）。 */
export interface MemoryEntryV2 {
  id: string;
  kind: 'fact' | 'episode';
  text: string;
  category: string;
  confidence: number;
  created_at: number;
  source?: string;
  editable?: boolean;
  favorite: boolean;
  character_id?: string;
  /** 手动关联的角色 id（后端列表当前不回读，由屏内会话态维护；见 routes_memories.py:393-401）。 */
  scope_character_ids?: string[];
}

/** 记忆列表：favorite / character_id 服务端过滤。 */
export const getMemoriesV2 = (params: {
  favorite?: boolean;
  characterId?: string;
  q?: string;
  limit?: number;
  offset?: number;
}) =>
  request<{ items: MemoryEntryV2[]; total: number }>(`${V1}/memories`, {
    query: {
      favorite: params.favorite || undefined,
      character_id: params.characterId || undefined,
      q: params.q || undefined,
      limit: params.limit ?? 50,
      offset: params.offset || undefined,
    },
  });

/** 收藏一条记忆。 */
export const favoriteMemory = (memoryId: string) =>
  request<{ favorite: boolean }>(`${V1}/memories/${encodeURIComponent(memoryId)}/favorite`, {
    method: 'POST',
  });

/** 取消收藏。 */
export const unfavoriteMemory = (memoryId: string) =>
  request<{ favorite: false }>(`${V1}/memories/${encodeURIComponent(memoryId)}/favorite`, {
    method: 'DELETE',
  });

/**
 * 转发到单聊 / 群：target_kind = chat | group（后端 ForwardBody 只认这两个值；
 * 屏上的「角色」要经 insightModel.memoryForwardKind 映射成 chat）。
 */
export const forwardMemory = (
  memoryId: string,
  body: { target_kind: 'chat' | 'group'; target_id: string },
) =>
  request<{ message_id: string; target_kind: 'chat' | 'group'; target_id: string }>(
    `${V1}/memories/${encodeURIComponent(memoryId)}/forward`,
    { method: 'POST', body },
  );

/** 把一条记忆手动关联到某角色（POST /memories/{id}/scope，body `{character_id}`）。 */
export const addMemoryScope = (memoryId: string, characterId: string) =>
  request<{ id: string; character_id: string }>(
    `${V1}/memories/${encodeURIComponent(memoryId)}/scope`,
    { method: 'POST', body: { character_id: characterId } },
  );

/** 解除记忆与某角色的关联（DELETE /memories/{id}/scope?character_id=…）。 */
export const removeMemoryScope = (memoryId: string, characterId: string) =>
  request<{ id: string; character_id: string; unbound: boolean }>(
    `${V1}/memories/${encodeURIComponent(memoryId)}/scope`,
    { method: 'DELETE', query: { character_id: characterId } },
  );

/** 按角色清空记忆（不带 character_id 时清空当前用户全部记忆）。 */
export const clearMemoriesByCharacter = (characterId?: string) =>
  request<{ deleted: number }>(`${V1}/memories`, {
    method: 'DELETE',
    query: { character_id: characterId || undefined },
  });
