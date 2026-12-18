/**
 * 通话记录页（1.8.0，路径 /calls）：历史通话列表，对象 / 类型 / 方向 / 时间 / 时长 / 结果。
 * 点记录进详情；重拨在详情页完成。
 */

import React, { useCallback, useState } from 'react';
import {
  Pressable,
  RefreshControl,
  ScrollView,
  StyleSheet,
  Text,
  View,
} from 'react-native';
import { Ionicons } from '@expo/vector-icons';

import { AppBar, EmptyState, ErrorState, Loading } from '../../components/ui';
import {
  formatCallDuration,
  formatCallTime,
  listCalls,
  type CallRecord,
  type CallResult,
} from '../../api/chatManageApi';
import { useAppNavigate } from '../../navigation/appNavigate';
import { useTheme } from '../../theme/ThemeProvider';
import { radius, space } from '../../theme/tokens';

const RESULT_LABEL: Record<CallResult, string> = {
  completed: '已接通',
  missed: '未接',
  failed: '失败',
  rejected: '已拒',
};

const DIRECTION_LABEL: Record<string, string> = {
  incoming: '来电',
  outgoing: '拨出',
  in: '来电',
  out: '拨出',
};

export default function CallHistoryScreen({ onBack }: { onBack: () => void }) {
  const { theme, type } = useTheme();
  const go = useAppNavigate();
  const [items, setItems] = useState<CallRecord[]>([]);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async (opts: { silent?: boolean } = {}) => {
    if (!opts.silent) setLoading(true);
    setError(null);
    try {
      const res = await listCalls(30);
      setItems(res.items);
    } catch (err) {
      setError(err instanceof Error ? err.message : '通话记录没拉到');
    } finally {
      setLoading(false);
      setRefreshing(false);
    }
  }, []);

  React.useEffect(() => {
    void load();
  }, [load]);

  const onRefresh = async () => {
    setRefreshing(true);
    await load({ silent: true });
  };

  const openDetail = (item: CallRecord) => go(`/calls/${item.id}`);

  return (
    <View style={styles.root}>
      <AppBar title="通话记录" onBack={onBack} />

      {loading ? (
        <Loading label="正在加载通话记录" />
      ) : error ? (
        <ErrorState message={error} onRetry={() => void load()} />
      ) : items.length === 0 ? (
        <EmptyState title="还没有通话记录" description="和她的语音 / 视频通话会记录在这里" />
      ) : (
        <ScrollView
          refreshControl={<RefreshControl refreshing={refreshing} onRefresh={() => void onRefresh()} />}
        >
          {items.map((item) => {
            const missed = item.result !== 'completed';
            return (
              <Pressable
                key={item.id}
                onPress={() => openDetail(item)}
                accessibilityRole="button"
                style={[styles.row, { backgroundColor: theme.surface, borderColor: theme.line }]}
              >
                <View style={[styles.icon, { backgroundColor: theme.surface2 }]}>
                  <Ionicons
                    name={item.kind === 'video' ? 'videocam-outline' : 'call-outline'}
                    size={20}
                    color={missed ? theme.danger : theme.brand}
                  />
                </View>
                <View style={styles.body}>
                  <Text style={[type.body, { color: theme.text }]} numberOfLines={1}>
                    {item.name}
                  </Text>
                  <Text style={[type.meta, { color: theme.text3 }]} numberOfLines={1}>
                    {DIRECTION_LABEL[item.direction] ?? item.direction} · {formatCallTime(item.started_at)}
                  </Text>
                </View>
                <View style={styles.right}>
                  <Text style={[type.meta, { color: missed ? theme.danger : theme.text2 }]}>
                    {RESULT_LABEL[item.result] ?? item.result}
                  </Text>
                  <Text style={[type.meta, { color: theme.text3 }]}>
                    {item.result === 'completed' ? formatCallDuration(item.duration_ms) : ''}
                  </Text>
                </View>
              </Pressable>
            );
          })}
        </ScrollView>
      )}
    </View>
  );
}

const styles = StyleSheet.create({
  root: { flex: 1 },
  row: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: space.md,
    marginHorizontal: space.lg,
    marginBottom: space.sm,
    padding: space.md,
    borderRadius: radius.card,
    borderWidth: StyleSheet.hairlineWidth,
  },
  icon: {
    width: 42,
    height: 42,
    borderRadius: radius.avatar,
    alignItems: 'center',
    justifyContent: 'center',
  },
  body: { flex: 1, minWidth: 0, gap: space.xxs },
  right: { alignItems: 'flex-end', gap: space.xxs },
});
