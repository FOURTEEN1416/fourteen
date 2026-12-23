/**
 * 消息页：统一会话列表（单聊 + 多人）。
 *
 * 数据只取 bootstrap（useApp）：conversations 为单聊，groups 为多人；
 * 搜索为本地过滤；下拉手势留给小程序托盘，错误态通过重试入口重取 bootstrap。
 * 行点击进 `/chat/{cid}` 或 `/group/{room}`，
 * 长按弹出操作表（置顶 / 免打扰 / 删除），状态先落本地。
 * 多人用叠头像区分，不再单独分区；最后消息时间按真实最后事件时间。
 */

import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useFocusEffect } from '@react-navigation/native';
import { Ionicons } from '@expo/vector-icons';
import {
  Animated,
  BackHandler,
  Linking,
  PanResponder,
  Pressable,
  ScrollView,
  StyleSheet,
  Text,
  TextInput,
  View,
} from 'react-native';

import { InfoCardPortrait } from '../../components/InfoCard';
import {
  Badge,
  EmptyState,
  ErrorState,
  PrimaryButton,
  Screen,
  Skeleton,
} from '../../components/ui';
import { formatChatTime } from '../../lib/chatTime';
import { usePortrait } from '../../lib/portrait';
import { DEFAULT_PREF, loadPrefs, setPref, type PrefsMap } from '../../lib/threadPrefs';
import { useAppNavigate } from '../../navigation/appNavigate';
import { useApp } from '../../store/appStore';
import type { CharacterSummary } from '../../shared/contracts';
import { useTheme } from '../../theme/ThemeProvider';
import { radius, rowH, serifFamily, space } from '../../theme/tokens';
import { ActionSheet, type SheetAction } from './ActionSheet';
import { PlusMenu } from './PlusMenu';
import { PortraitAvatar } from './PortraitAvatar';
import MessagesTray from './MessagesTray';
import { PULL_OPEN_THRESHOLD, panVelocityDpPerSec, resolvePullRelease, shouldCaptureTopPull } from './tray';
import { buildPlusMenuItems, type PlusMenuItem } from './plusMenuConfig';
import { loadRecentApps, recordRecentApp, type RecentApp } from '../market/recentApps';

/** 列表行视图模型（单聊 / 多人归一）。 */
interface Row {
  key: string;
  kind: 'direct' | 'group';
  /** 跳转用 id：单聊为角色 id，多人为房间 id */
  route: string;
  title: string;
  subtitle: string;
  ts: number;
  unread: number;
  pinned: boolean;
  avatarId: string;
  stack: string[];
}

