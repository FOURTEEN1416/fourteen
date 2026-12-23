/**
 * 消息页下拉小程序托盘（全屏宽顶部抽屉）。
 *
 * 形态：从顶部贴合展开的完整抽屉，覆盖屏幕主要上部区域，背后列表由均匀遮罩压暗；
 * 面板为不透明纸感分层（surfaceRaised + 柔和阴影），顶部有拖拽把手与关闭指示。
 *
 * 交互：
 *  - 托盘搜索框独立状态 `trayQuery`，只过滤市场 / 小程序条目，不污染页顶会话搜索；
 *  - 「最近使用」按统一视觉解析渲染；「推荐小程序」先按语义桶去重挑选，
 *    带可拉起深链的直接启动并记最近使用，其余直达市场详情视图；
 *  - 把手 / 顶部条支持下拉跟手，松手过阈值或甩动够快则收起，否则回弹；
 *  - 市场索引经 `getCachedMarketIndex` 短 TTL 复用，不在 recent 变化时重拉。
 */

import React, { useEffect, useMemo, useRef, useState } from 'react';
import {
  Animated,
  Dimensions,
  Image,
  PanResponder,
  Pressable,
  StyleSheet,
  Text,
  TextInput,
  View,
} from 'react-native';
import { Ionicons } from '@expo/vector-icons';

import type { MarketItem } from '../../api/marketApi';
import { getCachedMarketIndex } from '../../api/marketApi';
import { appVisualDistinct } from '../market/vm';
import type { RecentApp } from '../market/recentApps';
import { RECENT_LIMIT } from '../market/recentApps';
import { localizedText } from '../market/filter';
import { useApp } from '../../store/appStore';
import { useSystemReduceMotion } from '../../lib/a11y';
import { useTheme } from '../../theme/ThemeProvider';
import { hairline, radius, shadow, space } from '../../theme/tokens';
import {
  PULL_CLOSE_THRESHOLD,
  panVelocityDpPerSec,
  pickRecommendations,
  visibleRecent,
} from './tray';

interface MessagesTrayProps {
  recent: RecentApp[];
  onLaunch: (app: RecentApp) => void;
  /** 直达某条目在市场的详情视图（无深链可拉起时走这里）。 */
  onOpenDetail: (id: string) => void;
  onOpenMarket: (q: string) => void;
  onClose: () => void;
}

const GRID_COLUMNS = 4;
const PANEL_HEIGHT_RATIO = 0.78;
/** 顶部抽屉入场初始位移（负值从屏幕上方滑入到 0，符合向下垂帘方向）。 */
const ENTER_OFFSET = -36;

type TrayCellInput = {
  id: string;
  title: string;
  kind: string;
  icon?: string;
  launch_uri: string;
  recent?: boolean;
};

/** 仅真正可拉起的深链（launch_uri / install.scheme）直接启动；homepage 网页地址不抢占详情页。 */
export function trayItemLaunchUri(item: MarketItem): string {
  if (item.launch_uri?.trim()) return item.launch_uri.trim();
  if (item.install?.scheme) return `${item.install.scheme}://${item.install.host || 'open'}`;
  return '';
}

function buildGridCells(entries: TrayCellInput[]) {
  const used = new Set<string>();
  return entries.map((e) => {
    const remoteIcon = e.icon && /^https?:\/\//i.test(e.icon) ? e.icon : undefined;
    const visual = appVisualDistinct(e, used, { recent: e.recent });
    used.add(visual.icon);
    return { ...e, remoteIcon, visual };
  });
}

type IconName = React.ComponentProps<typeof Ionicons>['name'];

/** 搜索框命中标题 / 描述 / 作者 / id。 */
function matchesQuery(item: MarketItem, q: string): boolean {
  const needle = q.trim().toLowerCase();
  if (!needle) return true;
  const haystack = [
    localizedText(item.title),
    localizedText(item.summary),
    item.author || '',
    item.id,
  ]
    .join(' ')
    .toLowerCase();
  return haystack.includes(needle);
}

