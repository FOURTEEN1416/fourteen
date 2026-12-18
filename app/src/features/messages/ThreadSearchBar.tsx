/**
 * 线程内搜索条（1.8.0）：聊天页顶部搜索，250ms 防抖拉服务端命中，
 * 点结果回列表定位并高亮该气泡（定位 / 高亮由壳层与 MessageList 完成）。
 */

import React, { useEffect, useRef, useState } from 'react';
import {
  ActivityIndicator,
  Pressable,
  ScrollView,
  StyleSheet,
  Text,
  TextInput,
  View,
} from 'react-native';
import { Ionicons } from '@expo/vector-icons';

import {
  createDebouncer,
  searchThreadMessages,
  type ThreadSearchHit,
} from '../../api/chatManageApi';
import { formatChatTime } from '../../lib/chatTime';
import { useTheme } from '../../theme/ThemeProvider';
import { radius, space } from '../../theme/tokens';

const ROLE_LABEL: Record<string, string> = { user: '我', character: '对方', system: '系统' };

interface ThreadSearchBarProps {
  cid: string;
  onClose: () => void;
  onLocate: (hit: ThreadSearchHit) => void;
}

export function ThreadSearchBar({ cid, onClose, onLocate }: ThreadSearchBarProps) {
  const { theme, type } = useTheme();
  const [query, setQuery] = useState('');
  const [hits, setHits] = useState<ThreadSearchHit[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const debouncer = useRef<ReturnType<typeof createDebouncer> | null>(null);

  useEffect(() => {
    debouncer.current = createDebouncer(250);
    return () => debouncer.current?.cancel();
  }, []);

  useEffect(() => {
    const q = query.trim();
    if (!q) {
      setHits([]);
      setError(null);
      return;
    }
    setLoading(true);
    setError(null);
    debouncer.current?.run(() => {
      void (async () => {
        try {
          const res = await searchThreadMessages(cid, q, 20);
          setHits(res.items);
        } catch (err) {
          setError(err instanceof Error ? err.message : '搜索没成功');
          setHits([]);
        } finally {
          setLoading(false);
        }
      })();
    });
  }, [query, cid]);

  return (
    <View style={[styles.panel, { backgroundColor: theme.surfaceRaised, borderBottomColor: theme.hair }]}>
      <View style={[styles.searchRow, { backgroundColor: theme.surface2, borderColor: theme.line }]}>
        <Ionicons name="search" size={15} color={theme.text3} />
        <TextInput
          value={query}
          onChangeText={setQuery}
          placeholder="搜索这段聊天"
          placeholderTextColor={theme.text3}
          style={[styles.input, { color: theme.text }]}
          returnKeyType="search"
          autoCorrect={false}
        />
        <Pressable onPress={onClose} hitSlop={8} accessibilityRole="button" accessibilityLabel="关闭搜索">
          <Ionicons name="close" size={20} color={theme.text3} />
        </Pressable>
      </View>

      <ScrollView style={styles.results} keyboardShouldPersistTaps="handled">
        {loading ? <ActivityIndicator style={styles.busy} color={theme.accent} /> : null}
        {error ? (
          <Text style={[type.meta, { color: theme.danger, textAlign: 'center', paddingVertical: space.md }]}>
            {error}
          </Text>
        ) : null}
        {!loading && !error && query.trim() && hits.length === 0 ? (
          <Text style={[type.meta, { color: theme.text3, textAlign: 'center', paddingVertical: space.md }]}>
            没有找到相关消息
          </Text>
        ) : null}
        {!query.trim() ? (
          <Text style={[type.meta, { color: theme.text3, textAlign: 'center', paddingVertical: space.md }]}>
            输入关键词搜索这段聊天记录
          </Text>
        ) : null}

        {hits.map((hit) => (
          <Pressable
            key={hit.message_id}
            onPress={() => onLocate(hit)}
            accessibilityRole="button"
            style={styles.resultRow}
          >
            <View style={styles.resultHead}>
              <Text style={[type.meta, { color: theme.her }]}>{ROLE_LABEL[hit.role] ?? hit.role}</Text>
              <Text style={[type.meta, { color: theme.text3 }]}>{formatChatTime(hit.ts)}</Text>
            </View>
            <Text style={[type.body, { color: theme.text }]} numberOfLines={2}>
              {hit.snippet}
            </Text>
          </Pressable>
        ))}
      </ScrollView>
    </View>
  );
}

const styles = StyleSheet.create({
  panel: { borderBottomWidth: StyleSheet.hairlineWidth },
  searchRow: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: space.sm,
    marginHorizontal: space.md,
    marginTop: space.sm,
    height: 36,
    borderRadius: radius.input,
    borderWidth: StyleSheet.hairlineWidth,
    paddingHorizontal: space.md,
  },
  input: { flex: 1, fontSize: 14, paddingVertical: 0 },
  results: { maxHeight: 220 },
  busy: { paddingVertical: space.md },
  resultRow: { paddingVertical: space.sm, paddingHorizontal: space.md, gap: space.xxs },
  resultHead: { flexDirection: 'row', justifyContent: 'space-between', marginBottom: space.xxs },
});
