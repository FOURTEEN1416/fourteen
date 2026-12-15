/**
 * 消息页：统一会话列表（单聊 + 多人）。
 *
 * 数据只取 bootstrap（useApp）：conversations 为单聊，groups 为多人；
 * 搜索为本地过滤；下拉刷新重取 bootstrap。行点击进 `/chat/{cid}` 或 `/group/{room}`，
 * 长按弹出操作表（置顶 / 免打扰 / 删除），状态先落本地。
 * 多人用叠头像区分，不再单独分区；最后消息时间按真实最后事件时间。
 */

import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useFocusEffect } from '@react-navigation/native';
import { Ionicons } from '@expo/vector-icons';
import {
  Pressable,
  RefreshControl,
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
import { radius, rowH, space } from '../../theme/tokens';
import { ActionSheet, type SheetAction } from './ActionSheet';
import { PortraitAvatar } from './PortraitAvatar';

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
  const [refreshing, setRefreshing] = useState(false);
  const [activeKey, setActiveKey] = useState<string | null>(null);
  const [toast, setToast] = useState<string | null>(null);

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

  /** 统一走适配器；未注册路径不再静默失败。 */
  const navigateGuarded = (path: string) => {
    go(path, () => showToast('这里还没准备好'));
  };

  const onRefresh = async () => {
    setRefreshing(true);
    try {
      await refresh();
    } finally {
      setRefreshing(false);
    }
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
  const lead = boot?.characters.find((c) => c.id === boot.active_character_id) ?? boot?.characters[0];
  const leadNow = boot?.world?.characters?.find((c) => c.character_id === lead?.id);
  const leadLine = leadNow?.action ? `这会儿${leadNow.action}` : lead?.tagline || '她刚好也在想你';
  const leadPortrait = usePortrait(lead?.id ?? '', 'presence', {
    name: lead?.name,
    status: leadLine,
  });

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
      <View>
        <Text style={[type.h1, { color: theme.text }]}>消息</Text>
        <Text style={[type.meta, { color: theme.text3, marginTop: 2 }]}>
          {boot?.unread?.total ? `有 ${boot.unread.total} 句话在等你` : '她在等你说话'}
        </Text>
      </View>
      {features.group ? (
        <Pressable
          hitSlop={space.sm}
          accessibilityRole="button"
          accessibilityLabel="拉她们一起"
          onPress={() => navigateGuarded('/group/new')}
          style={[styles.addBtn, { borderColor: theme.line }]}
        >
          <Ionicons name="add" size={20} color={theme.text} />
        </Pressable>
      ) : null}
    </View>
  );

  const searchBox = (
    <View style={styles.searchWrap}>
      <View style={[styles.searchBox, { backgroundColor: theme.surface, borderColor: theme.line }]}>
        <Ionicons name="search" size={16} color={theme.text3} />
        <TextInput
          value={query}
          onChangeText={setQuery}
          placeholder="搜索"
          placeholderTextColor={theme.text3}
          style={[styles.searchInput, { color: theme.text }]}
          returnKeyType="search"
          autoCorrect={false}
        />
      </View>
    </View>
  );

  // 首次加载：三行骨架
  if (!boot && !lastError) {
    return (
      <Screen padded={false}>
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
      </Screen>
    );
  }

  // 初次取数失败：错误态 + 重试
  if (!boot && lastError) {
    return (
      <Screen padded={false}>
        <View style={styles.root}>
          {header}
          {searchBox}
          <ErrorState message={lastError} onRetry={() => void onRefresh()} />
        </View>
      </Screen>
    );
  }

  // 没有任何会话：空态 + 去聊天
  if (boot && !isFiltering && rows.length === 0) {
    return (
      <Screen padded={false}>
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
        </View>
      </Screen>
    );
  }

  return (
    <Screen padded={false}>
      <View style={styles.root}>
        {header}
        {searchBox}
        <ScrollView
          style={{ flex: 1 }}
          contentContainerStyle={styles.scrollBody}
          keyboardShouldPersistTaps="handled"
          showsVerticalScrollIndicator={false}
          refreshControl={
            <RefreshControl
              refreshing={refreshing}
              onRefresh={() => void onRefresh()}
              colors={[theme.accent]}
              tintColor={theme.accent}
            />
          }
        >
          {!isFiltering && lead ? (
            <Pressable
              onPress={() => navigateGuarded(`/chat/${lead.id}`)}
              accessibilityRole="button"
              accessibilityLabel={`去找${lead.name}`}
              style={({ pressed }) => [
                styles.presenceCard,
                { backgroundColor: theme.surface, borderColor: theme.line, opacity: pressed ? 0.92 : 1 },
              ]}
            >
              <PortraitAvatar cid={lead.id || 'me'} name={lead.name} size={56} />
              <View style={styles.presenceCopy}>
                <Text style={[type.meta, styles.presenceKicker, { color: theme.text3 }]}>她现在</Text>
                <Text style={[type.nav, { color: theme.text }]} numberOfLines={1}>
                  {lead.name}
                </Text>
                <Text style={[type.meta, styles.presenceLine, { color: theme.text2 }]} numberOfLines={2}>
                  {leadLine}
                </Text>
              </View>
              <View style={[styles.presenceGo, { borderColor: theme.line }]}>
                <Text style={[type.meta, styles.presenceGoText, { color: theme.text }]}>去找她</Text>
                <Ionicons name="arrow-forward" size={13} color={theme.text} />
              </View>
            </Pressable>
          ) : null}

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

        <ActionSheet
          visible={activeRow != null}
          title={activeRow?.title}
          actions={actions}
          onClose={() => setActiveKey(null)}
        />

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
        { backgroundColor: row.pinned ? theme.surface2 : theme.surface },
        pressed ? { opacity: 0.7 } : null,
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
    </Pressable>
  );
}

const styles = StyleSheet.create({
  root: { flex: 1 },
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
    borderRadius: radius.pill,
    borderWidth: StyleSheet.hairlineWidth,
  },
  presenceGoText: { fontSize: 11.5, fontWeight: '600' },

  header: {
    paddingHorizontal: space.xl,
    paddingTop: space.lg,
    paddingBottom: space.sm,
    flexDirection: 'row',
    alignItems: 'flex-end',
    justifyContent: 'space-between',
  },
  addBtn: {
    width: 34,
    height: 34,
    borderRadius: 17,
    borderWidth: StyleSheet.hairlineWidth,
    alignItems: 'center',
    justifyContent: 'center',
    marginBottom: 2,
  },
  searchWrap: { paddingHorizontal: space.lg, paddingBottom: space.sm },
  searchBox: {
    height: 38,
    borderRadius: 8,
    borderWidth: StyleSheet.hairlineWidth,
    flexDirection: 'row',
    alignItems: 'center',
    gap: space.sm,
    paddingHorizontal: space.md,
  },
  searchInput: { flex: 1, fontSize: 14, paddingVertical: 0 },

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
    gap: space.md,
    height: rowH.conversation,
    paddingHorizontal: space.lg,
  },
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
  title: { flex: 1, fontSize: 16, fontWeight: '500' },
  time: { fontSize: 12.5 },
  subtitle: { marginTop: 5, fontSize: 14 },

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
