/**
 * 知识库（1.7.0）：真实调用 GET /knowledge。
 *
 * - 展示当前角色已入库的来源（标题 / 类型 / 块数 / 预览 / URL）与总块数。
 * - 粘贴文本入库（POST documents）、网址抓取入库（POST crawl，带抓取中状态与错误）。
 * - 来源删除（DELETE）；检索测试（POST search）展示命中片段 / 来源 / 分数。
 * - 操作后刷新列表；loading / 空态 / 错误态完整。
 */

import React, { useCallback, useEffect, useState } from 'react';
import {
  Alert,
  KeyboardAvoidingView,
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
  crawlKnowledge,
  deleteKnowledgeSource,
  getKnowledge,
  postKnowledgeDocument,
  searchKnowledge,
} from '../../api/appApi';
import { AppBar, EmptyState, ErrorState, Loading, Screen } from '../../components/ui';
import { activeCharacterId } from '../../store/appStore';
import type { KnowledgeHit, KnowledgeSource } from '../../shared/contracts';
import { useTheme } from '../../theme/ThemeProvider';
import { radius, space } from '../../theme/tokens';

function scoreLabel(score: number): string {
  if (score == null || Number.isNaN(score)) return '0%';
  if (score <= 1) return `${Math.round(score * 100)}%`;
  return String(Math.round(score));
}

export default function KnowledgeBaseScreen({ onBack }: { onBack: () => void }) {
  const { theme, type } = useTheme();
  const characterId = activeCharacterId() || 'default';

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

  const [query, setQuery] = useState('');
  const [searching, setSearching] = useState(false);
  const [hits, setHits] = useState<KnowledgeHit[]>([]);
  const [searched, setSearched] = useState(false);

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
    void load();
  }, [load]);

  const onRefresh = useCallback(() => {
    setRefreshing(true);
    void load({ silent: true });
  }, [load]);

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
    try {
      const res = await crawlKnowledge({ character_id: characterId, url: u });
      setCrawlMsg({ ok: true, text: `抓取完成，共 ${res.total_chunks} 块` });
      setUrl('');
      await load({ silent: true });
    } catch (err) {
      setCrawlMsg({ ok: false, text: err instanceof Error ? err.message : '抓取失败，再试一次' });
    } finally {
      setCrawlBusy(false);
    }
  }, [url, characterId, load]);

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

  const runSearch = useCallback(async () => {
    const q = query.trim();
    if (!q) return;
    setSearching(true);
    setSearched(true);
    try {
      const res = await searchKnowledge({ character_id: characterId, query: q, top_k: 5 });
      setHits(res.hits ?? []);
    } catch (err) {
      Alert.alert('检索失败', err instanceof Error ? err.message : '再试一次');
      setHits([]);
    } finally {
      setSearching(false);
    }
  }, [query, characterId]);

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

            {/* 网址抓取入库 */}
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
              {crawlMsg ? (
                <Text style={[type.meta, { color: crawlMsg.ok ? theme.success : theme.danger }]}>{crawlMsg.text}</Text>
              ) : null}
              <Pressable
                onPress={() => void submitCrawl()}
                disabled={crawlBusy}
                style={[styles.actionBtn, { borderColor: theme.accent, backgroundColor: theme.accentSoft, opacity: crawlBusy ? 0.5 : 1 }]}
                accessibilityRole="button"
              >
                <Text style={[type.body, { color: theme.text, fontWeight: '600' }]}>{crawlBusy ? '抓取中…' : '抓取入库'}</Text>
              </Pressable>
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
                    onDelete={() => confirmDelete(source)}
                  />
                ))}
              </View>
            )}

            {/* 检索测试 */}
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
                  <View style={styles.hitMeta}>
                    <Text style={[type.meta, { color: theme.text2, flex: 1 }]} numberOfLines={1}>
                      {hit.source}
                    </Text>
                    <Text style={[type.meta, { color: theme.accent }]}>{scoreLabel(hit.score)}</Text>
                  </View>
                  <Text style={[type.body, { color: theme.text, marginTop: space.xs }]}>{hit.text}</Text>
                </View>
              ))}
            </View>
          </ScrollView>
        )}
      </KeyboardAvoidingView>
    </Screen>
  );
}

function SourceRow({
  source,
  divider,
  onDelete,
}: {
  source: KnowledgeSource;
  divider: boolean;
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
        <Pressable onPress={onDelete} accessibilityRole="button" hitSlop={space.xs}>
          <Ionicons name="trash-outline" size={18} color={theme.danger} />
        </Pressable>
      </View>
    </View>
  );
}

function Divider() {
  const { theme } = useTheme();
  return <View style={[styles.divider, { backgroundColor: theme.line }]} />;
}

const styles = StyleSheet.create({
  body: { paddingHorizontal: space.lg, paddingTop: space.md, paddingBottom: 60 },
  card: { marginTop: space.lg, borderRadius: radius.card, borderWidth: StyleSheet.hairlineWidth, padding: space.lg, gap: space.md },
  cardTitle: { letterSpacing: 0.4 },
  sectionTitle: { marginTop: space.xl, marginBottom: space.sm, marginLeft: space.xs },
  input: {
    borderRadius: radius.input ?? 8,
    borderWidth: StyleSheet.hairlineWidth,
    paddingHorizontal: 12,
    paddingVertical: 10,
    fontSize: 15,
  },
  inputMulti: {
    borderRadius: radius.input ?? 8,
    borderWidth: StyleSheet.hairlineWidth,
    paddingHorizontal: 12,
    paddingVertical: 10,
    fontSize: 15,
    minHeight: 96,
    textAlignVertical: 'top',
  },
  actionBtn: {
    height: 42,
    borderRadius: radius.button,
    borderWidth: 1,
    alignItems: 'center',
    justifyContent: 'center',
  },
  row: { flexDirection: 'row', gap: space.md, paddingVertical: 12 },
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
  divider: { height: StyleSheet.hairlineWidth },
});