export default function MessagesTray({
  recent,
  onLaunch,
  onOpenDetail,
  onOpenMarket,
  onClose,
}: MessagesTrayProps) {
  const { theme, type } = useTheme();
  const reduceMotion = useApp((s) => s.settings.reduce_motion) || useSystemReduceMotion();

  const [trayQuery, setTrayQuery] = useState('');
  const [items, setItems] = useState<MarketItem[]>([]);

  const fade = useRef(new Animated.Value(0)).current;
  const slide = useRef(new Animated.Value(ENTER_OFFSET)).current;
  const drag = useRef(new Animated.Value(0)).current;

  const panelHeight = Math.round(Dimensions.get('window').height * PANEL_HEIGHT_RATIO);

  // 市场索引短 TTL 复用：托盘每次打开只拉一次，recent 变化不触发重拉。
  useEffect(() => {
    let alive = true;
    void (async () => {
      try {
        const res = await getCachedMarketIndex();
        if (alive) setItems(res.items ?? []);
      } catch {
        if (alive) setItems([]);
      }
    })();
    return () => {
      alive = false;
    };
  }, []);

  // 入场动效：减少动态效果时直接到位。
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

  const recentIds = useMemo(() => new Set(recent.map((r) => r.id)), [recent]);
  const recentItems = useMemo(() => visibleRecent(recent, RECENT_LIMIT), [recent]);
  const recommends = useMemo(
    () => pickRecommendations(items, recentIds, GRID_COLUMNS * 2),
    [items, recentIds],
  );

  const searched = useMemo(
    () => (trayQuery.trim() ? items.filter((it) => matchesQuery(it, trayQuery)) : []),
    [items, trayQuery],
  );

  // 把手：点按收起；上推跟手（橡皮筋阻尼），松手位移或上甩速度达标收起，下拉松手回弹。
  const pan = useRef(
    PanResponder.create({
      onStartShouldSetPanResponder: () => true,
      onMoveShouldSetPanResponder: (_, g) => Math.abs(g.dy) > 6,
      onPanResponderMove: (_, g) => {
        drag.setValue(Math.max(-90, Math.min(110, g.dy)) * 0.55);
      },
      onPanResponderRelease: (_, g) => {
        const swipeUpDismiss =
          g.dy <= -PULL_CLOSE_THRESHOLD || panVelocityDpPerSec(g.vy) <= -420;
        if (swipeUpDismiss) {
          onClose();
          return;
        }
        Animated.spring(drag, { toValue: 0, friction: 11, tension: 110, useNativeDriver: true }).start();
      },
      onPanResponderTerminate: () => {
        Animated.spring(drag, { toValue: 0, friction: 11, tension: 110, useNativeDriver: true }).start();
      },
    }),
  ).current;

  const translateY = Animated.add(slide, drag);

  const searchedCells = useMemo(
    () =>
      buildGridCells(
        searched.map((it) => ({
          id: it.id,
          title: localizedText(it.title),
          kind: it.kind,
          icon: it.icon,
          launch_uri: trayItemLaunchUri(it),
        })),
      ),
    [searched],
  );
  const recentCells = useMemo(
    () =>
      buildGridCells(
        recentItems.map((app) => ({
          id: app.id,
          title: app.title,
          kind: app.kind,
          icon: app.icon,
          launch_uri: app.launch_uri || '',
          recent: true,
        })),
      ),
    [recentItems],
  );
  const recommendCells = useMemo(
    () =>
      buildGridCells(
        recommends.map((it) => ({
          id: it.id,
          title: localizedText(it.title),
          kind: it.kind,
          icon: it.icon,
          launch_uri: trayItemLaunchUri(it),
        })),
      ),
    [recommends],
  );

  const renderGridItem = (cell: ReturnType<typeof buildGridCells>[number]) => {
    return (
      <Pressable
        key={cell.id}
        onPress={() => (cell.launch_uri ? onLaunch(cell as unknown as RecentApp) : onOpenDetail(cell.id))}
        accessibilityRole="button"
        accessibilityLabel={cell.title}
        style={styles.gridItem}
      >
        {cell.remoteIcon ? (
          <Image source={{ uri: cell.remoteIcon }} style={styles.gridIconImage} />
        ) : (
          <View style={[styles.gridIcon, { backgroundColor: theme[cell.visual.bg] }]}>
            <Ionicons name={cell.visual.icon as IconName} size={20} color={theme[cell.visual.tint]} />
          </View>
        )}
        <Text style={[type.meta, styles.gridTitle, { color: theme.text }]} numberOfLines={1}>
          {cell.title}
        </Text>
      </Pressable>
    );
  };

  const searching = trayQuery.trim().length > 0;

  return (
    <View style={styles.root} accessibilityViewIsModal accessibilityLabel="小程序托盘，点遮罩或返回键收起">
      <Pressable
        style={[styles.backdrop, { backgroundColor: theme.overlay }]}
        onPress={onClose}
        accessibilityRole="button"
        accessibilityLabel="收起托盘"
      />
      <Animated.View
        style={[
          styles.panel,
          {
            height: panelHeight,
            backgroundColor: theme.surfaceRaised,
            borderColor: theme.line,
            ...shadow('card'),
            opacity: fade,
            transform: [{ translateY }],
          },
        ]}
      >
        {/* 拖拽把手：点按或上推收起，下拉橡皮筋回弹 */}
        <Pressable
          {...pan.panHandlers}
          onPress={onClose}
          hitSlop={space.sm}
          accessibilityRole="button"
          accessibilityLabel="收起托盘"
          style={styles.handleWrap}
        >
          <View style={[styles.handle, { backgroundColor: theme.line }]} />
        </Pressable>

        {/* 搜索胶囊 + 全部入口 */}
        <View style={styles.searchRow}>
          <View style={[styles.search, { backgroundColor: theme.surface2, borderColor: theme.line }]}>
            <Ionicons name="search" size={17} color={theme.text3} />
            <TextInput
              value={trayQuery}
              onChangeText={setTrayQuery}
              placeholder="搜索小程序"
              placeholderTextColor={theme.text3}
              style={[styles.input, { color: theme.text }]}
              autoCorrect={false}
              returnKeyType="search"
            />
            {trayQuery ? (
              <Pressable
                onPress={() => setTrayQuery('')}
                accessibilityRole="button"
                accessibilityLabel="清空搜索"
                hitSlop={6}
              >
                <Ionicons name="close-circle" size={16} color={theme.text3} />
              </Pressable>
            ) : null}
          </View>
          <Pressable
            onPress={() => onOpenMarket(trayQuery)}
            accessibilityRole="button"
            accessibilityLabel="全部小程序"
            style={styles.allBtn}
          >
            <Text style={[type.meta, { color: theme.accent, fontWeight: '600' }]}>全部</Text>
            <Ionicons name="chevron-forward" size={14} color={theme.accent} />
          </Pressable>
        </View>

        {searching ? (
          <View style={styles.body}>
            {searched.length === 0 ? (
              <View style={styles.empty}>
                <Ionicons name="search-outline" size={26} color={theme.text3} />
                <Text style={[type.meta, { color: theme.text3, marginTop: space.sm }]}>
                  没找到相关小程序，换个关键词试试
                </Text>
              </View>
            ) : (
              <View style={styles.grid}>
                {searchedCells.map((cell) => renderGridItem(cell))}
              </View>
            )}
          </View>
        ) : (
          <View style={styles.body}>
            {recentItems.length > 0 ? (
              <>
                <Text style={[type.meta, styles.section, { color: theme.text3 }]}>最近使用的小程序</Text>
                <View style={styles.grid}>
                  {recentCells.map((cell) => renderGridItem(cell))}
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
                {recommendCells.map((cell) => renderGridItem(cell))}
              </View>
            )}
          </View>
        )}
      </Animated.View>
    </View>
  );
}

const styles = StyleSheet.create({
  root: { position: 'absolute', top: 0, left: 0, right: 0, bottom: 0, zIndex: 20 },
  backdrop: { position: 'absolute', top: 0, left: 0, right: 0, bottom: 0 },
  panel: {
    position: 'absolute',
    top: 0,
    left: 0,
    right: 0,
    borderWidth: hairline.width,
    borderBottomLeftRadius: radius.card,
    borderBottomRightRadius: radius.card,
    overflow: 'hidden',
  },
  body: { flex: 1, paddingHorizontal: space.md, paddingBottom: space.md },
  handleWrap: { alignSelf: 'center', paddingVertical: space.sm, paddingHorizontal: space.lg },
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
    minHeight: 44,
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
  empty: { flex: 1, alignItems: 'center', justifyContent: 'center', paddingVertical: space.huge },
});