export default function MessagesScreen() {
  const go = useAppNavigate();
  const { theme, type } = useTheme();
  const boot = useApp((s) => s.boot);
  const lastError = useApp((s) => s.lastError);
  const refresh = useApp((s) => s.refresh);
  const features = useApp((s) => s.features);

  // 从聊天返回时静默重取 bootstrap，让最后一句和时间立刻更新；1.2s 内不重复打接口。
  const lastFocusRefresh = useRef(0);
  useFocusEffect(
    useCallback(() => {
      const now = Date.now();
      if (now - lastFocusRefresh.current < 1200) return;
      lastFocusRefresh.current = now;
      void refresh();
    }, [refresh]),
  );

  const [query, setQuery] = useState('');
  const [activeKey, setActiveKey] = useState<string | null>(null);
  const [toast, setToast] = useState<string | null>(null);
  const [menuOpen, setMenuOpen] = useState(false);
  const [trayOpen, setTrayOpen] = useState(false);
  const [recent, setRecent] = useState<RecentApp[]>([]);

  // 会话偏好：置顶 / 免打扰 / 删除。落 expo-sqlite（Web 落 localStorage），重启后仍然生效。
  const [prefs, setPrefs] = useState<PrefsMap>({});
  const toastTimer = useRef<ReturnType<typeof setTimeout> | null>(null);

  useEffect(() => {
    let alive = true;
    void loadPrefs().then((loaded) => {
      if (alive) setPrefs(loaded);
    });
    return () => {
      alive = false;
    };
  }, []);

  // 最近使用的小程序：本地记录，重启后仍在；托盘展开时刷新一次。
  useEffect(() => {
    let alive = true;
    void loadRecentApps().then((loaded) => {
      if (alive) setRecent(loaded);
    });
    return () => {
      alive = false;
    };
  }, []);

  useEffect(
    () => () => {
      if (toastTimer.current) clearTimeout(toastTimer.current);
    },
    [],
  );

  const showToast = (message: string) => {
    setToast(message);
    if (toastTimer.current) clearTimeout(toastTimer.current);
    toastTimer.current = setTimeout(() => setToast(null), 1600);
  };

  const openTray = useCallback(() => setTrayOpen(true), []);
  const closeTray = useCallback(() => setTrayOpen(false), []);

  // Android ScrollView 负偏移会被原生钳到 0：用顶部捕获 PanResponder 实现下拉跟手提示与松手展开。
  const pullY = useRef(new Animated.Value(0)).current;
  const listOffsetY = useRef(0);
  const trayOpenRef = useRef(trayOpen);
  trayOpenRef.current = trayOpen;
  const [pullReady, setPullReady] = useState(false);
  const resetPullCue = useCallback(() => {
    setPullReady(false);
    Animated.timing(pullY, { toValue: 0, duration: 150, useNativeDriver: true }).start();
  }, [pullY]);
  const topPullPan = useRef(
    PanResponder.create({
      onStartShouldSetPanResponder: () => false,
      onMoveShouldSetPanResponderCapture: (_, g) =>
        !trayOpenRef.current && shouldCaptureTopPull(g.dy, g.dx, listOffsetY.current),
      onPanResponderMove: (_, g) => {
        const dy = Math.max(0, Math.min(180, g.dy));
        pullY.setValue(dy);
        setPullReady(dy >= PULL_OPEN_THRESHOLD);
      },
      onPanResponderRelease: (_, g) => {
        const verdict = resolvePullRelease(Math.max(0, g.dy), panVelocityDpPerSec(g.vy));
        resetPullCue();
        if (verdict === 'open') openTray();
      },
      onPanResponderTerminate: resetPullCue,
      onPanResponderTerminationRequest: () => true,
    }),
  ).current;

  // 托盘展开时优先拦截安卓返回键：收起托盘，不退出页面。
  useEffect(() => {
    if (!trayOpen) return;
    const sub = BackHandler.addEventListener('hardwareBackPress', () => {
      closeTray();
      return true;
    });
    return () => sub.remove();
  }, [trayOpen, closeTray]);

  /** 托盘点按最近使用条目：直接深链（显式操作，无二次确认）；成功后更新最近使用记录。 */
  const launchRecent = async (app: RecentApp) => {
    if (!app.launch_uri) {
      showToast('这个条目还没有可打开的链接');
      return;
    }
    try {
      await Linking.openURL(app.launch_uri);
    } catch {
      showToast('未安装对应应用');
      return;
    }
    setRecent(
      await recordRecentApp({
        id: app.id,
        title: app.title,
        kind: app.kind,
        icon: app.icon,
        launch_uri: app.launch_uri,
      }),
    );
  };

  const openMarket = (q: string) => {
    closeTray();
    go(q ? `/market?q=${encodeURIComponent(q)}` : '/market');
  };

  /** 托盘推荐条目无深链时：直达该条目在市场的详情视图。 */
  const openMarketDetail = (id: string) => {
    closeTray();
    go(`/market?item=${encodeURIComponent(id)}`);
  };

  /** 统一走适配器；未注册路径不再静默失败。 */
  const navigateGuarded = (path: string) => {
    go(path, () => showToast('这里还没准备好'));
  };

  const plusItems = useMemo(
    () =>
      buildPlusMenuItems({
        group: features.group,
        createCharacter: features.create_character,
      }),
    [features.group, features.create_character],
  );

  const closePlusMenu = () => setMenuOpen(false);

  const onPlusSelect = (item: PlusMenuItem) => {
    // 先关菜单再导航；重复点击不会重复跳转
    setMenuOpen(false);
    navigateGuarded(item.route);
  };

  const onRefresh = async () => {
    // 错误态重试入口；托盘下拉只展开托盘，不发网络刷新。
    await refresh();
    setRecent(await loadRecentApps());
  };

  const characterById = useMemo(() => {
    const map = new Map<string, CharacterSummary>();
    boot?.characters.forEach((c) => map.set(c.id, c));
    return map;
  }, [boot]);

  const rows = useMemo<Row[]>(() => {
    if (!boot) return [];

    const direct: Row[] = boot.conversations
      .filter((c) => c.kind === 'direct')
      .filter((c) => !(prefs[c.thread_id] ?? DEFAULT_PREF).hidden)
      .map((c) => {
        const character = characterById.get(c.character_id);
        const lastText = c.last_message?.text?.trim();
        // 没有最后一句时回退角色 tagline，不写「暂无」一类占位
        const subtitle = c.typing ? '正在输入…' : lastText || character?.tagline?.trim() || '';
        const pref = prefs[c.thread_id] ?? DEFAULT_PREF;
        return {
          key: c.thread_id,
          kind: 'direct' as const,
          route: c.character_id,
          title: c.title || character?.name || c.character_id,
          subtitle,
          ts: c.last_message?.ts ?? 0,
          unread: pref.muted ? 0 : c.unread,
          pinned: c.pinned || pref.pinned,
          avatarId: c.character_id,
          stack: [],
        };
      });

    const groups: Row[] = boot.groups
      .filter((g) => !(prefs[g.room_id] ?? DEFAULT_PREF).hidden)
      .map((g) => {
        const names = g.avatar_stack
          .map((id) => characterById.get(id)?.name || '')
          .filter((n) => n.length > 0);
        const pref = prefs[g.room_id] ?? DEFAULT_PREF;
        return {
          key: g.room_id,
          kind: 'group' as const,
          route: g.room_id,
          title: g.name,
          // 副标题是内容不是字段：优先成员名字，读不到才退回人数
          subtitle: names.length > 0 ? names.join('、') : `${g.member_count} 人`,
          // 多人最后消息时间按真实最后事件时间，不用 created_at
          ts: g.last_event_ts,
          unread: pref.muted ? 0 : g.unread,
          pinned: pref.pinned,
          avatarId: '',
          stack: g.avatar_stack,
        };
      });

    const keyword = query.trim().toLowerCase();
    const match = (row: Row) =>
      !keyword ||
      row.title.toLowerCase().includes(keyword) ||
      row.subtitle.toLowerCase().includes(keyword);

    const sorter = (a: Row, b: Row) => {
      if (a.pinned !== b.pinned) return a.pinned ? -1 : 1;
      return b.ts - a.ts;
    };

    return [...direct.filter(match), ...groups.filter(match)].sort(sorter);
  }, [boot, query, characterById, prefs]);

  const rowsByKey = useMemo(() => new Map(rows.map((r) => [r.key, r])), [rows]);
  const isFiltering = query.trim().length > 0;

  const prefOf = (key: string) => prefs[key] ?? DEFAULT_PREF;

  const applyPref = async (key: string, patch: { pinned?: boolean; muted?: boolean; hidden?: boolean }) => {
    const next = await setPref(key, patch);
    setPrefs((prev) => ({ ...prev, [key]: next }));
    return next;
  };

  const togglePin = (row: Row) => {
    const next = !row.pinned;
    void applyPref(row.key, { pinned: next });
    showToast(next ? '已置顶' : '已取消置顶');
  };

  const toggleMute = (row: Row) => {
    const next = !prefOf(row.key).muted;
    void applyPref(row.key, { muted: next });
    showToast(next ? '已开启免打扰' : '已关闭免打扰');
  };

  const removeRow = (row: Row) => {
    // 真删除：落库 hidden=1，重启后仍然不出现
    void applyPref(row.key, { hidden: true });
    setActiveKey(null);
    showToast('已删除');
  };

  const activeRow = activeKey ? rowsByKey.get(activeKey) ?? null : null;
  const actions: SheetAction[] = activeRow
    ? [
        {
          label: activeRow.pinned ? '取消置顶' : '置顶',
          onPress: () => togglePin(activeRow),
        },
        {
          label: prefOf(activeRow.key).muted ? '关闭免打扰' : '免打扰',
          onPress: () => toggleMute(activeRow),
        },
        { label: '删除', danger: true, onPress: () => removeRow(activeRow) },
      ]
    : [];

  const header = (
    <View style={styles.header}>
      <View style={styles.headerSide} />
      <Text style={[type.nav, styles.headerTitle, { color: theme.text, fontFamily: serifFamily, fontSize: 19, letterSpacing: 2 }]}>消息</Text>
      {plusItems.length > 0 ? (
        <Pressable
          hitSlop={space.sm}
          accessibilityRole="button"
          accessibilityLabel="更多操作"
          onPress={() => setMenuOpen((v) => !v)}
          style={styles.headerSide}
        >
          <Ionicons name="add" size={26} color={theme.text} />
        </Pressable>
      ) : (
        <View style={styles.headerSide} />
      )}
    </View>
  );

  const plusMenu = (
    <PlusMenu
      visible={menuOpen}
      items={plusItems}
      onClose={closePlusMenu}
      onSelect={onPlusSelect}
    />
  );

  const searchBox = (
    <View style={styles.searchWrap}>
      <View style={[styles.searchBox, { backgroundColor: theme.surface, borderColor: theme.line }]}>
        {query ? <Ionicons name="search" size={15} color={theme.text3} /> : null}
        <TextInput
          value={query}
          onChangeText={setQuery}
          placeholder=""
          placeholderTextColor={theme.text3}
          style={[styles.searchInput, { color: theme.text }]}
          returnKeyType="search"
          autoCorrect={false}
        />
        {!query ? (
          <View pointerEvents="none" style={styles.searchPlaceholder}>
            <Ionicons name="search" size={15} color={theme.text3} />
            <Text style={{ color: theme.text3, fontSize: 14.5 }}>搜索</Text>
          </View>
        ) : null}
      </View>
    </View>
  );

  // 首次加载：三行骨架
  if (!boot && !lastError) {
    return (
      <Screen padded={false} watercolor>
        <View style={styles.root}>
          {header}
          {searchBox}
          <View style={styles.skeletonWrap}>
            {[0, 1, 2].map((i) => (
              <View key={i} style={styles.skeletonRow}>
                <Skeleton height={48} width={48} style={{ borderRadius: radius.avatar }} />
                <View style={styles.skeletonLines}>
                  <Skeleton height={16} width="55%" />
                  <Skeleton height={14} width="80%" />
                </View>
              </View>
            ))}
          </View>
        </View>
        {plusMenu}
      </Screen>
    );
  }

  // 初次取数失败：错误态 + 重试
  if (!boot && lastError) {
    return (
      <Screen padded={false} watercolor>
        <View style={styles.root}>
          {header}
          {searchBox}
          <ErrorState message={lastError} onRetry={() => void onRefresh()} />
          {plusMenu}
        </View>
      </Screen>
    );
  }

  // 没有任何会话：空态 + 去聊天
  if (boot && !isFiltering && rows.length === 0) {
    return (
      <Screen padded={false} watercolor>
        <View style={styles.root}>
          {header}
          {searchBox}
          <EmptyState
            title="她还没开口，先打个招呼？"
            action={
              <PrimaryButton
                label="去聊天"
                onPress={() => navigateGuarded(`/chat/${boot.active_character_id}`)}
              />
            }
          />
          {plusMenu}
        </View>
      </Screen>
    );
  }

  return (
    <Screen padded={false} watercolor>
      <View style={styles.root}>
        {header}
        {searchBox}
        {trayOpen ? (
          <MessagesTray
            recent={recent}
            onLaunch={(app) => void launchRecent(app)}
            onOpenDetail={openMarketDetail}
            onOpenMarket={openMarket}
            onClose={closeTray}
          />
        ) : null}
        <View style={styles.listWrap}>
          <Animated.View
            pointerEvents="none"
            style={[
              styles.pullCue,
              {
                backgroundColor: theme.surfaceRaised,
                borderColor: theme.line,
                opacity: pullY.interpolate({
                  inputRange: [0, 32],
                  outputRange: [0, 1],
                  extrapolate: 'clamp',
                }),
                transform: [
                  {
                    translateY: pullY.interpolate({
                      inputRange: [0, 140],
                      outputRange: [-24, 36],
                      extrapolate: 'clamp',
                    }),
                  },
                ],
              },
            ]}
          >
            <Ionicons name="apps-outline" size={15} color={theme.text} />
            <Text style={[type.meta, { color: theme.text2 }]}>
              {pullReady ? '松手打开小程序' : '下拉打开小程序'}
            </Text>
          </Animated.View>
          <View style={styles.listTouchWrap} {...topPullPan.panHandlers}>
            <ScrollView
              style={{ flex: 1 }}
              contentContainerStyle={styles.scrollBody}
              keyboardShouldPersistTaps="handled"
              showsVerticalScrollIndicator={false}
              scrollEventThrottle={16}
              onScroll={(e) => {
                listOffsetY.current = e.nativeEvent.contentOffset.y;
              }}
            >
              {rows.map((row) => (
            <RowItem
              key={row.key}
              row={row}
              onPress={() =>
                row.kind === 'direct'
                  ? navigateGuarded(`/chat/${row.route}`)
                  : navigateGuarded(`/group/${row.route}`)
              }
              onLongPress={() => setActiveKey(row.key)}
            />
          ))}

          {isFiltering && rows.length === 0 ? (
            <View style={styles.noResult}>
              <Text style={[type.meta, { color: theme.text3, textAlign: 'center' }]}>
                没有找到相关会话
              </Text>
            </View>
          ) : null}
            </ScrollView>
          </View>
        </View>

        <ActionSheet
          visible={activeRow != null}
          title={activeRow?.title}
          actions={actions}
          onClose={() => setActiveKey(null)}
        />

        {plusMenu}

        {toast ? (
          <View style={[styles.toast, { backgroundColor: theme.surfaceRaised }]}>
            <Text style={[type.meta, { color: theme.text }]}>{toast}</Text>
          </View>
        ) : null}
      </View>
    </Screen>
  );
}

