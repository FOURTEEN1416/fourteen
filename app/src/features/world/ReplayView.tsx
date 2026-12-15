/**
 * 世界·「你们走过的时间」：最近事件倒序流，上拉加载更早的事件。
 * 数据来自 GET /world/{cid}/replay（appApi.getReplay），只读；不暴露内部 id。
 */

import React, { useCallback, useEffect, useState } from 'react';
import {
  ActivityIndicator,
  FlatList,
  Pressable,
  RefreshControl,
  StyleSheet,
  Text,
  View,
} from 'react-native';
import { useNavigation } from '@react-navigation/native';

import { getReplay } from '../../api/appApi';
import type { ReplayEvent } from '../../shared/contracts';
import { Card, EmptyState, ErrorState, PrimaryButton, SectionLabel } from '../../components/ui';
import { useTheme } from '../../theme/ThemeProvider';
import { space } from '../../theme/tokens';

import { clock, dayLabel, placeLabel } from './format';

interface Props {
  cid: string;
}

const PAGE_SIZE = 30;

export default function ReplayView({ cid }: Props) {
  const { theme, type } = useTheme();
  const navigation = useNavigation();
  const [events, setEvents] = useState<ReplayEvent[]>([]);
  const [status, setStatus] = useState<'loading' | 'error' | 'ready'>('loading');
  const [error, setError] = useState<string | null>(null);
  const [loadingMore, setLoadingMore] = useState(false);
  const [hasMore, setHasMore] = useState(true);

  const initialLoad = useCallback(async () => {
    setStatus('loading');
    setError(null);
    try {
      const res = await getReplay(cid, 0, PAGE_SIZE);
      setEvents(res.events);
      setHasMore(res.events.length >= PAGE_SIZE);
      setStatus('ready');
    } catch (err) {
      setError(err instanceof Error ? err.message : '读取回放时出错');
      setStatus('error');
    }
  }, [cid]);

  useEffect(() => {
    void initialLoad();
  }, [initialLoad]);

  const loadMore = useCallback(async () => {
    if (loadingMore || !hasMore || events.length === 0) return;
    const beforeTs = events[events.length - 1].ts;
    setLoadingMore(true);
    try {
      const res = await getReplay(cid, beforeTs, PAGE_SIZE);
      setEvents((prev) => [...prev, ...res.events]);
      setHasMore(res.events.length >= PAGE_SIZE);
    } catch {
      // 更早的事件加载失败不打断已读内容，下次上拉再试
    } finally {
      setLoadingMore(false);
    }
  }, [cid, events, loadingMore, hasMore]);

  const goChat = () => {
    (navigation as unknown as { navigate: (name: string) => void }).navigate('Messages');
  };

  const isLoading = status === 'loading';

  if (isLoading) {
    return (
      <View style={styles.center}>
        <ActivityIndicator color={theme.brand} />
        <Text style={[type.meta, { color: theme.textDim, marginTop: 8 }]}>正在翻看最近的事</Text>
      </View>
    );
  }

  if (status === 'error') {
    return <ErrorState message={error ?? '读取回放时出错'} onRetry={initialLoad} />;
  }

  if (events.length === 0) {
    return (
      <EmptyState
        title="她今天很安静"
        hint="先去和她聊几句，这里会慢慢记下她发生过的事"
        action={<PrimaryButton label="去聊天" onPress={goChat} />}
      />
    );
  }

  const renderItem = ({ item }: { item: ReplayEvent }) => (
    <Card style={styles.item}>
      <View style={styles.itemHead}>
        <Text style={[type.meta, { color: theme.textDim }]}>{`${dayLabel(item.day)} ${clock(item.ts)}`}</Text>
        <Text style={[type.meta, { color: theme.textDim }]}>{placeLabel(item.loc)}</Text>
      </View>
      <Text style={[type.body, { color: theme.text, marginTop: space.xs }]}>{item.action}</Text>
      {item.cause ? (
        <Text style={[type.meta, { color: theme.textDim, marginTop: space.xs }]}>
          {`因为 ${item.cause}`}
        </Text>
      ) : null}
      {item.effect ? (
        <Text style={[type.meta, { color: theme.textDim, marginTop: 2 }]}>
          {`所以 ${item.effect}`}
        </Text>
      ) : null}
    </Card>
  );

  return (
    <FlatList
      data={events}
      keyExtractor={(item) => item.id}
      renderItem={renderItem}
      contentContainerStyle={styles.list}
      refreshControl={
        <RefreshControl refreshing={isLoading} onRefresh={initialLoad} />
      }
      onEndReached={loadMore}
      onEndReachedThreshold={0.4}
      ListHeaderComponent={
        <View style={styles.section}>
          <SectionLabel text="最近发生的事" />
        </View>
      }
      ListFooterComponent={
        loadingMore ? (
          <View style={styles.footer}>
            <ActivityIndicator color={theme.brand} />
          </View>
        ) : undefined
      }
    />
  );
}

const styles = StyleSheet.create({
  center: { flex: 1, alignItems: 'center', justifyContent: 'center' },
  list: { paddingBottom: 96 },
  section: { paddingHorizontal: 16 },
  item: {
    gap: 2,
    borderRadius: 0,
    borderLeftWidth: 0,
    borderRightWidth: 0,
    borderTopWidth: 0,
    padding: 16,
    marginBottom: 1,
  },
  itemHead: { flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between' },
  footer: { paddingVertical: space.lg, alignItems: 'center' },
});
