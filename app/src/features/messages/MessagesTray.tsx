/**
 * 消息页下拉托盘（指南 §4.1，小程序位）。
 *
 * - 搜索框：本地会话过滤 + 跳市场并带关键词；
 * - 「最近使用的小程序」横滑卡片：点按直接深链（显式操作，无二次确认）；
 * - 右上「全部」→ 全屏市场；空态不提任何具体应用。
 *
 * 托盘的展开 / 收起由消息页状态驱动；本组件只负责内容与交互。
 */

import React from 'react';
import { Pressable, ScrollView, StyleSheet, Text, TextInput, View } from 'react-native';
import { Ionicons } from '@expo/vector-icons';

import type { RecentApp } from '../market/recentApps';
import { useTheme } from '../../theme/ThemeProvider';
import { radius, space } from '../../theme/tokens';

interface MessagesTrayProps {
  query: string;
  onQueryChange: (q: string) => void;
  recent: RecentApp[];
  onLaunch: (app: RecentApp) => void;
  onOpenMarket: (q: string) => void;
  onClose: () => void;
}

export default function MessagesTray({
  query,
  onQueryChange,
  recent,
  onLaunch,
  onOpenMarket,
  onClose,
}: MessagesTrayProps) {
  const { theme, type } = useTheme();

  return (
    <View style={[styles.tray, { backgroundColor: theme.surface, borderColor: theme.line }]}>
      <View style={styles.topRow}>
        <View style={[styles.search, { backgroundColor: theme.surface2, borderColor: theme.line }]}>
          <Ionicons name="search" size={15} color={theme.text3} />
          <TextInput
            value={query}
            onChangeText={onQueryChange}
            placeholder="搜索会话或市场"
            placeholderTextColor={theme.text3}
            style={[styles.input, { color: theme.text }]}
            autoCorrect={false}
            returnKeyType="search"
          />
        </View>
        <Pressable
          onPress={() => onOpenMarket(query)}
          accessibilityRole="button"
          accessibilityLabel="全部"
          style={styles.allBtn}
        >
          <Text style={[type.meta, { color: theme.accent, fontWeight: '600' }]}>全部</Text>
        </Pressable>
        <Pressable onPress={onClose} hitSlop={8} accessibilityRole="button" accessibilityLabel="收起托盘">
          <Ionicons name="chevron-up" size={20} color={theme.text3} />
        </Pressable>
      </View>

      <Text style={[type.meta, styles.section, { color: theme.text3 }]}>最近使用的小程序</Text>

      {recent.length === 0 ? (
        <Text style={[type.meta, styles.empty, { color: theme.text3 }]}>
          还没有最近使用的小程序，去市场看看
        </Text>
      ) : (
        <ScrollView horizontal showsHorizontalScrollIndicator={false} contentContainerStyle={styles.recentRow}>
          {recent.map((app) => (
            <Pressable
              key={app.id}
              onPress={() => onLaunch(app)}
              accessibilityRole="button"
              accessibilityLabel={app.title}
              style={[styles.recentCard, { backgroundColor: theme.surface2, borderColor: theme.line }]}
            >
              <View style={[styles.recentIcon, { backgroundColor: theme.accentSoft }]}>
                <Ionicons name="grid-outline" size={17} color={theme.accent} />
              </View>
              <Text style={[type.meta, styles.recentTitle, { color: theme.text }]} numberOfLines={1}>
                {app.title}
              </Text>
            </Pressable>
          ))}
        </ScrollView>
      )}
    </View>
  );
}

const styles = StyleSheet.create({
  tray: {
    marginHorizontal: space.sm,
    marginBottom: space.sm,
    padding: space.md,
    borderRadius: radius.card,
    borderWidth: StyleSheet.hairlineWidth,
    gap: space.sm,
  },
  topRow: { flexDirection: 'row', alignItems: 'center', gap: space.sm },
  search: {
    flex: 1,
    height: 32,
    borderRadius: 6,
    borderWidth: StyleSheet.hairlineWidth,
    flexDirection: 'row',
    alignItems: 'center',
    gap: 6,
    paddingHorizontal: 10,
  },
  input: { flex: 1, fontSize: 14, paddingVertical: 0 },
  allBtn: { paddingHorizontal: 4 },
  section: { fontSize: 12, letterSpacing: 0.6 },
  empty: { fontSize: 13, paddingVertical: space.sm },
  recentRow: { gap: space.sm, paddingVertical: space.xs },
  recentCard: {
    width: 88,
    padding: space.sm,
    borderRadius: radius.sm,
    borderWidth: StyleSheet.hairlineWidth,
    alignItems: 'center',
    gap: 6,
  },
  recentIcon: {
    width: 34,
    height: 34,
    borderRadius: radius.sm,
    alignItems: 'center',
    justifyContent: 'center',
  },
  recentTitle: { fontSize: 12, textAlign: 'center' },
});