function RowItem({
  row,
  onPress,
  onLongPress,
}: {
  row: Row;
  onPress: () => void;
  onLongPress: () => void;
}) {
  const { theme, type } = useTheme();

  return (
    <Pressable
      onPress={onPress}
      onLongPress={onLongPress}
      accessibilityRole="button"
      style={({ pressed }) => [
        styles.row,
        { backgroundColor: pressed ? theme.line : row.pinned ? theme.surface2 : theme.surface },
      ]}
    >
      <View style={[styles.avatarCol, row.kind === 'group' ? styles.groupAvatarCol : null]}>
        {row.kind === 'group' ? (
          <View style={styles.groupStack}>
            {row.stack.slice(0, 2).map((id, i) => (
              <View key={id} style={[styles.groupStackItem, i > 0 ? styles.groupStackItemOverlap : null]}>
                <PortraitAvatar cid={id} name={row.subtitle.split('、')[i] ?? ''} size={36} />
              </View>
            ))}
          </View>
        ) : (
          <PortraitAvatar cid={row.avatarId} name={row.title} size={48} />
        )}
        {row.unread > 0 ? <Badge count={row.unread} style={styles.badge} /> : null}
      </View>

      <View style={styles.body}>
        <View style={styles.topLine}>
          <Text style={[type.body, styles.title, { color: theme.text }]} numberOfLines={1}>
            {row.title}
          </Text>
          <Text style={[type.meta, styles.time, { color: theme.text3 }]}>
            {formatChatTime(row.ts)}
          </Text>
        </View>
        <Text
          style={[type.body, styles.subtitle, { color: theme.text2 }]}
          numberOfLines={1}
        >
          {row.subtitle}
        </Text>
      </View>
      <View style={[styles.rowDivider, { backgroundColor: theme.line }]} />
    </Pressable>
  );
}

