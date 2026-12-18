/**
 * 日记（1.8.0，路径 /me/diary）。
 *
 * 分页列表（cursor 向下翻）；点一条展开详情弹层。空态 / 错误态给人话说明，
 * 不造假日记。数据只读 insightApi。
 */

import React, { useCallback, useEffect, useState } from 'react';
import { ActivityIndicator, Modal, Pressable, ScrollView, StyleSheet, Text, View } from 'react-native';

import { getDiary, type DiaryEntry } from '../../api/insightApi';
import { AppBar, Card, EmptyState, ErrorState, Screen } from '../../components/ui';
import { useTheme } from '../../theme/ThemeProvider';
import { radius, space } from '../../theme/tokens';

const PAGE_SIZE = 20;

function diaryDate(ts: number): string {
  if (!ts) return '';
  const d = new Date(ts * 1000);
  return `${d.getMonth() + 1}月${d.getDate()}日`;
}

export default function DiaryScreen({ onBack }: { onBack: () => void }) {
  const { theme, type } = useTheme();
  const [entries, setEntries] = useState<DiaryEntry[]>([]);
  const [cursor, setCursor] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [loadingMore, setLoadingMore] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [detail, setDetail] = useState<DiaryEntry | null>(null);

  const loadFirst = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const res = await getDiary(PAGE_SIZE);
      setEntries(res.entries ?? []);
      setCursor(res.cursor);
    } catch (err) {
      setError(err instanceof Error ? err.message : '日记暂时读不到');
    } finally {
      setLoading(false);
    }
  }, []);

  const loadMore = useCallback(async () => {
    if (!cursor || loadingMore) return;
    setLoadingMore(true);
    try {
      const res = await getDiary(PAGE_SIZE, cursor);
      setEntries((prev) => [...prev, ...(res.entries ?? [])]);
      setCursor(res.cursor);
    } catch {
      // 翻页失败静默：保留已加载内容
    } finally {
      setLoadingMore(false);
    }
  }, [cursor, loadingMore]);

  useEffect(() => {
    void loadFirst();
  }, [loadFirst]);

  return (
    <Screen padded={false}>
      <AppBar title="日记" onBack={onBack} />
      {loading ? (
        <ActivityIndicator style={styles.center} color={theme.accent} />
      ) : error ? (
        <ErrorState message={error} onRetry={loadFirst} />
      ) : entries.length === 0 ? (
        <EmptyState title="还没有日记" description="相处的片段会被慢慢写成日记" />
      ) : (
        <ScrollView contentContainerStyle={styles.body} showsVerticalScrollIndicator={false}>
          {entries.map((entry) => (
            <Pressable key={entry.id} onPress={() => setDetail(entry)} accessibilityRole="button">
              <Card style={styles.item}>
                <View style={styles.itemHead}>
                  <Text style={[type.body, { color: theme.text, fontWeight: '600', flex: 1 }]} numberOfLines={1}>
                    {entry.title || diaryDate(entry.ts)}
                  </Text>
                  <Text style={[type.meta, { color: theme.text3 }]}>
                    {entry.day || diaryDate(entry.ts)}
                  </Text>
                </View>
                {entry.mood ? (
                  <Text style={[type.meta, { color: theme.her, marginTop: space.xs }]}>{entry.mood}</Text>
                ) : null}
                <Text style={[type.meta, { color: theme.text2, marginTop: space.xs }]} numberOfLines={2}>
                  {entry.content}
                </Text>
              </Card>
            </Pressable>
          ))}

          {cursor ? (
            <Pressable onPress={() => void loadMore()} style={styles.more} accessibilityRole="button">
              {loadingMore ? (
                <ActivityIndicator size="small" color={theme.accent} />
              ) : (
                <Text style={[type.meta, { color: theme.her }]}>往下翻</Text>
              )}
            </Pressable>
          ) : null}
        </ScrollView>
      )}

      <Modal visible={detail !== null} animationType="fade" transparent onRequestClose={() => setDetail(null)}>
        <Pressable style={styles.backdrop} onPress={() => setDetail(null)}>
          <View style={[styles.sheet, { backgroundColor: theme.surface, borderColor: theme.line }]}>
            <View style={styles.head}>
              <Text style={[type.body, { color: theme.text, fontWeight: '600', flex: 1 }]} numberOfLines={1}>
                {detail?.title || '日记'}
              </Text>
              <Pressable onPress={() => setDetail(null)} hitSlop={space.sm}>
                <Text style={[type.meta, { color: theme.text3 }]}>关闭</Text>
              </Pressable>
            </View>
            <Text style={[type.meta, { color: theme.text3 }]}>
              {detail?.day || diaryDate(detail?.ts ?? 0)}
            </Text>
            <Text style={[type.body, { color: theme.text, lineHeight: 22, marginTop: space.md }]}>
              {detail?.content}
            </Text>
          </View>
        </Pressable>
      </Modal>
    </Screen>
  );
}

const styles = StyleSheet.create({
  center: { flex: 1, alignItems: 'center', justifyContent: 'center' },
  body: { paddingHorizontal: space.lg, paddingTop: space.md, paddingBottom: 80, gap: space.md },
  item: { gap: space.xs },
  itemHead: { flexDirection: 'row', alignItems: 'center', gap: space.md },
  more: { height: 44, alignItems: 'center', justifyContent: 'center' },
  backdrop: { flex: 1, backgroundColor: 'rgba(45,43,39,0.42)', justifyContent: 'center', padding: space.xl },
  sheet: { borderRadius: radius.card, borderWidth: StyleSheet.hairlineWidth, padding: space.lg, gap: space.xs },
  head: { flexDirection: 'row', alignItems: 'center', gap: space.md },
});
