/**
 * 知识库（1.8.0 增强）：真实调用 GET /knowledge 与并行实现的增强端点。
 *
 * 保留 1.7.0 既有能力：粘贴文本入库、网址抓取、来源删除、检索测试、
 * 列表 / 空态 / 错误态 / loading 齐全。
 *
 * 1.8.0 新增：
 * - 顶部角色切换器（GET /knowledge/characters），按角色隔离来源；
 * - 来源标题 / 正文编辑（PUT /knowledge/sources/{id}），保存后回读；
 * - 抓取任务进度轮询（GET /knowledge/tasks/{id}，2s 轮询）+ 取消（POST cancel）；
 * - 检索命中带定位（chunk_index / offset），可展开来源分块原文。
 */

import React, { useCallback, useEffect, useRef, useState } from 'react';
import {
  Alert,
  KeyboardAvoidingView,
  Modal,
  Platform,
  Pressable,
  RefreshControl,
  ScrollView,
  StyleSheet,
  Text,
  TextInput,
  View,
} from 'react-native';
import { Ionicons } from '@expo/vector-icons';

import {
  deleteKnowledgeSource,
  getKnowledge,
  postKnowledgeDocument,
} from '../../api/appApi';
import {
  cancelKnowledgeTask,
  getKnowledgeSourceChunks,
  getKnowledgeTask,
  listKnowledgeCharacters,
  searchKnowledgeV2,
  submitKnowledgeCrawl,
  updateKnowledgeSource,
  type KnowledgeCharacter,
  type KnowledgeChunk,
  type KnowledgeHitV2,
} from '../../api/insightApi';
import { AppBar, EmptyState, ErrorState, Loading, Screen } from '../../components/ui';
import { activeCharacterId } from '../../store/appStore';
import type { KnowledgeSource } from '../../shared/contracts';
import { useTheme } from '../../theme/ThemeProvider';
import { radius, space } from '../../theme/tokens';

function scoreLabel(score: number): string {
  if (score == null || Number.isNaN(score)) return '0%';
  if (score <= 1) return `${Math.round(score * 100)}%`;
  return String(Math.round(score));
}

type CrawlStatus = 'pending' | 'running' | 'done' | 'failed' | 'cancelled' | null;

