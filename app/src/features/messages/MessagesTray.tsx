/**
 * 消息页下拉托盘（指南 §4.1，小程序位）。
 *
 * 形态：从消息页顶部下拉出来的浮层面板——顶部把手、大搜索胶囊、
 * 4 列「最近使用的小程序」网格（≤8）、精致空态；淡入 + 上滑轻量动效，
 * 尊重系统 / 应用内「减少动效」。
 *
 * - 搜索框：本地会话过滤 + 跳市场并带关键词；
 * - 点按最近使用条目直接深链（显式操作，无二次确认）；
 * - 右上「全部」→ 全屏市场；空态不提任何具体应用。
 *
 * 托盘的展开 / 收起由消息页状态驱动；本组件只负责内容与交互。
 */

import React, { useEffect, useRef } from 'react';
import {
  Animated,
  Easing,
  Pressable,
  StyleSheet,
  Text,
  TextInput,
  View,
} from 'react-native';
import { Ionicons } from '@expo/vector-icons';

import type { RecentApp } from '../market/recentApps';
import { RECENT_LIMIT } from '../market/recentApps';
import { useApp } from '../../store/appStore';
import { useSystemReduceMotion } from '../../lib/a11y';
import { useTheme } from '../../theme/ThemeProvider';
import { hairline, motion, radius, shadow, space } from '../../theme/tokens';
import { visibleRecent } from './tray';

interface MessagesTrayProps {
  query: string;
  onQueryChange: (q: string) => void;
  recent: RecentApp[];
  onLaunch: (app: RecentApp) => void;
  onOpenMarket: (q: string) => void;
  onClose: () => void;
}

const GRID_COLUMNS = 4;
const ENTER_OFFSET = 12;

export default function MessagesTray({
  query,
  onQueryChange,
  recent,
  onLaunch,
  onOpenMarket,
  onClose,
}: MessagesTrayProps) {
  const { theme, type } = useTheme();
  const reduceMotion = useApp((s) => s.settings.reduce_motion) || useSystemReduceMotion();

  const fade = useRef(new Animated.Value(0)).current;
  const slide = useRef(new Animated.Value(ENTER_OFFSET)).current;

  useEffect(() => {
    if (reduceMotion) {
      fade.setValue(1);
      slide.setValue(0);
      return;
    }
    fade.setValue(0);
    slide.setValue(ENTER_OFFSET);
    Animated.parallel([
      Animated.timing(fade, {
        toValue: 1,
        duration: motion.fast,
        easing: Easing.out(Easing.cubic),
        useNativeDriver: true,
      }),
      Animated.timing(slide, {
        toValue: 0,
        duration: motion.base,
        easing: Easing.out(Easing.cubic),
        useNativeDriver: true,
      }),
    ]).start();
  }, [reduceMotion, fade, slide]);

  const items = visibleRecent(recent, RECENT_LIMIT);

  return (
    <Animated.View
      style={[
        styles.panel,
        {
          backgroundColor: theme.surfaceRaised,
          borderColor: theme.line,
          ...shadow('card'),
          opacity: fade,
          transform: [{ translateY: slide }],
        },
      ]}
    >
      {/* 下拉把手：点按收起 */}
      <Pressable
        onPress={onClose}
        hitSlop={space.sm}
        accessibilityRole="button"
        accessibilityLabel="收起托盘"
        style={styles.handleWrap}
      >
        <View style={[styles.handle, { backgroundColor: theme.line }]} />
      </Pressable>

      {/* 大搜索胶囊 + 全部入口 */}
      <View style={styles.searchRow}>
        <View style={[styles.search, { backgroundColor: theme.surface2, borderColor: theme.line }]}>
          <Ionicons name="search" size={17} color={theme.text3} />
          <TextInput
            value={query}
            onChangeText={onQueryChange}
            placeholder="搜索会话或小程序"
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
      </View>

      <Text style={[type.meta, styles.section, { color: theme.text3 }]}>最近使用的小程序</Text>

      {items.length === 0 ? (
        <View style={styles.empty}>
          <View style={[styles.emptyIcon, { backgroundColor: theme.accentSoft }]}>
            <Ionicons name="apps-outline" size={22} color={theme.accent} />
          </View>
          <Text style={[type.meta, styles.emptyText, { color: theme.text2 }]}>
            还没有最近使用的小程序
          </Text>
          <Text style={[type.meta, styles.emptyHint, { color: theme.text3 }]}>
            去市场看看有什么好用的
          </Text>
          <Pressable
            onPress={() => onOpenMarket('')}
            accessibilityRole="button"
            accessibilityLabel="浏览市场"
            style={[styles.emptyBtn, { borderColor: theme.accent, backgroundColor: theme.accentSoft }]}
          >
            <Text style={[type.meta, { color: theme.accent, fontWeight: '600' }]}>浏览市场</Text>
          </Pressable>
        </View>
      ) : (
        <View style={styles.grid}>
          {items.map((app) => (
            <Pressable
              key={app.id}
              onPress={() => onLaunch(app)}
              accessibilityRole="button"
              accessibilityLabel={app.title}
              style={styles.gridItem}
            >
              <View style={[styles.gridIcon, { backgroundColor: theme.accentSoft }]}>
                <Ionicons name="grid-outline" size={20} color={theme.accent} />
              </View>
              <Text
                style={[type.meta, styles.gridTitle, { color: theme.text }]}
                numberOfLines={1}
              >
                {app.title}
              </Text>
            </Pressable>
          ))}
        </View>
      )}
    </Animated.View>
  );
}