const styles = StyleSheet.create({
  root: { flex: 1 },
  listWrap: { flex: 1 },
  listTouchWrap: { flex: 1 },
  pullCue: {
    position: 'absolute',
    top: 0,
    alignSelf: 'center',
    flexDirection: 'row',
    alignItems: 'center',
    gap: 6,
    paddingHorizontal: 12,
    paddingVertical: 6,
    borderRadius: radius.pill,
    borderWidth: StyleSheet.hairlineWidth,
    zIndex: 8,
  },
  scrollBody: { paddingBottom: space.huge },

  presenceCard: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: space.md,
    marginHorizontal: space.lg,
    marginTop: space.sm,
    marginBottom: space.md,
    padding: space.md,
    borderRadius: radius.card,
    borderWidth: StyleSheet.hairlineWidth,
  },
  presenceCopy: { flex: 1, minWidth: 0, gap: 3 },
  presenceKicker: { letterSpacing: 1.2 },
  presenceLine: { marginTop: 2 },
  presenceGo: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 5,
    paddingHorizontal: 11,
    paddingVertical: 7,
    borderRadius: radius.sm,
    borderWidth: StyleSheet.hairlineWidth,
  },
  presenceGoText: { fontSize: 11.5, fontWeight: '600' },

  header: {
    height: 46,
    paddingHorizontal: space.sm,
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
  },
  headerSide: { width: 44, height: 44, alignItems: 'center', justifyContent: 'center' },
  headerTitle: { flex: 1, textAlign: 'center' },
  addBtn: {
    width: 34,
    height: 34,
    borderRadius: 17,
    borderWidth: StyleSheet.hairlineWidth,
    alignItems: 'center',
    justifyContent: 'center',
    marginBottom: 2,
  },
  searchWrap: { paddingHorizontal: space.sm, paddingBottom: space.sm },
  searchBox: {
    height: 34,
    borderRadius: 6,
    borderWidth: StyleSheet.hairlineWidth,
    flexDirection: 'row',
    alignItems: 'center',
    gap: 6,
    paddingHorizontal: 10,
    position: 'relative',
  },
  searchPlaceholder: {
    position: 'absolute',
    left: 0,
    right: 0,
    top: 0,
    bottom: 0,
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'center',
    gap: 6,
  },
  searchInput: { flex: 1, fontSize: 14.5, paddingVertical: 0 },

  skeletonWrap: { paddingHorizontal: space.lg, paddingTop: space.sm },
  skeletonRow: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: space.md,
    height: rowH.conversation,
  },
  skeletonLines: { flex: 1, gap: space.sm },

  row: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 12,
    height: rowH.conversation,
    paddingHorizontal: space.lg,
    position: 'relative',
  },
  rowDivider: { position: 'absolute', left: 76, right: 0, bottom: 0, height: StyleSheet.hairlineWidth },
  avatarCol: {
    width: 48,
    height: 48,
    justifyContent: 'center',
    position: 'relative',
  },
  groupAvatarCol: { width: 68, alignItems: 'flex-start' },
  groupStack: { flexDirection: 'row', alignItems: 'center' },
  groupStackItem: { borderRadius: radius.card, overflow: 'hidden', backgroundColor: 'transparent' },
  groupStackItemOverlap: { marginLeft: -10 },
  badge: { position: 'absolute', top: -4, right: -6 },
  body: { flex: 1, justifyContent: 'center' },
  topLine: { flexDirection: 'row', alignItems: 'center', gap: space.sm },
  title: { flex: 1, fontSize: 17, fontWeight: '600', fontFamily: serifFamily, letterSpacing: 0.4 },
  time: { fontSize: 11.5 },
  subtitle: { marginTop: 4, fontSize: 13.5 },

  noResult: { paddingVertical: space.huge, alignItems: 'center' },

  toast: {
    position: 'absolute',
    bottom: space.huge,
    alignSelf: 'center',
    paddingHorizontal: space.md,
    paddingVertical: space.sm,
    borderRadius: radius.pill,
  },
});
