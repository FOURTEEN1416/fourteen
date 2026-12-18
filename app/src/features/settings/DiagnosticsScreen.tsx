/**
 * 诊断日志（1.8.0，P1-10）：GET /settings/logs?lines=。
 *
 * 只读摘要：按行展示最近日志（time/level/module/msg），刷新重拉；不做本地留存或上报。
 */

import React, { useCallback, useEffect, useState } from 'react';
import { RefreshControl, ScrollView, StyleSheet, Text, View } from 'react-native';

import { getDiagnosticsLogs, type LogEntry } from '../../api/diagApi';
import { AppBar, EmptyState, ErrorState, Loading, Screen } from '../../components/ui';
import { useTheme } from '../../theme/ThemeProvider';
import { radius, space } from '../../theme/tokens';

function levelColor(level: string, theme: { warning: string; danger: string; text3: string }): string {
  const lv = level.toLowerCase();
  if (lv.includes('error') || lv.includes('critical') || lv.includes('fatal')) return theme.danger;
  if (lv.includes('warn')) return theme.warning;
  return theme.text3;
}

export default function DiagnosticsScreen({ onBack }: { onBack: () => void }) {
  const { theme, type } = useTheme();
  const [items, setItems] = useState<LogEntry[]>([]);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const res = await getDiagnosticsLogs(120);
      setItems(res.items ?? []);
    } catch (err) {
      setError(err instanceof Error ? err.message : '日志没接上，再试一次');
    } finally {
      setLoading(false);
      setRefreshing(false);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  return (
    <Screen padded={false}>
      <AppBar title="诊断日志" subtitle="最近运行摘要" onBack={onBack} />
      {loading ? (
        <Loading label="正在拉取日志" />
      ) : error ? (
        <ErrorState message={error} onRetry={() => void load()} />
      ) : items.length === 0 ? (
        <EmptyState title="暂无日志" description="最近一段时间没有新的运行记录" />
      ) : (
        <ScrollView
          contentContainerStyle={styles.body}
          showsVerticalScrollIndicator={false}
          refreshControl={
            <RefreshControl
              refreshing={refreshing}
              onRefresh={() => {
                setRefreshing(true);
                void load();
              }}
              colors={[theme.accent]}
              tintColor={theme.accent}
            />
          }
        >
          <View style={[styles.card, { backgroundColor: theme.surface, borderColor: theme.line }]}>
            {items.map((entry, idx) => (
              <View key={idx} style={styles.row}>
                <View style={styles.head}>
                  <Text style={[type.meta, { color: levelColor(entry.level, theme), fontWeight: '600' }]}>
                    {entry.level || 'INFO'}
                  </Text>
                  {entry.module ? (
                    <Text style={[type.meta, { color: theme.text3 }]} numberOfLines={1}>{entry.module}</Text>
                  ) : null}
                  <Text style={[type.meta, { color: theme.text3, marginLeft: 'auto' }]} numberOfLines={1}>
                    {entry.time || ''}
                  </Text>
                </View>
                <Text style={[type.body, { color: theme.text, marginTop: 2, fontSize: 13 }]}>{entry.msg}</Text>
              </View>
            ))}
          </View>
        </ScrollView>
      )}
    </Screen>
  );
}

const styles = StyleSheet.create({
  body: { paddingHorizontal: space.lg, paddingTop: space.md, paddingBottom: 60 },
  card: { borderRadius: radius.card, borderWidth: StyleSheet.hairlineWidth, overflow: 'hidden' },
  row: { paddingHorizontal: space.lg, paddingVertical: space.sm },
  head: { flexDirection: 'row', alignItems: 'center', gap: space.sm },
});
