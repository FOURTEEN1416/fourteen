/**
 * 剧情线编辑器（1.8.0，路径 /world/storyline）。
 *
 * 树结构：章节 → 节点 → 走向分支；支持新建 / 编辑 / 删除，删除向上级连带清理。
 * 「检测」调 POST /storyline/{cid}/detect，问题列表按 错误 → 提醒 → 提示 排序渲染。
 * 数据只读 worldApi；本地树用 storylineModel 的不可变归约维护，失败回读服务器。
 */

import React, { useCallback, useEffect, useState } from 'react';
import {
  ActivityIndicator,
  Alert,
  Modal,
  Pressable,
  ScrollView,
  StyleSheet,
  Text,
  TextInput,
  View,
} from 'react-native';
import { Ionicons } from '@expo/vector-icons';

import {
  createStorylineBranch,
  createStorylineChapter,
  createStorylineNode,
  deleteStorylineBranch,
  deleteStorylineChapter,
  deleteStorylineNode,
  detectStoryline,
  getStoryline,
  updateStorylineBranch,
  updateStorylineChapter,
  updateStorylineNode,
  type StorylineBranch,
  type StorylineChapter,
  type StorylineDetail,
  type StorylineDetectResult,
  type StorylineNode,
} from '../../api/worldApi';
import { AppBar, Card, EmptyState, ErrorState, Loading, Screen } from '../../components/ui';
import { useApp } from '../../store/appStore';
import { useTheme } from '../../theme/ThemeProvider';
import { radius, space } from '../../theme/tokens';

import {
  applyBranchAdd,
  applyBranchDelete,
  applyBranchUpdate,
  applyChapterAdd,
  applyChapterDelete,
  applyChapterUpdate,
  applyNodeAdd,
  applyNodeDelete,
  applyNodeUpdate,
  branchesOfNode,
  emptyStoryline,
  nodesOfChapter,
  orderIssues,
  sortChapters,
  issueLineText,
} from './storylineModel';

interface Props {
  cid?: string;
  onBack: () => void;
}

interface ChapterDraft {
  title: string;
  stage: string;
  order: string;
  summary: string;
}

interface NodeDraft {
  chapterId: string;
  title: string;
  detail: string;
  tone: string;
  order: string;
}

interface BranchDraft {
  nodeId: string;
  label: string;
  condition: string;
  nextNodeId: string;
  order: string;
}

const emptyChapterDraft = (order: number): ChapterDraft => ({
  title: '',
  stage: '',
  order: String(order),
  summary: '',
});

const emptyNodeDraft = (chapterId: string, order: number): NodeDraft => ({
  chapterId,
  title: '',
  detail: '',
  tone: '',
  order: String(order),
});

const emptyBranchDraft = (nodeId: string, order: number): BranchDraft => ({
  nodeId,
  label: '',
  condition: '',
  nextNodeId: '',
  order: String(order),
});

