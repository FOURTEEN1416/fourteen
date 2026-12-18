/**
 * 世界域类型化调用封装（1.8.0）：剧情线编辑器 / 世界书 / 关系编辑。
 *
 * 页面只用这里的函数，禁止在 feature 里拼 URL 字符串；
 * 端点契约与后端并行实现对齐，字段名保持 snake_case 原样。
 */

import { request } from './client';

const V1 = '/api/app/v1';

// ── 剧情线 ──────────────────────────────────────────────

/** 章节：一条剧情阶段，挂若干节点。 */
export interface StorylineChapter {
  id: string;
  title: string;
  stage: string;
  order: number;
  summary?: string;
}

/** 节点：章节内的一个情节节点，挂若干走向分支。 */
export interface StorylineNode {
  id: string;
  chapter_id: string;
  title: string;
  detail?: string;
  tone?: string;
  order: number;
}

/** 走向：节点下的可选分支 / 结局出口。 */
export interface StorylineBranch {
  id: string;
  node_id: string;
  label: string;
  condition?: string;
  next_node_id?: string;
  order: number;
}

/** 剧情线整棵树（章节 → 节点 → 走向）。 */
export interface StorylineDetail {
  enabled: boolean;
  chapters: StorylineChapter[];
  nodes: StorylineNode[];
  branches: StorylineBranch[];
}

/** 检测问题项：级别 + 代码 + 人话描述，可定位到章节 / 节点。 */
export interface StorylineIssue {
  level: 'info' | 'warning' | 'error';
  code: string;
  message: string;
  chapter_id?: string;
  node_id?: string;
}

/** POST /storyline/{cid}/detect 结果。 */
export interface StorylineDetectResult {
  has_storyline: boolean;
  confidence: number;
  matched_patterns: string[];
  issues: StorylineIssue[];
  suggested: unknown | null;
}

/** 读取剧情线整棵树。 */
export const getStoryline = (cid: string) =>
  request<StorylineDetail>(`${V1}/storyline/${encodeURIComponent(cid)}`);

/** 新建章节。 */
export const createStorylineChapter = (
  cid: string,
  body: { title: string; stage: string; order: number; summary?: string },
) =>
  request<StorylineChapter>(`${V1}/storyline/${encodeURIComponent(cid)}/chapters`, {
    method: 'POST',
    body,
  });

/** 编辑章节。 */
export const updateStorylineChapter = (
  cid: string,
  chapterId: string,
  body: Partial<{ title: string; stage: string; order: number; summary: string }>,
) =>
  request<StorylineChapter>(
    `${V1}/storyline/${encodeURIComponent(cid)}/chapters/${encodeURIComponent(chapterId)}`,
    { method: 'PUT', body },
  );

/** 删除章节（连带其节点与走向）。 */
export const deleteStorylineChapter = (cid: string, chapterId: string) =>
  request<{ deleted: boolean; id: string }>(
    `${V1}/storyline/${encodeURIComponent(cid)}/chapters/${encodeURIComponent(chapterId)}`,
    { method: 'DELETE' },
  );

/** 新建节点。 */
export const createStorylineNode = (
  cid: string,
  body: { chapter_id: string; title: string; detail?: string; tone?: string; order: number },
) =>
  request<StorylineNode>(`${V1}/storyline/${encodeURIComponent(cid)}/nodes`, {
    method: 'POST',
    body,
  });

/** 编辑节点。 */
export const updateStorylineNode = (
  cid: string,
  nodeId: string,
  body: Partial<{ chapter_id: string; title: string; detail: string; tone: string; order: number }>,
) =>
  request<StorylineNode>(
    `${V1}/storyline/${encodeURIComponent(cid)}/nodes/${encodeURIComponent(nodeId)}`,
    { method: 'PUT', body },
  );

/** 删除节点（连带其走向）。 */
export const deleteStorylineNode = (cid: string, nodeId: string) =>
  request<{ deleted: boolean; id: string }>(
    `${V1}/storyline/${encodeURIComponent(cid)}/nodes/${encodeURIComponent(nodeId)}`,
    { method: 'DELETE' },
  );

/** 新建走向分支。 */
export const createStorylineBranch = (
  cid: string,
  body: { node_id: string; label: string; condition?: string; next_node_id?: string; order: number },
) =>
  request<StorylineBranch>(`${V1}/storyline/${encodeURIComponent(cid)}/branches`, {
    method: 'POST',
    body,
  });

/** 编辑走向分支。 */
export const updateStorylineBranch = (
  cid: string,
  branchId: string,
  body: Partial<{ node_id: string; label: string; condition: string; next_node_id: string; order: number }>,
) =>
  request<StorylineBranch>(
    `${V1}/storyline/${encodeURIComponent(cid)}/branches/${encodeURIComponent(branchId)}`,
    { method: 'PUT', body },
  );

/** 删除走向分支。 */
export const deleteStorylineBranch = (cid: string, branchId: string) =>
  request<{ deleted: boolean; id: string }>(
    `${V1}/storyline/${encodeURIComponent(cid)}/branches/${encodeURIComponent(branchId)}`,
    { method: 'DELETE' },
  );

/** 检测剧情线：返回问题列表与匹配模式。 */
export const detectStoryline = (cid: string) =>
  request<StorylineDetectResult>(`${V1}/storyline/${encodeURIComponent(cid)}/detect`, {
    method: 'POST',
  });

// ── 世界书 ──────────────────────────────────────────────

/** 世界书条目：设定项，检索命中时按 keys 挂钩。 */
export interface WorldBibleEntry {
  id: string;
  title: string;
  content: string;
  keys: string[];
  priority: number;
  updated_at?: number;
}

/** 读取世界书全部条目。 */
export const getWorldBibleEntries = (cid: string) =>
  request<{ entries: WorldBibleEntry[] }>(`${V1}/world/${encodeURIComponent(cid)}/bible/entries`);

/** 新建世界书条目。 */
export const createWorldBibleEntry = (
  cid: string,
  body: { title: string; content: string; keys: string[]; priority: number },
) =>
  request<WorldBibleEntry>(`${V1}/world/${encodeURIComponent(cid)}/bible/entries`, {
    method: 'POST',
    body,
  });

/** 编辑世界书条目。 */
export const updateWorldBibleEntry = (
  cid: string,
  entryId: string,
  body: Partial<{ title: string; content: string; keys: string[]; priority: number }>,
) =>
  request<WorldBibleEntry>(
    `${V1}/world/${encodeURIComponent(cid)}/bible/entries/${encodeURIComponent(entryId)}`,
    { method: 'PUT', body },
  );

/** 删除世界书条目。 */
export const deleteWorldBibleEntry = (cid: string, entryId: string) =>
  request<{ deleted: boolean; id: string }>(
    `${V1}/world/${encodeURIComponent(cid)}/bible/entries/${encodeURIComponent(entryId)}`,
    { method: 'DELETE' },
  );

// ── 关系编辑 ──────────────────────────────────────────────

/** PUT /relationship/{cid} 请求体：描述与标签均可局部更新。 */
export interface RelationshipEditBody {
  description?: string;
  tags?: string[];
}

/** 保存关系描述 / 标签，回读更新后的关系快照。 */
export const updateRelationship = (cid: string, body: RelationshipEditBody) =>
  request<{ character_id: string; description?: string; tags: string[] }>(
    `${V1}/relationship/${encodeURIComponent(cid)}`,
    { method: 'PUT', body },
  );