export default function KnowledgeBaseScreen({ onBack }: { onBack: () => void }) {
  const { theme, type } = useTheme();

  const [characters, setCharacters] = useState<KnowledgeCharacter[]>([]);
  const [characterId, setCharacterId] = useState(activeCharacterId() || 'default');

  const [sources, setSources] = useState<KnowledgeSource[]>([]);
  const [totalChunks, setTotalChunks] = useState(0);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const [title, setTitle] = useState('');
  const [content, setContent] = useState('');
  const [docBusy, setDocBusy] = useState(false);
  const [docMsg, setDocMsg] = useState<{ ok: boolean; text: string } | null>(null);

  const [url, setUrl] = useState('');
  const [crawlBusy, setCrawlBusy] = useState(false);
  const [crawlMsg, setCrawlMsg] = useState<{ ok: boolean; text: string } | null>(null);
  const [crawlTaskId, setCrawlTaskId] = useState<string | null>(null);
  const [crawlStatus, setCrawlStatus] = useState<CrawlStatus>(null);
  const [crawlMessage, setCrawlMessage] = useState('');
  const pollRef = useRef<ReturnType<typeof setInterval> | null>(null);

  const [query, setQuery] = useState('');
  const [searching, setSearching] = useState(false);
  const [hits, setHits] = useState<KnowledgeHitV2[]>([]);
  const [searched, setSearched] = useState(false);
  const [expandedHit, setExpandedHit] = useState<number | null>(null);
  const [chunks, setChunks] = useState<KnowledgeChunk[]>([]);
  const [chunksLoading, setChunksLoading] = useState(false);

  const [editSource, setEditSource] = useState<KnowledgeSource | null>(null);
  const [editTitle, setEditTitle] = useState('');
  const [editContent, setEditContent] = useState('');
  const [editBusy, setEditBusy] = useState(false);

  const stopPoll = useCallback(() => {
    if (pollRef.current) {
      clearInterval(pollRef.current);
      pollRef.current = null;
    }
  }, []);

  const load = useCallback(
    async (opts: { silent?: boolean } = {}) => {
      if (!opts.silent) setLoading(true);
      setError(null);
      try {
        const res = await getKnowledge(characterId);
        setSources(res.sources ?? []);
        setTotalChunks(res.total_chunks ?? 0);
      } catch (err) {
        setError(err instanceof Error ? err.message : '没接上，再试一次');
      } finally {
        setLoading(false);
        setRefreshing(false);
      }
    },
    [characterId],
  );

  useEffect(() => {
    let alive = true;
    listKnowledgeCharacters()
      .then((res) => {
        if (alive) setCharacters(res.characters ?? []);
      })
      .catch(() => undefined);
    return () => {
      alive = false;
    };
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  useEffect(() => stopPoll, [stopPoll]);

  const onRefresh = useCallback(() => {
    setRefreshing(true);
    void load({ silent: true });
  }, [load]);

  const switchCharacter = (id: string) => {
    if (id === characterId) return;
    stopPoll();
    setCharacterId(id);
    setHits([]);
    setSearched(false);
    setExpandedHit(null);
  };

  const submitDocument = useCallback(async () => {
    const t = title.trim();
    const c = content.trim();
    if (!t || !c) {
      setDocMsg({ ok: false, text: '标题和正文都要填' });
      return;
    }
    setDocBusy(true);
    setDocMsg(null);
    try {
      const res = await postKnowledgeDocument({ character_id: characterId, title: t, content: c });
      setDocMsg({ ok: true, text: `已入库 ${res.total_chunks} 块` });
      setTitle('');
      setContent('');
      await load({ silent: true });
    } catch (err) {
      setDocMsg({ ok: false, text: err instanceof Error ? err.message : '入库失败，再试一次' });
    } finally {
      setDocBusy(false);
    }
  }, [title, content, characterId, load]);

  const submitCrawl = useCallback(async () => {
    const u = url.trim();
    if (!u) {
      setCrawlMsg({ ok: false, text: '先填要抓取的网址' });
      return;
    }
    setCrawlBusy(true);
    setCrawlMsg(null);
    setCrawlMessage('排队中…');
    try {
      const { task_id } = await submitKnowledgeCrawl({ character_id: characterId, url: u });
      setCrawlTaskId(task_id);
      setCrawlStatus('pending');
      pollRef.current = setInterval(async () => {
        try {
          const task = await getKnowledgeTask(task_id);
          setCrawlStatus(task.status);
          setCrawlMessage(task.message ?? '');
          if (task.status === 'done' || task.status === 'failed' || task.status === 'cancelled') {
            stopPoll();
            if (task.status === 'done') {
              setCrawlMsg({ ok: true, text: `抓取完成，共 ${task.chunks ?? 0} 块` });
              setUrl('');
              await load({ silent: true });
            } else if (task.status === 'failed') {
              setCrawlMsg({ ok: false, text: task.message || '抓取失败，再试一次' });
            }
          }
        } catch {
          stopPoll();
          setCrawlMsg({ ok: false, text: '进度读取失败，再试一次' });
        }
      }, 2000);
    } catch (err) {
      setCrawlMsg({ ok: false, text: err instanceof Error ? err.message : '抓取失败，再试一次' });
    } finally {
      setCrawlBusy(false);
    }
  }, [url, characterId, load, stopPoll]);

  const cancelCrawl = useCallback(async () => {
    if (!crawlTaskId) return;
    try {
      await cancelKnowledgeTask(crawlTaskId);
      stopPoll();
      setCrawlStatus('cancelled');
      setCrawlMsg({ ok: false, text: '已取消这次抓取' });
    } catch {
      // 取消失败保持原状态
    }
  }, [crawlTaskId, stopPoll]);

  const confirmDelete = useCallback(
    (source: KnowledgeSource) => {
      Alert.alert('删除这个来源', `「${source.title || source.source}」删掉后相关知识不再被检索。`, [
        { text: '取消', style: 'cancel' },
        {
          text: '删除',
          style: 'destructive',
          onPress: () => {
            deleteKnowledgeSource(source.source_id, characterId)
              .then(() => load({ silent: true }))
              .catch((err) => Alert.alert('没删掉', err instanceof Error ? err.message : '再试一次'));
          },
        },
      ]);
    },
    [characterId, load],
  );

  const openEdit = (source: KnowledgeSource) => {
    setEditSource(source);
    setEditTitle(source.title || source.source);
    setEditContent(source.preview ?? '');
  };

  const saveEdit = async () => {
    if (!editSource || editBusy) return;
    const t = editTitle.trim();
    if (!t) {
      Alert.alert('标题不能为空', '给这条来源起个标题');
      return;
    }
    setEditBusy(true);
    try {
      await updateKnowledgeSource(editSource.source_id, {
        title: t,
        content: editContent.trim() || undefined,
      });
      setEditSource(null);
      await load({ silent: true });
    } catch (err) {
      Alert.alert('没保存上', err instanceof Error ? err.message : '再试一次');
    } finally {
      setEditBusy(false);
    }
  };

  const runSearch = useCallback(async () => {
    const q = query.trim();
    if (!q) return;
    setSearching(true);
    setSearched(true);
    setExpandedHit(null);
    try {
      const res = await searchKnowledgeV2({ character_id: characterId, query: q, top_k: 5 });
      setHits(res.hits ?? []);
    } catch (err) {
      Alert.alert('检索失败', err instanceof Error ? err.message : '再试一次');
      setHits([]);
    } finally {
      setSearching(false);
    }
  }, [query, characterId]);

  const toggleHit = async (idx: number, hit: KnowledgeHitV2) => {
    if (expandedHit === idx) {
      setExpandedHit(null);
      return;
    }
    setExpandedHit(idx);
    setChunksLoading(true);
    try {
      const res = await getKnowledgeSourceChunks(hit.source_id, 0, 20);
      setChunks(res.chunks ?? []);
    } catch {
      setChunks([]);
    } finally {
      setChunksLoading(false);
    }
  };

  const crawling = crawlStatus === 'pending' || crawlStatus === 'running';

  return (
    <Screen padded={false}>
      <AppBar
        title="知识库"
        subtitle={sources.length ? `已入库 ${totalChunks} 块 · ${sources.length} 个来源` : undefined}
        onBack={onBack}
      />
      <KeyboardAvoidingView behavior={Platform.OS === 'ios' ? 'padding' : undefined} style={{ flex: 1 }}>
        {loading ? (
          <Loading label="正在整理知识库" />
        ) : error ? (
          <ErrorState message={error} onRetry={() => void load()} />
        ) : (
          <ScrollView
            contentContainerStyle={styles.body}
            keyboardShouldPersistTaps="handled"
            showsVerticalScrollIndicator={false}
            refreshControl={
              <RefreshControl refreshing={refreshing} onRefresh={onRefresh} colors={[theme.accent]} tintColor={theme.accent} />
            }
          >
            {/* 角色切换器 */}
            {characters.length > 1 ? (
              <View style={styles.chipRow}>
                {characters.map((c) => (
                  <Pressable
                    key={c.id}
                    onPress={() => switchCharacter(c.id)}
                    accessibilityRole="button"
                    style={[
                      styles.chip,
                      {
                        backgroundColor: characterId === c.id ? theme.accentSoft : theme.surface2,
                        borderColor: characterId === c.id ? theme.accent : theme.line,
                      },
                    ]}
                  >
                    <Text style={[type.meta, { color: characterId === c.id ? theme.accent : theme.text2 }]}>
                      {c.name}
                    </Text>
                  </Pressable>
                ))}
              </View>
            ) : null}

            {/* 粘贴文本入库 */}
            <View style={[styles.card, { backgroundColor: theme.surface, borderColor: theme.line }]}>
              <Text style={[styles.cardTitle, type.meta, { color: theme.text3 }]}>粘贴文本入库</Text>
              <TextInput
                value={title}
                onChangeText={setTitle}
                placeholder="给这段内容起个标题"
                placeholderTextColor={theme.text3}
                autoCapitalize="none"
                style={[styles.input, { color: theme.text, backgroundColor: theme.surface2, borderColor: theme.line }]}
              />
              <TextInput
                value={content}
                onChangeText={setContent}
                multiline
                placeholder="正文内容，她回答时会引用这里"
                placeholderTextColor={theme.text3}
                autoCapitalize="sentences"
                style={[styles.inputMulti, { color: theme.text, backgroundColor: theme.surface2, borderColor: theme.line }]}
              />
              {docMsg ? (
                <Text style={[type.meta, { color: docMsg.ok ? theme.success : theme.danger }]}>{docMsg.text}</Text>
              ) : null}
              <Pressable
                onPress={() => void submitDocument()}
                disabled={docBusy}
                style={[styles.actionBtn, { borderColor: theme.accent, backgroundColor: theme.accentSoft, opacity: docBusy ? 0.5 : 1 }]}
                accessibilityRole="button"
              >
                <Text style={[type.body, { color: theme.text, fontWeight: '600' }]}>{docBusy ? '入库中…' : '入库'}</Text>
              </Pressable>
            </View>

            {/* 网址抓取入库（任务轮询 + 取消） */}
            <View style={[styles.card, { backgroundColor: theme.surface, borderColor: theme.line }]}>
              <Text style={[styles.cardTitle, type.meta, { color: theme.text3 }]}>网址抓取入库</Text>
              <TextInput
                value={url}
                onChangeText={setUrl}
                placeholder="https://example.com/article"
                placeholderTextColor={theme.text3}
                autoCapitalize="none"
                keyboardType="url"
                style={[styles.input, { color: theme.text, backgroundColor: theme.surface2, borderColor: theme.line }]}
              />
              {crawlStatus ? (
                <Text style={[type.meta, { color: crawling ? theme.accent : theme.text3 }]}>
                  {crawlMessage || (crawling ? '抓取中…' : crawlStatus)}
                </Text>
              ) : null}
              {crawlMsg ? (
                <Text style={[type.meta, { color: crawlMsg.ok ? theme.success : theme.danger }]}>{crawlMsg.text}</Text>
              ) : null}
              <View style={styles.crawlActions}>
                <Pressable
                  onPress={() => void submitCrawl()}
                  disabled={crawlBusy || crawling}
                  style={[styles.actionBtn, { borderColor: theme.accent, backgroundColor: theme.accentSoft, opacity: crawlBusy || crawling ? 0.5 : 1 }]}
                  accessibilityRole="button"
                >
                  <Text style={[type.body, { color: theme.text, fontWeight: '600' }]}>
                    {crawling ? '抓取中…' : '抓取入库'}
                  </Text>
                </Pressable>
                {crawling ? (
                  <Pressable onPress={() => void cancelCrawl()} style={styles.cancelBtn} accessibilityRole="button">
                    <Text style={[type.meta, { color: theme.danger }]}>取消</Text>
                  </Pressable>
                ) : null}
              </View>
            </View>

            {/* 来源列表 */}
            <Text style={[styles.sectionTitle, type.meta, { color: theme.text3 }]}>已入库来源</Text>
            {sources.length === 0 ? (
              <EmptyState
                title="知识库还是空的"
                description="粘贴一段文字或抓一个网址，她回答时就能引用"
                icon={<Ionicons name="book-outline" size={22} color={theme.her} />}
              />
            ) : (
              <View style={[styles.card, { backgroundColor: theme.surface, borderColor: theme.line }]}>
                {sources.map((source, idx) => (
                  <SourceRow
                    key={source.source_id}
                    source={source}
                    divider={idx > 0}
                    onEdit={() => openEdit(source)}
                    onDelete={() => confirmDelete(source)}
                  />
                ))}
              </View>
            )}

            {/* 检索测试（命中带块定位，可展开原文） */}
            <Text style={[styles.sectionTitle, type.meta, { color: theme.text3 }]}>检索测试</Text>
            <View style={[styles.card, { backgroundColor: theme.surface, borderColor: theme.line }]}>
              <TextInput
                value={query}
                onChangeText={setQuery}
                placeholder="输入问题，看看能不能从库里命中"
                placeholderTextColor={theme.text3}
                autoCapitalize="none"
                onSubmitEditing={() => void runSearch()}
                style={[styles.input, { color: theme.text, backgroundColor: theme.surface2, borderColor: theme.line }]}
              />
              <Pressable
                onPress={() => void runSearch()}
                disabled={searching}
                style={[styles.actionBtn, { borderColor: theme.accent, backgroundColor: theme.accentSoft, opacity: searching ? 0.5 : 1 }]}
                accessibilityRole="button"
              >
                <Text style={[type.body, { color: theme.text, fontWeight: '600' }]}>{searching ? '检索中…' : '检索'}</Text>
              </Pressable>

              {searched && !searching && hits.length === 0 ? (
                <Text style={[type.meta, { color: theme.text3 }]}>没有命中片段，试试换个关键词</Text>
              ) : null}
              {hits.map((hit, idx) => (
                <View key={`${hit.source_id}-${idx}`} style={[styles.hitRow, { borderTopColor: theme.line }]}>
                  <Pressable onPress={() => void toggleHit(idx, hit)} accessibilityRole="button">
                    <View style={styles.hitMeta}>
                      <Text style={[type.meta, { color: theme.text2, flex: 1 }]} numberOfLines={1}>
                        {hit.source}
                      </Text>
                      <Text style={[type.meta, { color: theme.text3 }]}>
                        块 #{hit.chunk_index} · 偏移 {hit.offset}
                      </Text>
                      <Text style={[type.meta, { color: theme.accent }]}>{scoreLabel(hit.score)}</Text>
                    </View>
                    <Text style={[type.body, { color: theme.text, marginTop: space.xs }]}>{hit.text}</Text>
                  </Pressable>
                  {expandedHit === idx ? (
                    <View style={[styles.chunkBox, { backgroundColor: theme.surface2 }]}>
                      {chunksLoading ? (
                        <Text style={[type.meta, { color: theme.text3 }]}>读取分块…</Text>
                      ) : chunks.length === 0 ? (
                        <Text style={[type.meta, { color: theme.text3 }]}>分块原文暂时读不到</Text>
                      ) : (
                        chunks.map((chunk) => (
                          <View key={chunk.chunk_index} style={styles.chunkItem}>
                            <Text style={[type.meta, { color: theme.text3 }]}>
                              块 #{chunk.chunk_index} · 偏移 {chunk.offset}
                            </Text>
                            <Text style={[type.body, { color: theme.text, marginTop: 2 }]}>{chunk.text}</Text>
                          </View>
                        ))
                      )}
                    </View>
                  ) : null}
                </View>
              ))}
            </View>
          </ScrollView>
        )}
      </KeyboardAvoidingView>

      {/* 来源编辑弹层 */}
      <Modal visible={editSource !== null} animationType="fade" transparent onRequestClose={() => setEditSource(null)}>
        <View style={[styles.modalBackdrop, { backgroundColor: theme.overlay }]}>
          <View style={[styles.modalCard, { backgroundColor: theme.surface, borderColor: theme.line }]}>
            <Text style={[type.body, { color: theme.text, fontWeight: '600' }]}>编辑来源</Text>
            <TextInput
              value={editTitle}
              onChangeText={setEditTitle}
              placeholder="标题"
              placeholderTextColor={theme.text3}
              style={[styles.input, { color: theme.text, backgroundColor: theme.surface2, borderColor: theme.line }]}
            />
            <TextInput
              value={editContent}
              onChangeText={setEditContent}
              multiline
              placeholder="正文内容（改动后会重新切块）"
              placeholderTextColor={theme.text3}
              style={[styles.inputMulti, { color: theme.text, backgroundColor: theme.surface2, borderColor: theme.line }]}
            />
            <View style={styles.modalActions}>
              <Pressable onPress={() => setEditSource(null)} style={styles.modalBtn} accessibilityRole="button">
                <Text style={[type.meta, { color: theme.text2 }]}>取消</Text>
              </Pressable>
              <Pressable
                onPress={() => void saveEdit()}
                disabled={editBusy}
                style={[styles.modalBtn, { borderColor: theme.accent, backgroundColor: theme.accentSoft, opacity: editBusy ? 0.5 : 1 }]}
                accessibilityRole="button"
              >
                <Text style={[type.body, { color: theme.text, fontWeight: '600' }]}>{editBusy ? '保存中…' : '保存'}</Text>
              </Pressable>
            </View>
          </View>
        </View>
      </Modal>
    </Screen>
  );
}

function SourceRow({
  source,
  divider,
  onEdit,
  onDelete,
}: {
  source: KnowledgeSource;
  divider: boolean;
  onEdit: () => void;
  onDelete: () => void;
}) {
  const { theme, type } = useTheme();
  return (
    <View>
      {divider ? <Divider /> : null}
      <View style={styles.row}>
        <View style={{ flex: 1 }}>
          <View style={styles.metaRow}>
            <View style={[styles.kindTag, { backgroundColor: theme.accentSoft, borderColor: theme.accent }]}>
              <Text style={[type.meta, { color: theme.accent }]}>{source.kind || '文档'}</Text>
            </View>
            <Text style={[type.meta, { color: theme.text3 }]}>{`${source.count} 块`}</Text>
          </View>
          <Text style={[type.body, { color: theme.text, marginTop: space.xs }]} numberOfLines={2}>
            {source.title || source.source}
          </Text>
          {source.preview ? (
            <Text style={[type.meta, { color: theme.text3, marginTop: space.xs }]} numberOfLines={2}>
              {source.preview}
            </Text>
          ) : null}
          {source.url ? (
            <Text style={[type.meta, { color: theme.text3, marginTop: space.xs }]} numberOfLines={1}>
              {source.url}
            </Text>
          ) : null}
        </View>
        <View style={styles.rowActions}>
          <Pressable onPress={onEdit} accessibilityRole="button" hitSlop={space.xs}>
            <Ionicons name="create-outline" size={18} color={theme.text2} />
          </Pressable>
          <Pressable onPress={onDelete} accessibilityRole="button" hitSlop={space.xs}>
            <Ionicons name="trash-outline" size={18} color={theme.danger} />
          </Pressable>
        </View>
      </View>
    </View>
  );
}

function Divider() {
  const { theme } = useTheme();
  return <View style={[styles.divider, { backgroundColor: theme.line }]} />;
}

const styles = StyleSheet.create({
  body: { paddingHorizontal: space.lg, paddingTop: space.md, paddingBottom: 80 },
  card: { marginTop: space.lg, borderRadius: radius.card, borderWidth: StyleSheet.hairlineWidth, padding: space.lg, gap: space.md },
  cardTitle: { letterSpacing: 0.4 },
  sectionTitle: { marginTop: space.xl, marginBottom: space.sm, marginLeft: space.xs },
  chipRow: { flexDirection: 'row', flexWrap: 'wrap', gap: space.sm, marginTop: space.md },
  chip: {
    paddingHorizontal: space.md,
    height: 30,
    borderRadius: radius.button,
    borderWidth: StyleSheet.hairlineWidth,
    alignItems: 'center',
    justifyContent: 'center',
  },
  input: {
    borderRadius: radius.input ?? 8,
    borderWidth: StyleSheet.hairlineWidth,
    paddingHorizontal: 12,
    paddingVertical: 10,
    minHeight: 44,
    fontSize: 16,
  },
  inputMulti: {
    borderRadius: radius.input ?? 8,
    borderWidth: StyleSheet.hairlineWidth,
    paddingHorizontal: 12,
    paddingVertical: 10,
    fontSize: 16,
    minHeight: 96,
    textAlignVertical: 'top',
  },
  actionBtn: {
    height: 44,
    borderRadius: radius.button,
    borderWidth: 1,
    alignItems: 'center',
    justifyContent: 'center',
  },
  crawlActions: { flexDirection: 'row', alignItems: 'center', gap: space.md },
  cancelBtn: { height: 44, paddingHorizontal: space.md, alignItems: 'center', justifyContent: 'center' },
  row: { flexDirection: 'row', gap: space.md, paddingVertical: 12 },
  rowActions: { flexDirection: 'column', gap: space.md, alignItems: 'center', paddingTop: space.xs },
  metaRow: { flexDirection: 'row', alignItems: 'center', gap: space.sm },
  kindTag: {
    paddingHorizontal: space.sm,
    height: 22,
    borderRadius: radius.pill,
    borderWidth: StyleSheet.hairlineWidth,
    alignItems: 'center',
    justifyContent: 'center',
  },
  hitRow: { paddingVertical: space.md, borderTopWidth: StyleSheet.hairlineWidth },
  hitMeta: { flexDirection: 'row', alignItems: 'center', gap: space.sm },
  chunkBox: { marginTop: space.sm, gap: space.sm, padding: space.md, borderRadius: radius.sm },
  chunkItem: { gap: 2 },
  divider: { height: StyleSheet.hairlineWidth },
  modalBackdrop: { flex: 1, alignItems: 'center', justifyContent: 'center', padding: space.xl },
  modalCard: { width: '100%', maxWidth: 360, borderRadius: radius.card, borderWidth: StyleSheet.hairlineWidth, padding: space.lg, gap: space.md },
  modalActions: { flexDirection: 'row', justifyContent: 'flex-end', gap: space.md },
  modalBtn: {
    height: 44,
    paddingHorizontal: space.lg,
    borderRadius: radius.button,
    borderWidth: 1,
    alignItems: 'center',
    justifyContent: 'center',
  },
});