const styles = StyleSheet.create({
  panel: {
    paddingHorizontal: space.md,
    paddingTop: space.xs,
    paddingBottom: space.lg,
    borderWidth: hairline.width,
    borderTopWidth: 0,
    borderBottomLeftRadius: radius.card,
    borderBottomRightRadius: radius.card,
    gap: space.xs,
  },
  handleWrap: { alignSelf: 'center', paddingVertical: space.xs, paddingHorizontal: space.lg },
  handle: { width: 36, height: 4, borderRadius: radius.pill },
  searchRow: { flexDirection: 'row', alignItems: 'center', gap: space.sm },
  search: {
    flex: 1,
    height: 44,
    borderRadius: radius.pill,
    borderWidth: hairline.width,
    flexDirection: 'row',
    alignItems: 'center',
    gap: 8,
    paddingHorizontal: 14,
  },
  input: { flex: 1, fontSize: 15, paddingVertical: 0 },
  allBtn: { paddingHorizontal: space.xs, paddingVertical: space.sm },
  section: { fontSize: 12, letterSpacing: 0.6, marginTop: space.sm, marginBottom: space.xs },
  empty: { alignItems: 'center', paddingVertical: space.lg, gap: space.xs },
  emptyIcon: {
    width: 52,
    height: 52,
    borderRadius: radius.card,
    alignItems: 'center',
    justifyContent: 'center',
    marginBottom: space.xs,
  },
  emptyText: { fontSize: 14 },
  emptyHint: { fontSize: 12 },
  emptyBtn: {
    marginTop: space.sm,
    paddingHorizontal: space.lg,
    paddingVertical: space.sm,
    borderRadius: radius.pill,
    borderWidth: hairline.width,
  },
  grid: { flexDirection: 'row', flexWrap: 'wrap', paddingTop: space.xs },
  gridItem: {
    width: `${100 / GRID_COLUMNS}%`,
    alignItems: 'center',
    paddingVertical: space.sm,
    gap: 6,
  },
  gridIcon: {
    width: 48,
    height: 48,
    borderRadius: radius.card,
    alignItems: 'center',
    justifyContent: 'center',
  },
  gridTitle: { fontSize: 12, textAlign: 'center', paddingHorizontal: space.xs },
});
