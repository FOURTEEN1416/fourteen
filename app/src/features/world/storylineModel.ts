/**
 * 剧情线树纯模型（可单测）：章节 / 节点 / 走向的归约与问题排序。
 *
 * 不放网络与 UI 状态；screen 拿到接口数据后用这里的函数维护本地树，
 * 删除章节 / 节点时连带清理下级走向，避免残留悬空引用。
 */

import type {
  StorylineBranch,
  StorylineChapter,
  StorylineDetail,
  StorylineIssue,
  StorylineNode,
} from '../../api/worldApi';

/** 空树兜底：接口缺字段时给稳定空结构，UI 不读 undefined。 */
export function emptyStoryline(): StorylineDetail {
  return { enabled: false, chapters: [], nodes: [], branches: [] };
}

/** 章节按 order 升序，order 相同按 id 稳定排序。 */
export function sortChapters(chapters: StorylineChapter[]): StorylineChapter[] {
  return [...chapters].sort((a, b) => a.order - b.order || a.id.localeCompare(b.id));
}

/** 章节下的节点（按 order 升序）。 */
export function nodesOfChapter(detail: StorylineDetail, chapterId: string): StorylineNode[] {
  return detail.nodes
    .filter((n) => n.chapter_id === chapterId)
    .sort((a, b) => a.order - b.order || a.id.localeCompare(b.id));
}

/** 节点下的走向分支（按 order 升序）。 */
export function branchesOfNode(detail: StorylineDetail, nodeId: string): StorylineBranch[] {
  return detail.branches
    .filter((b) => b.node_id === nodeId)
    .sort((a, b) => a.order - b.order || a.id.localeCompare(b.id));
}

/** 新增章节：追加到 chapters，返回新树（不可变更新）。 */
export function applyChapterAdd(
  detail: StorylineDetail,
  chapter: StorylineChapter,
): StorylineDetail {
  return { ...detail, chapters: [...detail.chapters, chapter] };
}

/** 局部更新章节标题 / 阶段 / 顺序 / 摘要。 */
export function applyChapterUpdate(
  detail: StorylineDetail,
  chapterId: string,
  patch: Partial<Omit<StorylineChapter, 'id'>>,
): StorylineDetail {
  return {
    ...detail,
    chapters: detail.chapters.map((c) => (c.id === chapterId ? { ...c, ...patch } : c)),
  };
}

/** 删除章节：连带清理该章节下全部节点及其走向分支。 */
export function applyChapterDelete(detail: StorylineDetail, chapterId: string): StorylineDetail {
  const nodeIds = new Set(
    detail.nodes.filter((n) => n.chapter_id === chapterId).map((n) => n.id),
  );
  return {
    ...detail,
    chapters: detail.chapters.filter((c) => c.id !== chapterId),
    nodes: detail.nodes.filter((n) => n.chapter_id !== chapterId),
    branches: detail.branches.filter((b) => !nodeIds.has(b.node_id)),
  };
}

/** 新增节点。 */
export function applyNodeAdd(detail: StorylineDetail, node: StorylineNode): StorylineDetail {
  return { ...detail, nodes: [...detail.nodes, node] };
}

/** 局部更新节点。 */
export function applyNodeUpdate(
  detail: StorylineDetail,
  nodeId: string,
  patch: Partial<Omit<StorylineNode, 'id'>>,
): StorylineDetail {
  return {
    ...detail,
    nodes: detail.nodes.map((n) => (n.id === nodeId ? { ...n, ...patch } : n)),
  };
}

/** 删除节点：连带清理其走向分支。 */
export function applyNodeDelete(detail: StorylineDetail, nodeId: string): StorylineDetail {
  return {
    ...detail,
    nodes: detail.nodes.filter((n) => n.id !== nodeId),
    branches: detail.branches.filter((b) => b.node_id !== nodeId),
  };
}

/** 新增走向分支。 */
export function applyBranchAdd(detail: StorylineDetail, branch: StorylineBranch): StorylineDetail {
  return { ...detail, branches: [...detail.branches, branch] };
}

/** 局部更新走向分支。 */
export function applyBranchUpdate(
  detail: StorylineDetail,
  branchId: string,
  patch: Partial<Omit<StorylineBranch, 'id'>>,
): StorylineDetail {
  return {
    ...detail,
    branches: detail.branches.map((b) => (b.id === branchId ? { ...b, ...patch } : b)),
  };
}

/** 删除走向分支。 */
export function applyBranchDelete(detail: StorylineDetail, branchId: string): StorylineDetail {
  return {
    ...detail,
    branches: detail.branches.filter((b) => b.id !== branchId),
  };
}

// ── 检测问题 ──────────────────────────────────────────────

const LEVEL_RANK: Record<StorylineIssue['level'], number> = {
  error: 0,
  warning: 1,
  info: 2,
};

/** 问题排序：错误 → 警告 → 提示；同级按代码稳定排序。 */
export function orderIssues(issues: StorylineIssue[]): StorylineIssue[] {
  return [...issues].sort(
    (a, b) => LEVEL_RANK[a.level] - LEVEL_RANK[b.level] || a.code.localeCompare(b.code),
  );
}

const LEVEL_LABEL: Record<StorylineIssue['level'], string> = {
  error: '问题',
  warning: '提醒',
  info: '提示',
};

/** 问题一行人话：级别标签 + 描述；缺描述兜底代码。 */
export function issueLineText(issue: StorylineIssue): string {
  const label = LEVEL_LABEL[issue.level] ?? '提示';
  const message = (issue.message || issue.code || '').trim();
  return `【${label}】${message}`;
}
