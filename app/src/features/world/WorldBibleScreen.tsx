/**
 * 世界书（1.8.0，路径 /world/bible）：设定条目 CRUD。
 *
 * 条目字段：标题 / 正文 / 关键词（命中挂钩）/ 优先级。
 * 数据只读 worldApi；操作后本地树不可变更新，失败回读服务器。
 */

import React, { useCallback, useEffect, useState } from 'react';
import {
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
  createWorldBibleEntry,
  deleteWorldBibleEntry,
  getWorldBibleEntries,
  updateWorldBibleEntry,
  type WorldBibleEntry,
} from '../../api/worldApi';
import { AppBar, Card, EmptyState, ErrorState, Loading, Screen } from '../../components/ui';
import { useApp } from '../../store/appStore';
import { useTheme } from '../../theme/ThemeProvider';
import { radius, space } from '../../theme/tokens';

interface Props {
  cid?: string;
  onBack: () => void;
}

interface EntryDraft {
  title: string;
  content: string;
  keys: string;
  priority: string;
}

const emptyDraft = (): EntryDraft => ({ title: '', content: '', keys: '', priority: '0' });

/** 关键词文本 → 去重数组；支持中英文逗号 / 顿号 / 空白分隔。 */
function parseKeys(raw: string): string[] {
  const parts = raw.split(/[,，、;；\s]+/).map((k) => k.trim()).filter(Boolean);
  return [...new Set(parts)];
}

