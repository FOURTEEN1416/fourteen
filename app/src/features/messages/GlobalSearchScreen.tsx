/**
 * 全局搜索页（1.8.0，路径 /search）：跨消息 / 角色 / 知识 / 动态分段聚合，
 * 点结果按返回 path 跳回对应线程或页面。
 */

import React, { useEffect, useRef, useState } from 'react';
import {
  Pressable,
  ScrollView,
  StyleSheet,
  Text,
  TextInput,
  View,
} from 'react-native';
import { Ionicons } from '@expo/vector-icons';

import { AppBar, EmptyState, ErrorState, Loading } from '../../components/ui';
import {
  createDebouncer,
  globalSearch,
  groupGlobalSearch,
  type GlobalSearchGroup,
  type GlobalSearchHit,
} from '../../api/chatManageApi';
import { useAppNavigate } from '../../navigation/appNavigate';
import { useTheme } from '../../theme/ThemeProvider';
import { radius, space } from '../../theme/tokens';

const SCOPE_LABEL: Record<string, string> = {
  messages: '消息',
  characters: '角色',
  knowledge: '知识',
  moments: '动态',
};

export default function GlobalSearchScreen({ onBack }: { onBack: () => void }) {
  const { theme, type } = useTheme();
  const go = useAppNavigate();
  const [query, setQuery] = useState('');
  const [groups, setGroups] = useState<GlobalSearchGroup[]>([]);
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
      setGroups([]);
      setError(null);
      return;
    }
    setLoading(true);
    setError(null);
    debouncer.current?.run(() => {
      void (async () => {
        try {
          const res = await globalSearch(q);
          setGroups(groupGlobalSearch(res.groups ?? []));
        } catch (err) {
          setError(err instanceof Error ? err.message : '搜索没成功');
          setGroups([]);
        } finally {
          setLoading(false);
        }
      })();
    });
  }, [query]);

  const openHit = (hit: GlobalSearchHit) => {
    if (hit.path) go(hit.path);
  };

  return (
    <View style={styles.root}>
      <AppBar title="搜索" onBack={onBack} />

      <View style={[styles.searchBox, { backgroundColor: theme.surface2, borderColor: theme.line }]}>
        <Ionicons name="search" size={15} color={theme.text3} />
        <TextInput
          value={query}
          onChangeText={setQuery}
          placeholder="搜索消息、角色、知识、动态"
          placeholderTextColor={theme.text3}
          style={[styles.input, { color: theme.text }]}
          returnKeyType="search"
          autoCorrect={false}
        />
      </View>

      <ScrollView keyboardShouldPersistTaps="handled">
        {loading ? <Loading label="正在搜索" /> : null}
        {error ? <ErrorState message={error} /> : null}

        {!loading && !error && query.trim() && groups.length === 0 ? (
          <EmptyState title="没有找到相关内容" description="换个关键词试试" />
        ) : null}
        {!query.trim() ? (
          <EmptyState title="全局搜索" description="输入关键词，跨消息 / 角色 / 知识 / 动态一起找" />
        ) : null}

        {groups.map((group) => (
          <View key={group.scope} style={styles.group}>
            <Text style={[type.eyebrow, { color: theme.text2, paddingHorizontal: space.lg }]}>
              {SCOPE_LABEL[group.scope] ?? group.scope}
            </Text>
            {group.items.map((hit) => (
              <Pressable
                key={hit.id}
                onPress={() => openHit(hit)}
                accessibilityRole="button"
                style={[styles.row, { backgroundColor: theme.surface, borderColor: theme.line }]}
              >
                <View style={styles.body}>
                  <Text style={[type.body, { color: theme.text }]} numberOfLines={1}>
                    {hit.title}
                  </Text>
                  <Text style={[type.meta, { color: theme.text3 }]} numberOfLines={2}>
                    {hit.snippet}
                  </Text>
                </View>
                <Ionicons name="chevron-forward" size={18} color={theme.text3} />
              </Pressable>
            ))}
          </View>
        ))}
      </ScrollView>
    </View>
  );
}

const styles = StyleSheet.create({
  root: { flex: 1 },
  searchBox: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: space.sm,
    marginHorizontal: space.lg,
    marginVertical: space.sm,
    height: 38,
    borderRadius: radius.input,
    borderWidth: StyleSheet.hairlineWidth,
    paddingHorizontal: space.md,
  },
  input: { flex: 1, fontSize: 14, paddingVertical: 0 },
  group: { marginTop: space.md },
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
  body: { flex: 1, minWidth: 0, gap: space.xxs },
});
