/**
 * 收藏记录页（1.8.0，路径 /favorites）：列出收藏的消息，可取消收藏或跳回原线程。
 */

import React, { useCallback, useState } from 'react';
import {
  Alert,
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
  listFavorites,
  unfavoriteMessage,
  type FavoriteItem,
} from '../../api/chatManageApi';
import { useAppNavigate } from '../../navigation/appNavigate';
import { useApp } from '../../store/appStore';
import { formatChatTime } from '../../lib/chatTime';
import { useTheme } from '../../theme/ThemeProvider';
import { radius, space } from '../../theme/tokens';

const ROLE_LABEL: Record<string, string> = { user: '我', character: '对方', system: '系统' };

export default function FavoritesScreen({ onBack }: { onBack: () => void }) {
  const { theme, type } = useTheme();
  const go = useAppNavigate();
  const boot = useApp((s) => s.boot);
  const [items, setItems] = useState<FavoriteItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async (opts: { silent?: boolean } = {}) => {
    if (!opts.silent) setLoading(true);
    setError(null);
    try {
      const res = await listFavorites(null, 30);
      setItems(res.items);
    } catch (err) {
      setError(err instanceof Error ? err.message : '收藏没拉到');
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

  const nameOf = (item: FavoriteItem): string => {
    const character = boot?.characters.find((c) => c.id === item.character_id);
    return character?.name || item.character_id || '';
  };

  const jumpToThread = (item: FavoriteItem) => {
    if (!item.character_id) return;
    go(`/chat/${item.character_id}`);
  };

  const removeFavorite = (item: FavoriteItem) => {
    Alert.alert('取消收藏', '这条消息将不再出现在收藏里。', [
      { text: '取消', style: 'cancel' },
      {
        text: '取消收藏',
        style: 'destructive',
        onPress: () => {
          void unfavoriteMessage(item.message_id)
            .then(() => setItems((prev) => prev.filter((m) => m.message_id !== item.message_id)))
            .catch((err) => Alert.alert('没取消掉', err instanceof Error ? err.message : '再试一次'));
        },
      },
    ]);
  };

  return (
    <View style={styles.root}>
      <AppBar title="收藏" onBack={onBack} />

      {loading ? (
        <Loading label="正在加载收藏" />
      ) : error ? (
        <ErrorState message={error} onRetry={() => void load()} />
      ) : items.length === 0 ? (
        <EmptyState title="还没有收藏的消息" description="长按聊天里的消息即可收藏" />
      ) : (
        <ScrollView
          refreshControl={<RefreshControl refreshing={refreshing} onRefresh={() => void onRefresh()} />}
        >
          {items.map((item) => (
            <Pressable
              key={item.message_id}
              onPress={() => jumpToThread(item)}
              accessibilityRole="button"
              style={[styles.card, { backgroundColor: theme.surface, borderColor: theme.line }]}
            >
              <View style={styles.head}>
                <Text style={[type.meta, { color: theme.her }]}>
                  {ROLE_LABEL[item.role] ?? item.role}
                  {nameOf(item) ? ` · ${nameOf(item)}` : ''}
                </Text>
                <Text style={[type.meta, { color: theme.text3 }]}>{formatChatTime(item.ts)}</Text>
              </View>
              <Text style={[type.body, { color: theme.text }]} numberOfLines={3}>
                {item.text}
              </Text>
              <View style={styles.actions}>
                <Pressable
                  onPress={() => removeFavorite(item)}
                  hitSlop={8}
                  accessibilityRole="button"
                  accessibilityLabel="取消收藏"
                  style={styles.action}
                >
                  <Ionicons name="star" size={17} color={theme.her} />
                  <Text style={[type.meta, { color: theme.her }]}>已收藏</Text>
                </Pressable>
                {item.character_id ? (
                  <Pressable
                    onPress={() => jumpToThread(item)}
                    hitSlop={8}
                    accessibilityRole="button"
                    accessibilityLabel="跳转会话"
                    style={styles.action}
                  >
                    <Ionicons name="chatbubble-outline" size={17} color={theme.brand} />
                    <Text style={[type.meta, { color: theme.brand }]}>查看对话</Text>
                  </Pressable>
                ) : null}
              </View>
            </Pressable>
          ))}
        </ScrollView>
      )}
    </View>
  );
}

const styles = StyleSheet.create({
  root: { flex: 1 },
  card: {
    marginHorizontal: space.lg,
    marginBottom: space.md,
    padding: space.md,
    borderRadius: radius.card,
    borderWidth: StyleSheet.hairlineWidth,
    gap: space.xs,
  },
  head: { flexDirection: 'row', justifyContent: 'space-between' },
  actions: { flexDirection: 'row', gap: space.lg, marginTop: space.xs },
  action: { flexDirection: 'row', alignItems: 'center', gap: space.xs },
});