export default function WorldBibleScreen({ cid, onBack }: Props) {
  const { theme, type } = useTheme();
  const boot = useApp((s) => s.boot);
  const activeCid = cid || boot?.active_character_id || boot?.characters?.[0]?.id || '';

  const [entries, setEntries] = useState<WorldBibleEntry[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [modal, setModal] = useState<{ id: string | null; draft: EntryDraft } | null>(null);

  const load = useCallback(async () => {
    if (!activeCid) return;
    setLoading(true);
    setError(null);
    try {
      const res = await getWorldBibleEntries(activeCid);
      setEntries(res.entries ?? []);
    } catch (err) {
      setError(err instanceof Error ? err.message : '读取世界书时出错');
    } finally {
      setLoading(false);
    }
  }, [activeCid]);

  useEffect(() => {
    void load();
  }, [load]);

  const openEntry = (entry: WorldBibleEntry | null) => {
    setModal({
      id: entry?.id ?? null,
      draft: entry
        ? {
            title: entry.title,
            content: entry.content,
            keys: (entry.keys ?? []).join('，'),
            priority: String(entry.priority ?? 0),
          }
        : emptyDraft(),
    });
  };

  const save = async () => {
    if (!modal || !activeCid) return;
    const { id, draft } = modal;
    const title = draft.title.trim();
    const content = draft.content.trim();
    if (!title) {
      Alert.alert('标题不能为空', '给这条设定起个名字');
      return;
    }
    if (!content) {
      Alert.alert('正文不能为空', '写清这条设定讲什么');
      return;
    }
    const priority = Math.max(0, Number(draft.priority) || 0);
    const keys = parseKeys(draft.keys);
    try {
      if (id) {
        const updated = await updateWorldBibleEntry(activeCid, id, { title, content, keys, priority });
        setEntries((prev) => prev.map((e) => (e.id === id ? updated : e)));
      } else {
        const created = await createWorldBibleEntry(activeCid, { title, content, keys, priority });
        setEntries((prev) => [...prev, created]);
      }
      setModal(null);
    } catch (err) {
      Alert.alert('没保存上', err instanceof Error ? err.message : '再试一次');
    }
  };

  const confirmDelete = (entry: WorldBibleEntry) => {
    Alert.alert('删除这条设定', `「${entry.title}」删掉后不再被引用，确定？`, [
      { text: '取消', style: 'cancel' },
      {
        text: '删除',
        style: 'destructive',
        onPress: async () => {
          if (!activeCid) return;
          try {
            await deleteWorldBibleEntry(activeCid, entry.id);
            setEntries((prev) => prev.filter((e) => e.id !== entry.id));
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
        <AppBar title="世界书" onBack={onBack} />
        <EmptyState title="还没有她" description="去「角色」里带一个她回来，世界书才会开始" />
      </Screen>
    );
  }

  const sorted = [...entries].sort((a, b) => b.priority - a.priority || a.title.localeCompare(b.title));

  return (
    <Screen padded={false}>
      <AppBar
        title="世界书"
        onBack={onBack}
        right={
          <Pressable onPress={() => openEntry(null)} hitSlop={space.sm} accessibilityRole="button">
            <Ionicons name="add-outline" size={22} color={theme.accent} />
          </Pressable>
        }
      />

      {loading ? (
        <Loading label="正在翻世界书" />
      ) : error ? (
        <ErrorState message={error} onRetry={() => void load()} />
      ) : sorted.length === 0 ? (
        <EmptyState title="世界书还空着" description="把她的背景、关系、规矩写进来，回答时会引用" />
      ) : (
        <ScrollView contentContainerStyle={styles.body} showsVerticalScrollIndicator={false}>
          {sorted.map((entry) => (
            <Card key={entry.id} style={styles.entryCard}>
              <View style={styles.entryHead}>
                <View style={{ flex: 1 }}>
                  <Text style={[type.body, { color: theme.text, fontWeight: '600' }]} numberOfLines={1}>
                    {entry.title}
                  </Text>
                  <Text style={[type.meta, { color: theme.text3, marginTop: 2 }]}>优先级 {entry.priority}</Text>
                </View>
                <View style={styles.headActions}>
                  <Pressable onPress={() => openEntry(entry)} hitSlop={space.xs} accessibilityRole="button">
                    <Ionicons name="create-outline" size={18} color={theme.text2} />
                  </Pressable>
                  <Pressable onPress={() => confirmDelete(entry)} hitSlop={space.xs} accessibilityRole="button">
                    <Ionicons name="trash-outline" size={18} color={theme.danger} />
                  </Pressable>
                </View>
              </View>
              <Text style={[type.body, { color: theme.text, marginTop: space.xs }]} numberOfLines={4}>
                {entry.content}
              </Text>
              {(entry.keys ?? []).length > 0 ? (
                <View style={styles.keyRow}>
                  {entry.keys.map((key) => (
                    <View key={key} style={[styles.keyChip, { borderColor: theme.line, backgroundColor: theme.surface2 }]}>
                      <Text style={[type.meta, { color: theme.text2 }]}>{key}</Text>
                    </View>
                  ))}
                </View>
              ) : null}
            </Card>
          ))}
        </ScrollView>
      )}

      <Modal visible={modal !== null} animationType="fade" transparent onRequestClose={() => setModal(null)}>
        <View style={styles.modalBackdrop}>
          <View style={[styles.modalCard, { backgroundColor: theme.surface, borderColor: theme.line }]}>
            <Text style={[type.body, { color: theme.text, fontWeight: '600' }]}>
              {modal?.id ? '编辑设定' : '新建设定'}
            </Text>
            <TextInput
              value={modal?.draft.title ?? ''}
              onChangeText={(t) => setModal((m) => (m ? { ...m, draft: { ...m.draft, title: t } } : m))}
              placeholder="标题"
              placeholderTextColor={theme.text3}
              style={[styles.input, { color: theme.text, backgroundColor: theme.surface2, borderColor: theme.line }]}
            />
            <TextInput
              value={modal?.draft.content ?? ''}
              onChangeText={(t) => setModal((m) => (m ? { ...m, draft: { ...m.draft, content: t } } : m))}
              multiline
              placeholder="正文内容"
              placeholderTextColor={theme.text3}
              style={[styles.inputMulti, { color: theme.text, backgroundColor: theme.surface2, borderColor: theme.line }]}
            />
            <TextInput
              value={modal?.draft.keys ?? ''}
              onChangeText={(t) => setModal((m) => (m ? { ...m, draft: { ...m.draft, keys: t } } : m))}
              placeholder="关键词，用逗号分隔"
              placeholderTextColor={theme.text3}
              style={[styles.input, { color: theme.text, backgroundColor: theme.surface2, borderColor: theme.line }]}
            />
            <TextInput
              value={modal?.draft.priority ?? ''}
              onChangeText={(t) => setModal((m) => (m ? { ...m, draft: { ...m.draft, priority: t } } : m))}
              keyboardType="number-pad"
              placeholder="优先级（越大越先引用）"
              placeholderTextColor={theme.text3}
              style={[styles.input, { color: theme.text, backgroundColor: theme.surface2, borderColor: theme.line }]}
            />
            <View style={styles.modalActions}>
              <Pressable onPress={() => setModal(null)} style={styles.modalBtn} accessibilityRole="button">
                <Text style={[type.meta, { color: theme.text2 }]}>取消</Text>
              </Pressable>
              <Pressable
                onPress={() => void save()}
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

const styles = StyleSheet.create({
  body: { paddingHorizontal: space.lg, paddingTop: space.md, paddingBottom: 80, gap: space.md },
  entryCard: { gap: space.sm },
  entryHead: { flexDirection: 'row', gap: space.md },
  headActions: { flexDirection: 'column', gap: space.sm, alignItems: 'center', paddingTop: space.xs },
  keyRow: { flexDirection: 'row', flexWrap: 'wrap', gap: space.sm, marginTop: space.xs },
  keyChip: { paddingHorizontal: space.sm, height: 24, borderRadius: radius.pill, borderWidth: StyleSheet.hairlineWidth },
  modalBackdrop: { flex: 1, backgroundColor: 'rgba(45,43,39,0.42)', alignItems: 'center', justifyContent: 'center', padding: space.xl },
  modalCard: { width: '100%', maxWidth: 360, borderRadius: radius.card, borderWidth: StyleSheet.hairlineWidth, padding: space.lg, gap: space.md },
  input: { borderRadius: radius.input, borderWidth: StyleSheet.hairlineWidth, paddingHorizontal: 12, paddingVertical: 10, fontSize: 15 },
  inputMulti: { borderRadius: radius.input, borderWidth: StyleSheet.hairlineWidth, paddingHorizontal: 12, paddingVertical: 10, fontSize: 15, minHeight: 96, textAlignVertical: 'top' },
  modalActions: { flexDirection: 'row', justifyContent: 'flex-end', gap: space.md },
  modalBtn: { height: 40, paddingHorizontal: space.lg, borderRadius: radius.button, borderWidth: 1, alignItems: 'center', justifyContent: 'center' },
});
