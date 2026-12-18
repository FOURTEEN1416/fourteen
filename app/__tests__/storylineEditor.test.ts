/**
 * 剧情线编辑器纯模型测试（1.8.0）。
 *
 * 覆盖：章节 / 节点 / 走向的增删改状态归约（删上级连带清理下级）、
 * 检测问题的排序与人话渲染。不触网、不依赖 RN 组件。
 */

import {
  applyBranchAdd,
  applyBranchDelete,
  applyChapterAdd,
  applyChapterDelete,
  applyChapterUpdate,
  applyNodeAdd,
  applyNodeDelete,
  emptyStoryline,
  issueLineText,
  orderIssues,
} from '../src/features/world/storylineModel';
import type {
  StorylineBranch,
  StorylineChapter,
  StorylineIssue,
  StorylineNode,
} from '../src/api/worldApi';

const chapter: StorylineChapter = { id: 'c1', title: '初识', stage: '初遇', order: 0, summary: '' };
const node: StorylineNode = { id: 'n1', chapter_id: 'c1', title: '第一次见面', detail: '', tone: '', order: 0 };
const branch: StorylineBranch = { id: 'b1', node_id: 'n1', label: '留下', condition: '', next_node_id: '', order: 0 };

function buildTree() {
  let s = emptyStoryline();
  s = applyChapterAdd(s, chapter);
  s = applyNodeAdd(s, node);
  s = applyBranchAdd(s, branch);
  return s;
}

describe('剧情线树归约', () => {
  it('新增章节 / 节点 / 走向都进入树', () => {
    const s = buildTree();
    expect(s.chapters.map((c) => c.id)).toEqual(['c1']);
    expect(s.nodes.map((n) => n.id)).toEqual(['n1']);
    expect(s.branches.map((b) => b.id)).toEqual(['b1']);
  });

  it('编辑章节标题与阶段（不可变更新，旧对象不动）', () => {
    const prev = buildTree();
    const next = applyChapterUpdate(prev, 'c1', { title: '重逢', stage: '熟悉' });
    expect(next.chapters[0].title).toBe('重逢');
    expect(next.chapters[0].stage).toBe('熟悉');
    expect(prev.chapters[0].title).toBe('初识');
    expect(next.nodes).toHaveLength(1);
    expect(next.branches).toHaveLength(1);
  });

  it('删章节连带删除其节点与走向', () => {
    const s = applyChapterDelete(buildTree(), 'c1');
    expect(s.chapters).toHaveLength(0);
    expect(s.nodes).toHaveLength(0);
    expect(s.branches).toHaveLength(0);
  });

  it('删节点连带删除其走向，章节保留', () => {
    const s = applyNodeDelete(buildTree(), 'n1');
    expect(s.chapters).toHaveLength(1);
    expect(s.nodes).toHaveLength(0);
    expect(s.branches).toHaveLength(0);
  });

  it('删走向只移除自身', () => {
    const s = applyBranchDelete(buildTree(), 'b1');
    expect(s.branches).toHaveLength(0);
    expect(s.chapters).toHaveLength(1);
    expect(s.nodes).toHaveLength(1);
  });
});

describe('检测问题渲染', () => {
  const issues: StorylineIssue[] = [
    { level: 'info', code: 'I1', message: '可以补充结局出口' },
    { level: 'error', code: 'E1', message: '存在悬空走向' },
    { level: 'warning', code: 'W1', message: '节点缺少语气' },
  ];

  it('按 错误 → 提醒 → 提示 排序', () => {
    const ordered = orderIssues(issues);
    expect(ordered.map((i) => i.code)).toEqual(['E1', 'W1', 'I1']);
  });

  it('人话行带级别标签，缺描述回退代码', () => {
    expect(issueLineText(issues[1])).toBe('【问题】存在悬空走向');
    expect(issueLineText(issues[0])).toBe('【提示】可以补充结局出口');
    expect(issueLineText({ level: 'warning', code: 'W9', message: '' })).toBe('【提醒】W9');
  });
});
