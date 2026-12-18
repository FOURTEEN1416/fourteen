/**
 * 记忆库（1.7.0）：真实调用 GET /memories。
 *
 * - 展示事实 / 情景条目：分类、置信度、时间、来源；服务端 q 检索（输入防抖）。
 * - 分类筛选（服务端 category）；单条编辑（PATCH text）、单条删除（DELETE）、清空全部（DELETE /memories）。
 * - 操作后重新拉取保证一致；空态 / 错误态 / 重试 / loading 齐全。
 */

import React, { useCallback, useEffect, useMemo, useState } from 'react';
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

import { clearMemories, deleteMemoryEntry, getMemoryBank, patchMemoryEntry } from '../../api/appApi';
import { AppBar, EmptyState, ErrorState, Loading, Screen } from '../../components/ui';
import { formatChatTime } from '../../lib/chatTime';
import type { MemoryBankItem } from '../../shared/contracts';
import { useTheme } from '../../theme/ThemeProvider';
import { radius, space } from '../../theme/tokens';
import { confidencePercent, memoryDisplayText } from './lib';

type KindFilter = 'all' | 'fact' | 'episode';

const KIND_LABEL: Record<KindFilter, string> = { all: '全部', fact: '事实', episode: '情景' };

export default function MemoryBankScreen({ onBack }: { onBack: () => void }) {
  const { theme, type } = useTheme();
  const [items, setItems] = useState<MemoryBankItem[]>([]);
  const [total, setTotal] = useState(0);
  const [counts, setCounts] = useState({ facts: 0, episodes: 0 });
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const [qInput, setQInput] = useState('');
  const [qSent, setQSent] = useState('');
  const [kindFilter, setKindFilter] = useState<KindFilter>('all');
  const [categoryFilter, setCategoryFilter] = useState('');
  const [busy, setBusy] = useState(false);

  const [editing, setEditing] = useState<MemoryBankItem | null>(null);
  const [editText, setEditText] = useState('');

  const load = useCallback(
    async (opts: { silent?: boolean } = {}) => {
      if (!opts.silent) setLoading(true);
      setError(null);
      try {
        const res = await getMemoryBank({
          kind: 'all',
          q: qSent || undefined,
          category: categoryFilter || undefined,
          limit: 50,
        });
        setItems(res.items ?? []);
        setTotal(res.total ?? 0);
        setCounts(res.counts ?? { facts: 0, episodes: 0 });
      } catch (err) {
        setError(err instanceof Error ? err.message : '没接上，再试一次');
      } finally {
        setLoading(false);
        setRefreshing(false);
      }
    },
    [qSent, categoryFilter],
  );

  useEffect(() => {
    void load();
  }, [load]);

  // 搜索防抖：停输 350ms 再走服务端 q 查询。
  useEffect(() => {
    const timer = setTimeout(() => setQSent(qInput.trim()), 350);
    return () => clearTimeout(timer);
  }, [qInput]);

  const onRefresh = useCallback(() => {
    setRefreshing(true);
    void load({ silent: true });
  }, [load]);

  const categories = useMemo(() => {
    const set = new Set<string>();
    for (const m of items) if (m.category) set.add(m.category);
    return [...set];
  }, [items]);

  const visible = useMemo(
    () => items.filter((m) => kindFilter === 'all' || m.kind === kindFilter),
    [items, kindFilter],
  );

  const openEdit = useCallback((m: MemoryBankItem) => {
    setEditing(m);
    setEditText(memoryDisplayText(m));
  }, []);

  const saveEdit = useCallback(async () => {
    if (!editing || busy) return;
    const text = editText.trim();
    if (!text) {
      Alert.alert('内容不能为空', '写一点她记得的事');
      return;
    }
    setBusy(true);
    try {
      await patchMemoryEntry(editing.id, { text });
      setEditing(null);
      await load({ silent: true });
    } catch (err) {
      Alert.alert('没保存上', err instanceof Error ? err.message : '再试一次');
    } finally {
      setBusy(false);
    }
  }, [editing, editText, busy, load]);

  const confirmDelete = useCallback(
    (m: MemoryBankItem) => {
      Alert.alert('删除这条记忆', `「${memoryDisplayText(m)}」删掉后她就不记得了。`, [
        { text: '取消', style: 'cancel' },
        {
          text: '删除',
          style: 'destructive',
          onPress: () => {
            setBusy(true);
            deleteMemoryEntry(m.id)
              .then(() => load({ silent: true }))
              .catch((err) => Alert.alert('没删掉', err instanceof Error ? err.message : '再试一次'))
              .finally(() => setBusy(false));
          },
        },
      ]);
    },
    [load],
  );

  const confirmClear = useCallback(() => {
    Alert.alert('清空全部记忆', '会把她记得的事实和情景全部删掉，先想清楚。', [
      { text: '再想想', style: 'cancel' },
      {
        text: '继续',
        style: 'destructive',
        onPress: () => {
          Alert.alert('最后确认', '删除后不可恢复，确定清空吗？', [
            { text: '取消', style: 'cancel' },
            {
              text: '清空',
              style: 'destructive',
              onPress: () => {
                setBusy(true);
                clearMemories()
                  .then(() => load({ silent: true }))
                  .catch((err) => Alert.alert('没清空', err instanceof Error ? err.message : '再试一次'))
                  .finally(() => setBusy(false));
              },
            },
          ]);
        },
      },
    ]);
  }, [load]);

  return (
    <Screen padded={false}>
      <AppBar
        title="记忆库"
        subtitle={total ? `事实 ${counts.facts} · 情景 ${counts.episodes}` : undefined}
        onBack={onBack}
        right={
          items.length ? (
            <Pressable onPress={confirmClear} accessibilityRole="button" hitSlop={space.sm}>
              <Text style={[type.meta, { color: theme.danger }]}>清空</Text>
            </Pressable>
          ) : undefined
        }
      />
      <KeyboardAvoidingView behavior={Platform.OS === 'ios' ? 'padding' : undefined} style={{ flex: 1 }}>
        {loading ? (
          <Loading label="正在翻记忆" />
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
            <TextInput
              value={qInput}
              onChangeText={setQInput}
              placeholder="搜一搜她记得的事"
              placeholderTextColor={theme.text3}
              autoCapitalize="none"
              style={[styles.search, { color: theme.text, backgroundColor: theme.surface2, borderColor: theme.line }]}
            />

            <View style={styles.chipRow}>
              {(['all', 'fact', 'episode'] as KindFilter[]).map((k) => (
                <Pressable
                  key={k}
                  onPress={() => setKindFilter(k)}
                  accessibilityRole="button"
                  style={[
                    styles.chip,
                    { backgroundColor: kindFilter === k ? theme.accentSoft : theme.surface2, borderColor: kindFilter === k ? theme.accent : theme.line },
                  ]}
                >
                  <Text style={[type.meta, { color: kindFilter === k ? theme.accent : theme.text2 }]}>{KIND_LABEL[k]}</Text>
                </Pressable>
              ))}
            </View>

            {categories.length > 1 ? (
              <View style={styles.chipRow}>
                <Pressable
                  onPress={() => setCategoryFilter('')}
                  accessibilityRole="button"
                  style={[
                    styles.chip,
                    { backgroundColor: !categoryFilter ? theme.accentSoft : theme.surface2, borderColor: !categoryFilter ? theme.accent : theme.line },
                  ]}
                >
                  <Text style={[type.meta, { color: !categoryFilter ? theme.accent : theme.text2 }]}>全部分类</Text>
                </Pressable>
                {categories.map((c) => (
                  <Pressable
                    key={c}
                    onPress={() => setCategoryFilter(categoryFilter === c ? '' : c)}
                    accessibilityRole="button"
                    style={[
                      styles.chip,
                      { backgroundColor: categoryFilter === c ? theme.accentSoft : theme.surface2, borderColor: categoryFilter === c ? theme.accent : theme.line },
                    ]}
                  >
                    <Text style={[type.meta, { color: categoryFilter === c ? theme.accent : theme.text2 }]}>{c}</Text>
                  </Pressable>
                ))}
              </View>
            ) : null}

            {visible.length === 0 ? (
              <EmptyState
                title={qSent ? '没有搜到相关记忆' : '她还没留下记忆'}
                description={qSent ? '换个词再试试' : '聊过的事会慢慢进到这里'}
                icon={<Ionicons name="bookmark-outline" size={22} color={theme.her} />}
              />
            ) : (
              <View style={[styles.card, { backgroundColor: theme.surface, borderColor: theme.line }]}>
                {visible.map((m, idx) => (
                  <MemoryRow
                    key={m.id}
                    memory={m}
                    divider={idx > 0}
                    busy={busy}
                    onEdit={() => openEdit(m)}
                    onDelete={() => confirmDelete(m)}
                  />
                ))}
              </View>
            )}
          </ScrollView>
        )}
      </KeyboardAvoidingView>

      <Modal visible={editing !== null} animationType="fade" transparent onRequestClose={() => setEditing(null)}>
        <View style={styles.modalBackdrop}>
          <View style={[styles.modalCard, { backgroundColor: theme.surface, borderColor: theme.line }]}>
            <Text style={[type.body, { color: theme.text, fontWeight: '600' }]}>编辑记忆</Text>
            <TextInput
              value={editText}
              onChangeText={setEditText}
              multiline
              autoCapitalize="sentences"
              placeholder="她记得的内容"
              placeholderTextColor={theme.text3}
              style={[styles.modalInput, { color: theme.text, backgroundColor: theme.surface2, borderColor: theme.line }]}
            />
            <View style={styles.modalActions}>
              <Pressable onPress={() => setEditing(null)} style={styles.modalBtn} accessibilityRole="button">
                <Text style={[type.meta, { color: theme.text2 }]}>取消</Text>
              </Pressable>
              <Pressable
                onPress={() => void saveEdit()}
                disabled={busy}
                style={[styles.modalBtn, { borderColor: theme.accent, backgroundColor: theme.accentSoft, opacity: busy ? 0.5 : 1 }]}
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

function MemoryRow({
  memory,
  divider,
  busy,
  onEdit,
  onDelete,
}: {
  memory: MemoryBankItem;
  divider: boolean;
  busy: boolean;
  onEdit: () => void;
  onDelete: () => void;
}) {
  const { theme, type } = useTheme();
  const text = memoryDisplayText(memory);
  const time = formatChatTime(memory.created_at);
  const confidence = confidencePercent(memory.confidence);

  return (
    <View>
      {divider ? <Divider /> : null}
      <View style={styles.row}>
        <View style={{ flex: 1 }}>
          <View style={styles.metaRow}>
            <View style={[styles.kindTag, { backgroundColor: theme.accentSoft, borderColor: theme.accent }]}>
              <Text style={[type.meta, { color: theme.accent }]}>{memory.kind === 'episode' ? '情景' : '事实'}</Text>
            </View>
            {memory.category ? (
              <Text style={[type.meta, { color: theme.text3 }]}>{memory.category}</Text>
            ) : null}
            <Text style={[type.meta, { color: theme.text3 }]}>{`置信度 ${confidence}%`}</Text>
            {time ? <Text style={[type.meta, { color: theme.text3 }]}>{time}</Text> : null}
          </View>
          <Text style={[type.body, { color: theme.text, marginTop: space.xs }]}>{text}</Text>
          {memory.source ? (
            <Text style={[type.meta, { color: theme.text3, marginTop: space.xs }]} numberOfLines={1}>
              来源：{memory.source}
            </Text>
          ) : null}
        </View>
        <View style={styles.actions}>
          {memory.editable !== false ? (
            <Pressable onPress={onEdit} disabled={busy} accessibilityRole="button" hitSlop={space.xs}>
              <Ionicons name="create-outline" size={18} color={theme.text2} />
            </Pressable>
          ) : null}
          <Pressable onPress={onDelete} disabled={busy} accessibilityRole="button" hitSlop={space.xs}>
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
  body: { paddingHorizontal: space.lg, paddingTop: space.md, paddingBottom: 60 },
  search: {
    borderRadius: radius.input ?? 8,
    borderWidth: StyleSheet.hairlineWidth,
    paddingHorizontal: 12,
    paddingVertical: 10,
    fontSize: 15,
  },
  chipRow: { flexDirection: 'row', flexWrap: 'wrap', gap: space.sm, marginTop: space.md },
  chip: {
    paddingHorizontal: space.md,
    height: 30,
    borderRadius: radius.button,
    borderWidth: StyleSheet.hairlineWidth,
    alignItems: 'center',
    justifyContent: 'center',
  },
  card: { marginTop: space.lg, borderRadius: radius.card, borderWidth: StyleSheet.hairlineWidth, overflow: 'hidden' },
  row: { flexDirection: 'row', gap: space.md, paddingHorizontal: space.lg, paddingVertical: 12 },
  metaRow: { flexDirection: 'row', alignItems: 'center', flexWrap: 'wrap', gap: space.sm },
  kindTag: {
    paddingHorizontal: space.sm,
    height: 22,
    borderRadius: radius.pill,
    borderWidth: StyleSheet.hairlineWidth,
    alignItems: 'center',
    justifyContent: 'center',
  },
  actions: { flexDirection: 'column', gap: space.md, alignItems: 'center', paddingTop: space.xs },
  divider: { height: StyleSheet.hairlineWidth, marginLeft: space.lg },
  modalBackdrop: { flex: 1, backgroundColor: 'rgba(45,43,39,0.42)', alignItems: 'center', justifyContent: 'center', padding: space.xl },
  modalCard: { width: '100%', maxWidth: 360, borderRadius: radius.card, borderWidth: StyleSheet.hairlineWidth, padding: space.lg, gap: space.md },
  modalInput: {
    borderRadius: radius.input ?? 8,
    borderWidth: StyleSheet.hairlineWidth,
    paddingHorizontal: 12,
    paddingVertical: 10,
    fontSize: 15,
    minHeight: 96,
    textAlignVertical: 'top',
  },
  modalActions: { flexDirection: 'row', justifyContent: 'flex-end', gap: space.md },
  modalBtn: {
    height: 40,
    paddingHorizontal: space.lg,
    borderRadius: radius.button,
    borderWidth: 1,
    alignItems: 'center',
    justifyContent: 'center',
  },
});
