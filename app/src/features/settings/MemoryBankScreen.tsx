/**
 * 记忆库（1.8.0 增强）：真实调用 GET /memories 与并行实现的增强端点。
 *
 * 保留 1.7.0 既有能力：事实 / 情景展示、分类与检索、单条编辑、单条删除、
 * 清空全部、空态 / 错误态 / 重试 / loading 齐全。
 *
 * 1.8.0 新增：
 * - 收藏筛选（只看收藏）与单条收藏开关；
 * - 转发到角色 / 群；
 * - 按角色筛选；
 * - 按角色清空（二次确认，文案与全清空明确区分）。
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

import { deleteMemoryEntry, patchMemoryEntry } from '../../api/appApi';
import {
  addMemoryScope,
  clearMemoriesByCharacter,
  favoriteMemory,
  forwardMemory,
  getMemoriesV2,
  removeMemoryScope,
  unfavoriteMemory,
} from '../../api/insightApi';
import { AppBar, EmptyState, ErrorState, Loading, Screen } from '../../components/ui';
import { formatChatTime } from '../../lib/chatTime';
import type { MemoryBankItem } from '../../shared/contracts';
import { useApp } from '../../store/appStore';
import { useTheme } from '../../theme/ThemeProvider';
import { radius, space } from '../../theme/tokens';
import { memoryClearGate, memoryForwardKind } from '../me/insightModel';
import { confidencePercent, memoryDisplayText } from './lib';

type KindFilter = 'all' | 'fact' | 'episode';

const KIND_LABEL: Record<KindFilter, string> = { all: '全部', fact: '事实', episode: '情景' };

/** 本地行模型：既有字段 + 收藏态 + 角色归属 + 手动关联角色。 */
type RowItem = MemoryBankItem & {
  favorite?: boolean;
  character_id?: string;
  scope_character_ids?: string[];
};

interface ForwardTarget {
  kind: 'character' | 'group';
  id: string;
  name: string;
}

