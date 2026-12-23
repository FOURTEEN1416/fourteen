/**
 * 消息页下拉托盘（指南 §4.1，小程序位）。
 *
 * 形态：从消息页顶部下拉出来的一张不透明浮纸——实色纸面 + 柔和纸感渐变、
 * 软阴影与圆润边角，不透出背后列表文字；头部为下拉把手 + 大搜索胶囊（可清空）
 * + 全部入口；「最近使用」4 列网格（≤8，无记录整块隐藏）；「推荐小程序」
 * 取自真实市场索引，按语义桶映射图标与纸感底色；失败 / 为空降级为一行引导。
 *
 * - 搜索框：本地会话过滤 + 跳市场并带关键词；
 * - 点按最近使用条目直接深链（显式操作，无二次确认）；
 * - 右上「全部」→ 全屏市场；不点名任何具体应用。
 *
 * 托盘的展开 / 收起由消息页状态驱动；本组件只负责内容与交互。
 */

import React, { useEffect, useRef, useState } from 'react';
import {
  Animated,
  Dimensions,
  Image,
  Pressable,
  StyleSheet,
  Text,
  TextInput,
  View,
} from 'react-native';
import { Ionicons } from '@expo/vector-icons';
import { LinearGradient } from 'expo-linear-gradient';

import type { MarketItem } from '../../api/marketApi';
import { getMarketIndex } from '../../api/marketApi';
import type { RecentApp } from '../market/recentApps';
import { RECENT_LIMIT } from '../market/recentApps';
import { localizedText } from '../market/filter';
import { useApp } from '../../store/appStore';
import { useSystemReduceMotion } from '../../lib/a11y';
import { useTheme } from '../../theme/ThemeProvider';
import type { Theme } from '../../theme/tokens';
import { hairline, radius, shadow, space } from '../../theme/tokens';
import {
  pickRecommendations,
  recommendBucket,
  visibleRecent,
  type RecommendBucket,
} from './tray';

interface MessagesTrayProps {
  query: string;
  onQueryChange: (q: string) => void;
  recent: RecentApp[];
  onLaunch: (app: RecentApp) => void;
  onOpenMarket: (q: string) => void;
  onClose: () => void;
  /** 下拉跟手位移（dp），由消息页 onScroll 驱动；缺省用内部 ref。 */
  pullOffset?: Animated.Value;
}

interface RecommendVM {
  id: string;
  title: string;
  icon?: string;
  bucket: RecommendBucket;
}

const GRID_COLUMNS = 4;
const ENTER_OFFSET = 14;
const MAX_PANEL_HEIGHT = Math.round(Dimensions.get('window').height * 0.64);

type IconName = React.ComponentProps<typeof Ionicons>['name'];

/** 语义桶 → 图标 / 前景色 / 容器底色（全部取 theme tokens，不硬编码色值）。 */
const BUCKET_STYLE: Record<RecommendBucket, { icon: IconName; tint: keyof Theme; bg: keyof Theme }> = {
  alarm: { icon: 'alarm-outline', tint: 'warning', bg: 'accentSoft' },
  study: { icon: 'book-outline', tint: 'success', bg: 'surface2' },
  link: { icon: 'link-outline', tint: 'accent', bg: 'brandSoft' },
  doc: { icon: 'document-outline', tint: 'her', bg: 'surfaceAlt' },
  star: { icon: 'star-outline', tint: 'her', bg: 'accentSoft' },
  grid: { icon: 'grid-outline', tint: 'accent', bg: 'accentSoft' },
};