export default function StorylineEditorScreen({ cid, onBack }: Props) {
  const { theme, type } = useTheme();
  const boot = useApp((s) => s.boot);
  const activeCid = cid || boot?.active_character_id || boot?.characters?.[0]?.id || '';

  const [detail, setDetail] = useState<StorylineDetail>(emptyStoryline);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [detecting, setDetecting] = useState(false);
  const [detect, setDetect] = useState<StorylineDetectResult | null>(null);

  const [chapterModal, setChapterModal] = useState<{ id: string | null; draft: ChapterDraft } | null>(null);
  const [nodeModal, setNodeModal] = useState<{ id: string | null; draft: NodeDraft } | null>(null);
  const [branchModal, setBranchModal] = useState<{ id: string | null; draft: BranchDraft } | null>(null);

  const load = useCallback(async () => {
    if (!activeCid) return;
    setLoading(true);
    setError(null);
    try {
      const res = await getStoryline(activeCid);
      setDetail({
        enabled: Boolean(res.enabled),
        chapters: res.chapters ?? [],
        nodes: res.nodes ?? [],
        branches: res.branches ?? [],
      });
    } catch (err) {
      setError(err instanceof Error ? err.message : '读取剧情线时出错');
    } finally {
      setLoading(false);
    }
  }, [activeCid]);

  useEffect(() => {
    void load();
  }, [load]);

  const runDetect = useCallback(async () => {
    if (!activeCid || detecting) return;
    setDetecting(true);
    try {
      const res = await detectStoryline(activeCid);
      setDetect(res);
    } catch (err) {
      Alert.alert('检测失败', err instanceof Error ? err.message : '再试一次');
    } finally {
      setDetecting(false);
    }
  }, [activeCid, detecting]);

  // ── 章节 ──────────────────────────────────────────────

  const openChapter = (chapter: StorylineChapter | null) => {
    setChapterModal({
      id: chapter?.id ?? null,
      draft: chapter
        ? { title: chapter.title, stage: chapter.stage, order: String(chapter.order), summary: chapter.summary ?? '' }
        : emptyChapterDraft(detail.chapters.length),
    });
  };

  const saveChapter = async () => {
    if (!chapterModal || !activeCid) return;
    const { id, draft } = chapterModal;
    const title = draft.title.trim();
    if (!title) {
      Alert.alert('标题不能为空', '给这一章起个名字');
      return;
    }
    const order = Math.max(0, Number(draft.order) || 0);
    try {
      if (id) {
        const updated = await updateStorylineChapter(activeCid, id, {
          title,
          stage: draft.stage.trim(),
          order,
          summary: draft.summary.trim(),
        });
        setDetail((prev) => applyChapterUpdate(prev, id, updated));
      } else {
        const created = await createStorylineChapter(activeCid, {
          title,
          stage: draft.stage.trim(),
          order,
          summary: draft.summary.trim(),
        });
        setDetail((prev) => applyChapterAdd(prev, created));
      }
      setChapterModal(null);
    } catch (err) {
      Alert.alert('没保存上', err instanceof Error ? err.message : '再试一次');
    }
  };

  const confirmDeleteChapter = (chapter: StorylineChapter) => {
    Alert.alert('删除这一章', `「${chapter.title}」及其节点、走向会一并删掉，确定？`, [
      { text: '取消', style: 'cancel' },
      {
        text: '删除',
        style: 'destructive',
        onPress: async () => {
          if (!activeCid) return;
          try {
            await deleteStorylineChapter(activeCid, chapter.id);
            setDetail((prev) => applyChapterDelete(prev, chapter.id));
          } catch (err) {
            Alert.alert('没删掉', err instanceof Error ? err.message : '再试一次');
          }
        },
      },
    ]);
  };

  // ── 节点 ──────────────────────────────────────────────

  const openNode = (chapterId: string, node: StorylineNode | null) => {
    setNodeModal({
      id: node?.id ?? null,
      draft: node
        ? {
            chapterId: node.chapter_id,
            title: node.title,
            detail: node.detail ?? '',
            tone: node.tone ?? '',
            order: String(node.order),
          }
        : emptyNodeDraft(chapterId, nodesOfChapter(detail, chapterId).length),
    });
  };

  const saveNode = async () => {
    if (!nodeModal || !activeCid) return;
    const { id, draft } = nodeModal;
    const title = draft.title.trim();
    if (!draft.chapterId) {
      Alert.alert('先选章节', '节点要挂在某一章下面');
      return;
    }
    if (!title) {
      Alert.alert('标题不能为空', '给这个节点起个名字');
      return;
    }
    const order = Math.max(0, Number(draft.order) || 0);
    try {
      if (id) {
        const updated = await updateStorylineNode(activeCid, id, {
          chapter_id: draft.chapterId,
          title,
          detail: draft.detail.trim(),
          tone: draft.tone.trim(),
          order,
        });
        setDetail((prev) => applyNodeUpdate(prev, id, updated));
      } else {
        const created = await createStorylineNode(activeCid, {
          chapter_id: draft.chapterId,
          title,
          detail: draft.detail.trim(),
          tone: draft.tone.trim(),
          order,
        });
        setDetail((prev) => applyNodeAdd(prev, created));
      }
      setNodeModal(null);
    } catch (err) {
      Alert.alert('没保存上', err instanceof Error ? err.message : '再试一次');
    }
  };

  const confirmDeleteNode = (node: StorylineNode) => {
    Alert.alert('删除这个节点', `「${node.title}」及其走向会一并删掉，确定？`, [
      { text: '取消', style: 'cancel' },
      {
        text: '删除',
        style: 'destructive',
        onPress: async () => {
          if (!activeCid) return;
          try {
            await deleteStorylineNode(activeCid, node.id);
            setDetail((prev) => applyNodeDelete(prev, node.id));
          } catch (err) {
            Alert.alert('没删掉', err instanceof Error ? err.message : '再试一次');
          }
        },
      },
    ]);
  };

  // ── 走向 ──────────────────────────────────────────────

  const openBranch = (nodeId: string, branch: StorylineBranch | null) => {
    setBranchModal({
      id: branch?.id ?? null,
      draft: branch
        ? {
            nodeId: branch.node_id,
            label: branch.label,
            condition: branch.condition ?? '',
            nextNodeId: branch.next_node_id ?? '',
            order: String(branch.order),
          }
        : emptyBranchDraft(nodeId, branchesOfNode(detail, nodeId).length),
    });
  };

  const saveBranch = async () => {
    if (!branchModal || !activeCid) return;
    const { id, draft } = branchModal;
    const label = draft.label.trim();
    if (!draft.nodeId) {
      Alert.alert('先选节点', '走向要挂在某个节点下面');
      return;
    }
    if (!label) {
      Alert.alert('名称不能为空', '给这条走向起个名字');
      return;
    }
    const order = Math.max(0, Number(draft.order) || 0);
    try {
      if (id) {
        const updated = await updateStorylineBranch(activeCid, id, {
          node_id: draft.nodeId,
          label,
          condition: draft.condition.trim(),
          next_node_id: draft.nextNodeId || undefined,
          order,
        });
        setDetail((prev) => applyBranchUpdate(prev, id, updated));
      } else {
        const created = await createStorylineBranch(activeCid, {
          node_id: draft.nodeId,
          label,
          condition: draft.condition.trim(),
          next_node_id: draft.nextNodeId || undefined,
          order,
        });
        setDetail((prev) => applyBranchAdd(prev, created));
      }
      setBranchModal(null);
    } catch (err) {
      Alert.alert('没保存上', err instanceof Error ? err.message : '再试一次');
    }
  };

  const confirmDeleteBranch = (branch: StorylineBranch) => {
    Alert.alert('删除这条走向', `「${branch.label}」删掉后不可恢复，确定？`, [
      { text: '取消', style: 'cancel' },
      {
        text: '删除',
        style: 'destructive',
        onPress: async () => {
          if (!activeCid) return;
          try {
            await deleteStorylineBranch(activeCid, branch.id);
            setDetail((prev) => applyBranchDelete(prev, branch.id));
          } catch (err) {
            Alert.alert('没删掉', err instanceof Error ? err.message : '再试一次');
          }
        },
      },
    ]);
  };

  if (!activeCid) {
    return (
      <Screen padded={false}>
        <AppBar title="剧情线" onBack={onBack} />
        <EmptyState title="还没有她" description="去「角色」里带一个她回来，剧情线才会开始" />
      </Screen>
    );
  }

  const chapters = sortChapters(detail.chapters);
  const issues = detect ? orderIssues(detect.issues ?? []) : [];

  return (
    <Screen padded={false}>
      <AppBar
        title="剧情线"
        onBack={onBack}
        right={
          <Pressable onPress={() => void runDetect()} disabled={detecting} hitSlop={space.sm}>
            {detecting ? (
              <ActivityIndicator size="small" color={theme.accent} />
            ) : (
              <Text style={[type.meta, { color: theme.accent }]}>检测</Text>
            )}
          </Pressable>
        }
      />

      {loading ? (
        <Loading label="正在翻剧情线" />
      ) : error ? (
        <ErrorState message={error} onRetry={() => void load()} />
      ) : (
        <ScrollView contentContainerStyle={styles.body} showsVerticalScrollIndicator={false}>
          {/* 检测结果 */}
          {detect ? (
            <Card style={styles.detectCard}>
              <Text style={[type.body, { color: theme.text, fontWeight: '600' }]}>
                {detect.has_storyline
                  ? `检测到剧情线 · 置信度 ${Math.round((detect.confidence || 0) * 100)}%`
                  : '没检测到明显剧情线'}
              </Text>
              {(detect.matched_patterns ?? []).length > 0 ? (
                <View style={styles.patternRow}>
                  {(detect.matched_patterns ?? []).map((pattern) => (
                    <View key={pattern} style={[styles.patternChip, { borderColor: theme.line, backgroundColor: theme.surface2 }]}>
                      <Text style={[type.meta, { color: theme.text2 }]}>{pattern}</Text>
                    </View>
                  ))}
                </View>
              ) : null}
              {issues.length === 0 ? (
                <Text style={[type.meta, { color: theme.text3, marginTop: space.sm }]}>
                  没有发现结构问题
                </Text>
              ) : (
                issues.map((issue) => (
                  <View key={`${issue.code}-${issue.node_id ?? issue.chapter_id ?? ''}`} style={styles.issueRow}>
                    <View style={[styles.issueDot, { backgroundColor: issue.level === 'error' ? theme.danger : issue.level === 'warning' ? theme.warning : theme.accent }]} />
                    <Text style={[type.meta, { color: theme.text2, flex: 1 }]}>{issueLineText(issue)}</Text>
                  </View>
                ))
              )}
            </Card>
          ) : null}

          {/* 章节树 */}
          <Pressable onPress={() => openChapter(null)} style={styles.addChapter} accessibilityRole="button">
            <Ionicons name="add-circle-outline" size={18} color={theme.accent} />
            <Text style={[type.body, { color: theme.accent }]}>新建章节</Text>
          </Pressable>

          {chapters.length === 0 ? (
            <EmptyState title="剧情线还没排" description="先建一章，再往里面放节点和走向" />
          ) : (
            chapters.map((chapter) => {
              const nodes = nodesOfChapter(detail, chapter.id);
              return (
                <Card key={chapter.id} style={styles.chapterCard}>
                  <View style={styles.chapterHead}>
                    <View style={{ flex: 1 }}>
                      <Text style={[type.body, { color: theme.text, fontWeight: '600' }]} numberOfLines={1}>
                        {chapter.title}
                      </Text>
                      <View style={styles.chapterMeta}>
                        {chapter.stage ? (
                          <Text style={[type.meta, { color: theme.her }]}>{chapter.stage}</Text>
                        ) : null}
                        <Text style={[type.meta, { color: theme.text3 }]}>第 {chapter.order + 1} 章</Text>
                      </View>
                      {chapter.summary ? (
                        <Text style={[type.meta, { color: theme.text2, marginTop: space.xs }]} numberOfLines={2}>
                          {chapter.summary}
                        </Text>
                      ) : null}
                    </View>
                    <View style={styles.headActions}>
                      <Pressable onPress={() => openChapter(chapter)} hitSlop={space.xs} accessibilityRole="button">
                        <Ionicons name="create-outline" size={18} color={theme.text2} />
                      </Pressable>
                      <Pressable onPress={() => confirmDeleteChapter(chapter)} hitSlop={space.xs} accessibilityRole="button">
                        <Ionicons name="trash-outline" size={18} color={theme.danger} />
                      </Pressable>
                    </View>
                  </View>

                  {nodes.map((node) => {
                    const branches = branchesOfNode(detail, node.id);
                    return (
                      <View key={node.id} style={[styles.nodeBlock, { borderTopWidth: StyleSheet.hairlineWidth, borderTopColor: theme.line, paddingTop: space.md }]}>
                        <View style={styles.nodeRow}>
                          <View style={{ flex: 1 }}>
                            <Text style={[type.body, { color: theme.text, fontSize: 15 }]} numberOfLines={1}>
                              {node.title}
                            </Text>
                            {node.detail ? (
                              <Text style={[type.meta, { color: theme.text3, marginTop: 2 }]} numberOfLines={2}>
                                {node.detail}
                              </Text>
                            ) : null}
                            {node.tone ? (
                              <Text style={[type.meta, { color: theme.text3 }]}>语气：{node.tone}</Text>
                            ) : null}
                          </View>
                          <View style={styles.headActions}>
                            <Pressable onPress={() => openNode(chapter.id, node)} hitSlop={space.xs} accessibilityRole="button">
                              <Ionicons name="create-outline" size={17} color={theme.text2} />
                            </Pressable>
                            <Pressable onPress={() => confirmDeleteNode(node)} hitSlop={space.xs} accessibilityRole="button">
                              <Ionicons name="trash-outline" size={17} color={theme.danger} />
                            </Pressable>
                          </View>
                        </View>

                        {branches.map((branch) => (
                          <View key={branch.id} style={styles.branchRow}>
                            <View style={[styles.branchTag, { borderColor: theme.line, backgroundColor: theme.surface2 }]}>
                              <Text style={[type.meta, { color: theme.text2 }]}>{branch.label}</Text>
                            </View>
                            <View style={{ flex: 1 }}>
                              {branch.condition ? (
                                <Text style={[type.meta, { color: theme.text3 }]} numberOfLines={1}>
                                  条件：{branch.condition}
                                </Text>
                              ) : null}
                              {branch.next_node_id ? (
                                <Text style={[type.meta, { color: theme.text3 }]} numberOfLines={1}>
                                  走向：{nodeTitle(detail, branch.next_node_id)}
                                </Text>
                              ) : null}
                            </View>
                            <Pressable onPress={() => confirmDeleteBranch(branch)} hitSlop={space.xs} accessibilityRole="button">
                              <Ionicons name="close" size={16} color={theme.text3} />
                            </Pressable>
                          </View>
                        ))}

                        <Pressable onPress={() => openBranch(node.id, null)} style={styles.addBranch} accessibilityRole="button">
                          <Text style={[type.meta, { color: theme.accent }]}>＋ 走向</Text>
                        </Pressable>
                      </View>
                    );
                  })}

                  <Pressable onPress={() => openNode(chapter.id, null)} style={[styles.addNode, { borderTopWidth: StyleSheet.hairlineWidth, borderTopColor: theme.line }]} accessibilityRole="button">
                    <Text style={[type.meta, { color: theme.accent }]}>＋ 节点</Text>
                  </Pressable>
                </Card>
              );
            })
          )}
        </ScrollView>
      )}

      {/* 章节编辑弹层 */}
      <Modal visible={chapterModal !== null} animationType="fade" transparent onRequestClose={() => setChapterModal(null)}>
        <View style={[styles.modalBackdrop, { backgroundColor: theme.overlay }]}>
          <View style={[styles.modalCard, { backgroundColor: theme.surface, borderColor: theme.line }]}>
            <Text style={[type.body, { color: theme.text, fontWeight: '600' }]}>
              {chapterModal?.id ? '编辑章节' : '新建章节'}
            </Text>
            <TextInput
              value={chapterModal?.draft.title ?? ''}
              onChangeText={(t) => setChapterModal((m) => (m ? { ...m, draft: { ...m.draft, title: t } } : m))}
              placeholder="章节标题"
              placeholderTextColor={theme.text3}
              style={[styles.input, { color: theme.text, backgroundColor: theme.surface2, borderColor: theme.line }]}
            />
            <TextInput
              value={chapterModal?.draft.stage ?? ''}
              onChangeText={(t) => setChapterModal((m) => (m ? { ...m, draft: { ...m.draft, stage: t } } : m))}
              placeholder="阶段，如 初识 / 熟悉 / 亲近"
              placeholderTextColor={theme.text3}
              style={[styles.input, { color: theme.text, backgroundColor: theme.surface2, borderColor: theme.line }]}
            />
            <TextInput
              value={chapterModal?.draft.summary ?? ''}
              onChangeText={(t) => setChapterModal((m) => (m ? { ...m, draft: { ...m.draft, summary: t } } : m))}
              multiline
              placeholder="这一章讲什么（可选）"
              placeholderTextColor={theme.text3}
              style={[styles.inputMulti, { color: theme.text, backgroundColor: theme.surface2, borderColor: theme.line }]}
            />
            <View style={styles.modalActions}>
              <Pressable onPress={() => setChapterModal(null)} style={styles.modalBtn} accessibilityRole="button">
                <Text style={[type.meta, { color: theme.text2 }]}>取消</Text>
              </Pressable>
              <Pressable
                onPress={() => void saveChapter()}
                style={[styles.modalBtn, { borderColor: theme.accent, backgroundColor: theme.accentSoft }]}
                accessibilityRole="button"
              >
                <Text style={[type.body, { color: theme.text, fontWeight: '600' }]}>保存</Text>
              </Pressable>
            </View>
          </View>
        </View>
      </Modal>

      {/* 节点编辑弹层 */}
      <Modal visible={nodeModal !== null} animationType="fade" transparent onRequestClose={() => setNodeModal(null)}>
        <View style={[styles.modalBackdrop, { backgroundColor: theme.overlay }]}>
          <View style={[styles.modalCard, { backgroundColor: theme.surface, borderColor: theme.line }]}>
            <Text style={[type.body, { color: theme.text, fontWeight: '600' }]}>
              {nodeModal?.id ? '编辑节点' : '新建节点'}
            </Text>
            <ScrollView horizontal showsHorizontalScrollIndicator={false} style={styles.chipScroll}>
              {chapters.map((chapter) => (
                <Pressable
                  key={chapter.id}
                  onPress={() => setNodeModal((m) => (m ? { ...m, draft: { ...m.draft, chapterId: chapter.id } } : m))}
                  style={[
                    styles.chip,
                    {
                      borderColor: nodeModal?.draft.chapterId === chapter.id ? theme.accent : theme.line,
                      backgroundColor: nodeModal?.draft.chapterId === chapter.id ? theme.accentSoft : theme.surface2,
                    },
                  ]}
                  accessibilityRole="button"
                >
                  <Text style={[type.meta, { color: nodeModal?.draft.chapterId === chapter.id ? theme.accent : theme.text2 }]}>
                    {chapter.title}
                  </Text>
                </Pressable>
              ))}
            </ScrollView>
            <TextInput
              value={nodeModal?.draft.title ?? ''}
              onChangeText={(t) => setNodeModal((m) => (m ? { ...m, draft: { ...m.draft, title: t } } : m))}
              placeholder="节点标题"
              placeholderTextColor={theme.text3}
              style={[styles.input, { color: theme.text, backgroundColor: theme.surface2, borderColor: theme.line }]}
            />
            <TextInput
              value={nodeModal?.draft.tone ?? ''}
              onChangeText={(t) => setNodeModal((m) => (m ? { ...m, draft: { ...m.draft, tone: t } } : m))}
              placeholder="语气（可选）"
              placeholderTextColor={theme.text3}
              style={[styles.input, { color: theme.text, backgroundColor: theme.surface2, borderColor: theme.line }]}
            />
            <TextInput
              value={nodeModal?.draft.detail ?? ''}
              onChangeText={(t) => setNodeModal((m) => (m ? { ...m, draft: { ...m.draft, detail: t } } : m))}
              multiline
              placeholder="节点细节（可选）"
              placeholderTextColor={theme.text3}
              style={[styles.inputMulti, { color: theme.text, backgroundColor: theme.surface2, borderColor: theme.line }]}
            />
            <View style={styles.modalActions}>
              <Pressable onPress={() => setNodeModal(null)} style={styles.modalBtn} accessibilityRole="button">
                <Text style={[type.meta, { color: theme.text2 }]}>取消</Text>
              </Pressable>
              <Pressable
                onPress={() => void saveNode()}
                style={[styles.modalBtn, { borderColor: theme.accent, backgroundColor: theme.accentSoft }]}
                accessibilityRole="button"
              >
                <Text style={[type.body, { color: theme.text, fontWeight: '600' }]}>保存</Text>
              </Pressable>
            </View>
          </View>
        </View>
      </Modal>

      {/* 走向编辑弹层 */}
      <Modal visible={branchModal !== null} animationType="fade" transparent onRequestClose={() => setBranchModal(null)}>
        <View style={[styles.modalBackdrop, { backgroundColor: theme.overlay }]}>
          <View style={[styles.modalCard, { backgroundColor: theme.surface, borderColor: theme.line }]}>
            <Text style={[type.body, { color: theme.text, fontWeight: '600' }]}>
              {branchModal?.id ? '编辑走向' : '新建走向'}
            </Text>
            <TextInput
              value={branchModal?.draft.label ?? ''}
              onChangeText={(t) => setBranchModal((m) => (m ? { ...m, draft: { ...m.draft, label: t } } : m))}
              placeholder="走向名称"
              placeholderTextColor={theme.text3}
              style={[styles.input, { color: theme.text, backgroundColor: theme.surface2, borderColor: theme.line }]}
            />
            <TextInput
              value={branchModal?.draft.condition ?? ''}
              onChangeText={(t) => setBranchModal((m) => (m ? { ...m, draft: { ...m.draft, condition: t } } : m))}
              placeholder="触发条件（可选）"
              placeholderTextColor={theme.text3}
              style={[styles.input, { color: theme.text, backgroundColor: theme.surface2, borderColor: theme.line }]}
            />
            <ScrollView horizontal showsHorizontalScrollIndicator={false} style={styles.chipScroll}>
              <Pressable
                onPress={() => setBranchModal((m) => (m ? { ...m, draft: { ...m.draft, nextNodeId: '' } } : m))}
                style={[
                  styles.chip,
                  {
                    borderColor: !branchModal?.draft.nextNodeId ? theme.accent : theme.line,
                    backgroundColor: !branchModal?.draft.nextNodeId ? theme.accentSoft : theme.surface2,
                  },
                ]}
                accessibilityRole="button"
              >
                <Text style={[type.meta, { color: !branchModal?.draft.nextNodeId ? theme.accent : theme.text2 }]}>结局出口</Text>
              </Pressable>
              {detail.nodes.map((node) => (
                <Pressable
                  key={node.id}
                  onPress={() => setBranchModal((m) => (m ? { ...m, draft: { ...m.draft, nextNodeId: node.id } } : m))}
                  style={[
                    styles.chip,
                    {
                      borderColor: branchModal?.draft.nextNodeId === node.id ? theme.accent : theme.line,
                      backgroundColor: branchModal?.draft.nextNodeId === node.id ? theme.accentSoft : theme.surface2,
                    },
                  ]}
                  accessibilityRole="button"
                >
                  <Text style={[type.meta, { color: branchModal?.draft.nextNodeId === node.id ? theme.accent : theme.text2 }]}>
                    {node.title}
                  </Text>
                </Pressable>
              ))}
            </ScrollView>
            <View style={styles.modalActions}>
              <Pressable onPress={() => setBranchModal(null)} style={styles.modalBtn} accessibilityRole="button">
                <Text style={[type.meta, { color: theme.text2 }]}>取消</Text>
              </Pressable>
              <Pressable
                onPress={() => void saveBranch()}
                style={[styles.modalBtn, { borderColor: theme.accent, backgroundColor: theme.accentSoft }]}
                accessibilityRole="button"
              >
                <Text style={[type.body, { color: theme.text, fontWeight: '600' }]}>保存</Text>
              </Pressable>
            </View>
          </View>
        </View>
      </Modal>
    </Screen>
  );
}