export default function MemoryBankScreen({ onBack }: { onBack: () => void }) {
  const { theme, type } = useTheme();
  const boot = useApp((s) => s.boot);

  const [items, setItems] = useState<RowItem[]>([]);
  const [total, setTotal] = useState(0);
  const [counts, setCounts] = useState({ facts: 0, episodes: 0 });
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const [qInput, setQInput] = useState('');
  const [qSent, setQSent] = useState('');
  const [kindFilter, setKindFilter] = useState<KindFilter>('all');
  const [categoryFilter, setCategoryFilter] = useState('');
  const [charFilter, setCharFilter] = useState('');
  const [onlyFav, setOnlyFav] = useState(false);
  const [busy, setBusy] = useState(false);

  const [editing, setEditing] = useState<RowItem | null>(null);
  const [editText, setEditText] = useState('');
  const [forwarding, setForwarding] = useState<RowItem | null>(null);
  const [scoping, setScoping] = useState<RowItem | null>(null);
  /** 会话内已关联角色（memoryId → characterId[]），仅存本地改动；未改动条目读列表回包的 scope_character_ids。 */
  const [scopeMap, setScopeMap] = useState<Record<string, string[]>>({});

  const charOptions = useMemo<ForwardTarget[]>(
    () => (boot?.characters ?? []).map((c) => ({ kind: 'character', id: c.id, name: c.name })),
    [boot],
  );
  const groupOptions = useMemo<ForwardTarget[]>(
    () =>
      (boot?.groups ?? []).map((g) => ({
        kind: 'group' as const,
        id: g.room_id,
        name: g.name || g.room_id,
      })),
    [boot],
  );

  const load = useCallback(
    async (opts: { silent?: boolean } = {}) => {
      if (!opts.silent) setLoading(true);
      setError(null);
      try {
        const res = await getMemoriesV2({
          favorite: onlyFav || undefined,
          characterId: charFilter || undefined,
          q: qSent || undefined,
          limit: 50,
        });
        const mapped: RowItem[] = (res.items ?? []).map((m) => ({
          id: m.id,
          kind: m.kind,
          text: m.text,
          fact: m.text,
          category: m.category,
          confidence: m.confidence,
          created_at: m.created_at,
          source: m.source,
          editable: m.editable,
          favorite: m.favorite,
          character_id: m.character_id,
          scope_character_ids: m.scope_character_ids,
        }));
        setItems(mapped);
        setTotal(res.total ?? mapped.length);
        setCounts({
          facts: mapped.filter((m) => m.kind === 'fact').length,
          episodes: mapped.filter((m) => m.kind === 'episode').length,
        });
      } catch (err) {
        setError(err instanceof Error ? err.message : '没接上，再试一次');
      } finally {
        setLoading(false);
        setRefreshing(false);
      }
    },
    [onlyFav, charFilter, qSent],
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

  const openEdit = useCallback((m: RowItem) => {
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
    (m: RowItem) => {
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

  const toggleFavorite = useCallback(
    async (m: RowItem) => {
      const next = !m.favorite;
      setItems((prev) => prev.map((x) => (x.id === m.id ? { ...x, favorite: next } : x)));
      try {
        if (next) await favoriteMemory(m.id);
        else await unfavoriteMemory(m.id);
      } catch {
        setItems((prev) => prev.map((x) => (x.id === m.id ? { ...x, favorite: !next } : x)));
      }
    },
    [],
  );

  const pickTarget = useCallback(
    async (target: ForwardTarget) => {
      if (!forwarding || busy) return;
      setBusy(true);
      try {
        await forwardMemory(forwarding.id, {
          target_kind: memoryForwardKind(target.kind),
          target_id: target.id,
        });
        setForwarding(null);
        Alert.alert('已转发', `转给了 ${target.name}`);
      } catch (err) {
        Alert.alert('没转发成', err instanceof Error ? err.message : '再试一次');
      } finally {
        setBusy(false);
      }
    },
    [forwarding, busy],
  );

  const effectiveScopeIds = useCallback(
    (m: RowItem): string[] => {
      // 本地已操作过该条时以本地为准（否则移出后会被服务端旧快照盖回）
      if (scopeMap[m.id] !== undefined) return scopeMap[m.id];
      return [...new Set(m.scope_character_ids ?? [])];
    },
    [scopeMap],
  );

  const toggleScope = useCallback(
    async (target: ForwardTarget) => {
      if (!scoping || busy) return;
      const current = effectiveScopeIds(scoping);
      const associated = current.includes(target.id);
      setBusy(true);
      try {
        if (associated) {
          await removeMemoryScope(scoping.id, target.id);
          setScopeMap((prev) => ({
            ...prev,
            [scoping.id]: current.filter((x) => x !== target.id),
          }));
        } else {
          await addMemoryScope(scoping.id, target.id);
          setScopeMap((prev) => ({ ...prev, [scoping.id]: [...current, target.id] }));
        }
      } catch (err) {
        Alert.alert(
          associated ? '没移出' : '没关联上',
          err instanceof Error ? err.message : '再试一次',
        );
      } finally {
        setBusy(false);
      }
    },
    [scoping, busy, effectiveScopeIds],
  );

  const confirmClear = useCallback(() => {
    const characterName = charOptions.find((c) => c.id === charFilter)?.name;
    const gate = memoryClearGate({ characterId: charFilter || undefined, characterName, confirmed: false });
    Alert.alert(gate.title, gate.message, [
      { text: '再想想', style: 'cancel' },
      {
        text: '继续',
        style: 'destructive',
        onPress: () => {
          Alert.alert('最后确认', gate.scope === 'character' ? '只清空这个角色的记忆，其他角色不受影响。' : '删除后不可恢复，确定清空吗？', [
            { text: '取消', style: 'cancel' },
            {
              text: '清空',
              style: 'destructive',
              onPress: () => {
                setBusy(true);
                clearMemoriesByCharacter(charFilter || undefined)
                  .then(() => load({ silent: true }))
                  .catch((err) => Alert.alert('没清空', err instanceof Error ? err.message : '再试一次'))
                  .finally(() => setBusy(false));
              },
            },
          ]);
        },
      },
    ]);
  }, [charFilter, charOptions, load]);

  const charName = charOptions.find((c) => c.id === charFilter)?.name;

  return (
    <Screen padded={false}>
      <AppBar
        title="记忆库"
        subtitle={total ? `事实 ${counts.facts} · 情景 ${counts.episodes}` : undefined}
        onBack={onBack}
        right={
          items.length ? (
            <Pressable onPress={confirmClear} accessibilityRole="button" hitSlop={space.sm}>
              <Text style={[type.meta, { color: theme.danger }]}>
                {charFilter ? '清空这位' : '清空'}
              </Text>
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
              <Pressable
                onPress={() => setOnlyFav((v) => !v)}
                accessibilityRole="button"
                style={[
                  styles.chip,
                  { backgroundColor: onlyFav ? theme.accentSoft : theme.surface2, borderColor: onlyFav ? theme.accent : theme.line },
                ]}
              >
                <Ionicons name={onlyFav ? 'heart' : 'heart-outline'} size={13} color={onlyFav ? theme.accent : theme.text2} />
                <Text style={[type.meta, { color: onlyFav ? theme.accent : theme.text2 }]}>只看收藏</Text>
              </Pressable>
            </View>

            {charOptions.length > 1 ? (
              <View style={styles.chipRow}>
                <Pressable
                  onPress={() => setCharFilter('')}
                  accessibilityRole="button"
                  style={[
                    styles.chip,
                    { backgroundColor: !charFilter ? theme.accentSoft : theme.surface2, borderColor: !charFilter ? theme.accent : theme.line },
                  ]}
                >
                  <Text style={[type.meta, { color: !charFilter ? theme.accent : theme.text2 }]}>全部角色</Text>
                </Pressable>
                {charOptions.map((c) => (
                  <Pressable
                    key={c.id}
                    onPress={() => setCharFilter(charFilter === c.id ? '' : c.id)}
                    accessibilityRole="button"
                    style={[
                      styles.chip,
                      { backgroundColor: charFilter === c.id ? theme.accentSoft : theme.surface2, borderColor: charFilter === c.id ? theme.accent : theme.line },
                    ]}
                  >
                    <Text style={[type.meta, { color: charFilter === c.id ? theme.accent : theme.text2 }]}>{c.name}</Text>
                  </Pressable>
                ))}
              </View>
            ) : null}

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

            {charFilter ? (
              <Text style={[type.meta, { color: theme.text3, marginTop: space.sm }]}>
                只看和{charName || '这位'}有关的记忆
              </Text>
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
                    scopeNames={charOptions
                      .filter((c) => effectiveScopeIds(m).includes(c.id))
                      .map((c) => c.name)}
                    onEdit={() => openEdit(m)}
                    onDelete={() => confirmDelete(m)}
                    onFavorite={() => void toggleFavorite(m)}
                    onForward={() => setForwarding(m)}
                    onScope={() => setScoping(m)}
                  />
                ))}
              </View>
            )}
          </ScrollView>
        )}
      </KeyboardAvoidingView>

      <Modal visible={editing !== null} animationType="fade" transparent onRequestClose={() => setEditing(null)}>
        <View style={[styles.modalBackdrop, { backgroundColor: theme.overlay }]}>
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

      {/* 关联角色选择：已关联打勾，再点一次移出 */}
      <Modal visible={scoping !== null} animationType="fade" transparent onRequestClose={() => setScoping(null)}>
        <View style={[styles.modalBackdrop, { backgroundColor: theme.overlay }]}>
          <View style={[styles.modalCard, { backgroundColor: theme.surface, borderColor: theme.line }]}>
            <Text style={[type.body, { color: theme.text, fontWeight: '600' }]}>关联到角色</Text>
            {charOptions.length === 0 ? (
              <Text style={[type.meta, { color: theme.text3 }]}>暂时没有可关联的角色</Text>
            ) : (
              <ScrollView style={styles.targetList}>
                {charOptions.map((t) => {
                  const associated = scoping ? effectiveScopeIds(scoping).includes(t.id) : false;
                  return (
                    <Pressable
                      key={`s-${t.id}`}
                      onPress={() => void toggleScope(t)}
                      style={styles.targetRow}
                      accessibilityRole="button"
                    >
                      <Ionicons name="person-outline" size={17} color={theme.text2} />
                      <Text style={[type.body, { color: theme.text, flex: 1 }]}>{t.name}</Text>
                      {associated ? (
                        <Ionicons name="checkmark-circle" size={18} color={theme.accent} />
                      ) : null}
                    </Pressable>
                  );
                })}
              </ScrollView>
            )}
          </View>
        </View>
      </Modal>

      {/* 转发选择 */}
      <Modal visible={forwarding !== null} animationType="fade" transparent onRequestClose={() => setForwarding(null)}>
        <View style={[styles.modalBackdrop, { backgroundColor: theme.overlay }]}>
          <View style={[styles.modalCard, { backgroundColor: theme.surface, borderColor: theme.line }]}>
            <Text style={[type.body, { color: theme.text, fontWeight: '600' }]}>转发这条记忆</Text>
            {charOptions.length === 0 && groupOptions.length === 0 ? (
              <Text style={[type.meta, { color: theme.text3 }]}>暂时没有可转发的对象</Text>
            ) : (
              <ScrollView style={styles.targetList}>
                {charOptions.map((t) => (
                  <Pressable key={`c-${t.id}`} onPress={() => void pickTarget(t)} style={styles.targetRow} accessibilityRole="button">
                    <Ionicons name="person-outline" size={17} color={theme.text2} />
                    <Text style={[type.body, { color: theme.text, flex: 1 }]}>{t.name}</Text>
                  </Pressable>
                ))}
                {groupOptions.map((t) => (
                  <Pressable key={`g-${t.id}`} onPress={() => void pickTarget(t)} style={styles.targetRow} accessibilityRole="button">
                    <Ionicons name="people-outline" size={17} color={theme.text2} />
                    <Text style={[type.body, { color: theme.text, flex: 1 }]}>{t.name}</Text>
                  </Pressable>
                ))}
              </ScrollView>
            )}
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
  scopeNames,
  onEdit,
  onDelete,
  onFavorite,
  onForward,
  onScope,
}: {
  memory: RowItem;
  divider: boolean;
  busy: boolean;
  scopeNames: string[];
  onEdit: () => void;
  onDelete: () => void;
  onFavorite: () => void;
  onForward: () => void;
  onScope: () => void;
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
          {scopeNames.length > 0 ? (
            <View style={styles.scopeRow}>
              <Ionicons name="person-outline" size={12} color={theme.text3} />
              <Text style={[type.meta, { color: theme.text3 }]} numberOfLines={1}>
                {scopeNames.join('、')}
              </Text>
            </View>
          ) : null}
        </View>
        <View style={styles.actions}>
          <Pressable onPress={onFavorite} disabled={busy} accessibilityRole="button" hitSlop={space.xs}>
            <Ionicons
              name={memory.favorite ? 'heart' : 'heart-outline'}
              size={18}
              color={memory.favorite ? theme.her : theme.text2}
            />
          </Pressable>
          <Pressable onPress={onScope} disabled={busy} accessibilityRole="button" hitSlop={space.xs}>
            <Ionicons name="people-outline" size={18} color={theme.text2} />
          </Pressable>
          <Pressable onPress={onForward} disabled={busy} accessibilityRole="button" hitSlop={space.xs}>
            <Ionicons name="paper-plane-outline" size={18} color={theme.text2} />
          </Pressable>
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
  body: { paddingHorizontal: space.lg, paddingTop: space.md, paddingBottom: 80 },
  search: {
    borderRadius: radius.input ?? 8,
    borderWidth: StyleSheet.hairlineWidth,
    paddingHorizontal: 12,
    paddingVertical: 10,
    minHeight: 44,
    fontSize: 16,
  },
  chipRow: { flexDirection: 'row', flexWrap: 'wrap', gap: space.sm, marginTop: space.md },
  chip: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 4,
    paddingHorizontal: space.md,
    height: 32,
    borderRadius: radius.button,
    borderWidth: StyleSheet.hairlineWidth,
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
  scopeRow: { flexDirection: 'row', alignItems: 'center', gap: space.xs, marginTop: space.xs },
  divider: { height: StyleSheet.hairlineWidth, marginLeft: space.lg },
  modalBackdrop: { flex: 1, alignItems: 'center', justifyContent: 'center', padding: space.xl },
  modalCard: { width: '100%', maxWidth: 360, borderRadius: radius.card, borderWidth: StyleSheet.hairlineWidth, padding: space.lg, gap: space.md },
  modalInput: {
    borderRadius: radius.input ?? 8,
    borderWidth: StyleSheet.hairlineWidth,
    paddingHorizontal: 12,
    paddingVertical: 10,
    fontSize: 16,
    minHeight: 96,
    textAlignVertical: 'top',
  },
  modalActions: { flexDirection: 'row', justifyContent: 'flex-end', gap: space.md },
  modalBtn: {
    height: 44,
    paddingHorizontal: space.lg,
    borderRadius: radius.button,
    borderWidth: 1,
    alignItems: 'center',
    justifyContent: 'center',
  },
  targetList: { maxHeight: 260 },
  targetRow: { flexDirection: 'row', alignItems: 'center', gap: space.md, paddingVertical: space.md },
});