export default function MessagesTray({
  query,
  onQueryChange,
  recent,
  onLaunch,
  onOpenMarket,
  onClose,
  pullOffset,
}: MessagesTrayProps) {
  const { theme, type } = useTheme();
  const reduceMotion = useApp((s) => s.settings.reduce_motion) || useSystemReduceMotion();

  const fade = useRef(new Animated.Value(0)).current;
  const slide = useRef(new Animated.Value(ENTER_OFFSET)).current;
  const pullFallback = useRef(new Animated.Value(0)).current;
  const pull = pullOffset ?? pullFallback;

  const [recommends, setRecommends] = useState<RecommendVM[]>([]);

  // 推荐区：拉真实市场索引，排除最近使用；失败 / 为空交界面降级引导。
  useEffect(() => {
    let alive = true;
    void (async () => {
      try {
        const res = await getMarketIndex();
        const recentIds = new Set(recent.map((r) => r.id));
        const picks = pickRecommendations(res.items ?? [], recentIds, GRID_COLUMNS);
        if (!alive) return;
        setRecommends(
          picks.map((p: MarketItem) => ({
            id: p.id,
            title: localizedText(p.title),
            icon: p.icon,
            bucket: recommendBucket(p),
          })),
        );
      } catch {
        if (alive) setRecommends([]);
      }
    })();
    return () => {
      alive = false;
    };
  }, [recent]);

  useEffect(() => {
    if (reduceMotion) {
      fade.setValue(1);
      slide.setValue(0);
      return;
    }
    fade.setValue(0);
    slide.setValue(ENTER_OFFSET);
    Animated.parallel([
      Animated.spring(fade, { toValue: 1, friction: 12, tension: 90, useNativeDriver: true }),
      Animated.spring(slide, { toValue: 0, friction: 9, tension: 100, useNativeDriver: true }),
    ]).start();
  }, [reduceMotion, fade, slide]);

  const items = visibleRecent(recent, RECENT_LIMIT);
  const translateY = Animated.add(slide, pull);
  const scale = reduceMotion
    ? 1
    : pull.interpolate({ inputRange: [0, 80], outputRange: [1, 0.97], extrapolate: 'clamp' });

  return (
    <Animated.View
      style={[
        styles.panel,
        {
          backgroundColor: theme.surfaceRaised,
          borderColor: theme.line,
          ...shadow('card'),
          opacity: fade,
          transform: [{ translateY }, { scale }],
        },
      ]}
    >
      <LinearGradient colors={[theme.surface, theme.surfaceRaised]} style={styles.gradient}>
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
            {query ? (
              <Pressable
                onPress={() => onQueryChange('')}
                accessibilityRole="button"
                accessibilityLabel="清空搜索"
                hitSlop={6}
              >
                <Ionicons name="close-circle" size={16} color={theme.text3} />
              </Pressable>
            ) : null}
          </View>
          <Pressable
            onPress={() => onOpenMarket(query)}
            accessibilityRole="button"
            accessibilityLabel="全部"
            style={styles.allBtn}
          >
            <Text style={[type.meta, { color: theme.accent, fontWeight: '600' }]}>全部</Text>
            <Ionicons name="chevron-forward" size={14} color={theme.accent} />
          </Pressable>
        </View>

        {items.length > 0 ? (
          <>
            <Text style={[type.meta, styles.section, { color: theme.text3 }]}>最近使用的小程序</Text>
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
          </>
        ) : null}

        <Text style={[type.meta, styles.section, { color: theme.text3 }]}>推荐小程序</Text>
        {recommends.length === 0 ? (
          <Pressable
            onPress={() => onOpenMarket('')}
            accessibilityRole="button"
            accessibilityLabel="去市场逛逛"
            style={styles.guideRow}
          >
            <View style={[styles.guideIcon, { backgroundColor: theme.accentSoft }]}>
              <Ionicons name="apps-outline" size={18} color={theme.accent} />
            </View>
            <Text style={[type.meta, styles.guideText, { color: theme.text2 }]}>
              去市场逛逛，发现更多好用的小程序
            </Text>
            <Ionicons name="chevron-forward" size={14} color={theme.text3} />
          </Pressable>
        ) : (
          <View style={styles.grid}>
            {recommends.map((rec) => {
              const visual = BUCKET_STYLE[rec.bucket];
              return (
                <Pressable
                  key={rec.id}
                  onPress={() => onOpenMarket(rec.title)}
                  accessibilityRole="button"
                  accessibilityLabel={rec.title}
                  style={styles.gridItem}
                >
                  {rec.icon ? (
                    <Image source={{ uri: rec.icon }} style={styles.gridIconImage} />
                  ) : (
                    <View style={[styles.gridIcon, { backgroundColor: theme[visual.bg] }]}>
                      <Ionicons name={visual.icon} size={19} color={theme[visual.tint]} />
                    </View>
                  )}
                  <Text
                    style={[type.meta, styles.gridTitle, { color: theme.text }]}
                    numberOfLines={1}
                  >
                    {rec.title}
                  </Text>
                </Pressable>
              );
            })}
          </View>
        )}
      </LinearGradient>
    </Animated.View>
  );
}

const styles = StyleSheet.create({
  panel: {
    borderRadius: radius.card,
    borderWidth: hairline.width,
    overflow: 'hidden',
    maxHeight: MAX_PANEL_HEIGHT,
  },
  gradient: {
    paddingHorizontal: space.md,
    paddingTop: space.xs,
    paddingBottom: space.md,
  },
  handleWrap: { alignSelf: 'center', paddingVertical: space.xs, paddingHorizontal: space.lg },
  handle: { width: 36, height: 4, borderRadius: radius.pill },
  searchRow: { flexDirection: 'row', alignItems: 'center', gap: space.sm },
  search: {
    flex: 1,
    height: 42,
    borderRadius: radius.pill,
    borderWidth: hairline.width,
    flexDirection: 'row',
    alignItems: 'center',
    gap: 8,
    paddingHorizontal: 12,
  },
  input: { flex: 1, fontSize: 15, paddingVertical: 0 },
  allBtn: { flexDirection: 'row', alignItems: 'center', gap: 2, paddingHorizontal: space.xs, paddingVertical: space.sm },
  section: { fontSize: 12, letterSpacing: 0.6, marginTop: space.sm, marginBottom: space.xs },
  grid: { flexDirection: 'row', flexWrap: 'wrap' },
  gridItem: {
    width: `${100 / GRID_COLUMNS}%`,
    alignItems: 'center',
    paddingVertical: space.xs,
    gap: 6,
  },
  gridIcon: {
    width: 46,
    height: 46,
    borderRadius: radius.card,
    alignItems: 'center',
    justifyContent: 'center',
  },
  gridIconImage: { width: 46, height: 46, borderRadius: radius.card },
  gridTitle: { fontSize: 12, textAlign: 'center', paddingHorizontal: space.xs },
  guideRow: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: space.sm,
    paddingVertical: space.sm,
    paddingHorizontal: space.sm,
  },
  guideIcon: {
    width: 36,
    height: 36,
    borderRadius: radius.card,
    alignItems: 'center',
    justifyContent: 'center',
  },
  guideText: { flex: 1, fontSize: 13 },
});