/** 按节点 id 取标题；找不到回退 id。 */
function nodeTitle(detail: StorylineDetail, nodeId: string): string {
  return detail.nodes.find((n) => n.id === nodeId)?.title ?? nodeId;
}

const styles = StyleSheet.create({
  body: { paddingHorizontal: space.lg, paddingTop: space.md, paddingBottom: 80, gap: space.md },
  detectCard: { gap: space.sm },
  patternRow: { flexDirection: 'row', flexWrap: 'wrap', gap: space.sm },
  patternChip: { paddingHorizontal: space.sm, height: 24, borderRadius: radius.pill, borderWidth: StyleSheet.hairlineWidth },
  issueRow: { flexDirection: 'row', alignItems: 'center', gap: space.sm },
  issueDot: { width: 6, height: 6, borderRadius: radius.pill },
  addChapter: { flexDirection: 'row', alignItems: 'center', gap: space.xs, paddingVertical: space.sm },
  chapterCard: { gap: space.md },
  chapterHead: { flexDirection: 'row', gap: space.md },
  chapterMeta: { flexDirection: 'row', alignItems: 'center', gap: space.md, marginTop: 2 },
  headActions: { flexDirection: 'column', gap: space.sm, alignItems: 'center', paddingTop: space.xs },
  nodeBlock: { gap: space.sm },
  nodeRow: { flexDirection: 'row', gap: space.md },
  branchRow: { flexDirection: 'row', alignItems: 'center', gap: space.sm },
  branchTag: { paddingHorizontal: space.sm, height: 24, borderRadius: radius.pill, borderWidth: StyleSheet.hairlineWidth },
  addBranch: { paddingVertical: space.xs },
  addNode: { paddingVertical: space.xs },
  chipScroll: { flexGrow: 0 },
  chip: {
    paddingHorizontal: space.md,
    height: 30,
    borderRadius: radius.button,
    borderWidth: StyleSheet.hairlineWidth,
    alignItems: 'center',
    justifyContent: 'center',
    marginRight: space.sm,
  },
  modalBackdrop: { flex: 1, alignItems: 'center', justifyContent: 'center', padding: space.xl },
  modalCard: { width: '100%', maxWidth: 360, borderRadius: radius.card, borderWidth: StyleSheet.hairlineWidth, padding: space.lg, gap: space.md },
  input: { borderRadius: radius.input, borderWidth: StyleSheet.hairlineWidth, paddingHorizontal: 12, paddingVertical: 10, fontSize: 15 },
  inputMulti: { borderRadius: radius.input, borderWidth: StyleSheet.hairlineWidth, paddingHorizontal: 12, paddingVertical: 10, fontSize: 15, minHeight: 80, textAlignVertical: 'top' },
  modalActions: { flexDirection: 'row', justifyContent: 'flex-end', gap: space.md },
  modalBtn: { height: 40, paddingHorizontal: space.lg, borderRadius: radius.button, borderWidth: 1, alignItems: 'center', justifyContent: 'center' },
});
