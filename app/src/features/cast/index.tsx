/**
 * 通讯录（微信式）：搜索 + 白底分组列表。
 *
 * - 顶部居中标题「通讯录」+ 右侧新建；下方白底圆角搜索框（按名字/关系/一句话过滤）。
 * - 「她们」：全宽白底行，方形二次元头像 + 名字 + 一句话；每个角色按后端可见列表显示激活状态，
 *   当前选中只标「当前选中」，不伪造在线；点进资料页，长按切换当前选中。
 * - 「群聊」：群头像叠层 + 群名 + 人数；底部「拉她们一起」入口。
 */

import React, { useMemo, useRef, useState } from 'react';
import { Ionicons } from '@expo/vector-icons';
import { Pressable, ScrollView, StyleSheet, Text, TextInput, View } from 'react-native';

import { activateCharacter } from '../../api/appApi';
import { Avatar } from '../../components/Avatar';
import { ErrorState, Screen, Skeleton } from '../../components/ui';
import { useAppNavigate } from '../../navigation/appNavigate';
import { useApp } from '../../store/appStore';
import type { CharacterSummary, GroupSummary } from '../../shared/contracts';
import { useTheme } from '../../theme/ThemeProvider';
import { radius, serifFamily, space } from '../../theme/tokens';

export default function CastScreen() {
  const go = useAppNavigate();
  const { theme, type } = useTheme();
  const boot = useApp((s) => s.boot);
  const features = useApp((s) => s.features);
  const lastError = useApp((s) => s.lastError);
  const refresh = useApp((s) => s.refresh);

  const [query, setQuery] = useState('');
  const [toast, setToast] = useState<string | null>(null);
  const [activatingId, setActivatingId] = useState<string | null>(null);
  const toastTimer = useRef<ReturnType<typeof setTimeout> | null>(null);

  const showToast = (message: string) => {
    setToast(message);
    if (toastTimer.current) clearTimeout(toastTimer.current);
    toastTimer.current = setTimeout(() => setToast(null), 1800);
  };

  const characters = useMemo(() => boot?.characters ?? [], [boot]);
  const groups = useMemo(() => boot?.groups ?? [], [boot]);
  const activeId = boot?.active_character_id ?? '';
  const q = query.trim().toLowerCase();

  const orderedChars = useMemo(() => {
    const list = [...characters].sort((a, b) =>
      a.id === activeId ? -1 : b.id === activeId ? 1 : 0,
    );
    if (!q) return list;
    return list.filter((c) =>
      [c.name, c.relationship, c.tagline].some((s) => String(s || '').toLowerCase().includes(q)),
    );
  }, [characters, activeId, q]);

  const activatedCount = useMemo(() => characters.filter((c) => Boolean(c.activated ?? c.chat_ready)).length, [characters]);

  const filteredGroups = useMemo(() => {
    if (!q) return groups;
    return groups.filter((g) => String(g.name || '').toLowerCase().includes(q));
  }, [groups, q]);

  const openChat = (cid: string) => go(`/chat/${cid}`, () => showToast('她暂时不在'));
  const openProfile = (cid: string) => go(`/cast/${cid}`, () => showToast('资料页暂时没准备好'));
  const openCreate = () => go('/character/new', () => showToast('创建入口暂时没准备好'));

  const onActivate = async (c: CharacterSummary) => {
    if (activatingId || c.id === activeId) return;
    setActivatingId(c.id);
    try {
      await activateCharacter(c.id);
      await refresh();
      showToast(`已切换到${c.name}`);
    } catch {
      showToast('她暂时没过来');
    } finally {
      setActivatingId(null);
    }
  };

  const header = (
    <View style={styles.header}>
      <View style={styles.headerSide} />
      <Text style={[type.nav, styles.headerTitle, { color: theme.text, fontFamily: serifFamily, fontSize: 19, letterSpacing: 2 }]}>通讯录</Text>
      {features.create_character ? (
        <Pressable
          onPress={openCreate}
          hitSlop={space.sm}
          accessibilityRole="button"
          accessibilityLabel="创建角色"
          style={styles.headerSide}
        >
          <Ionicons name="add" size={26} color={theme.text} />
        </Pressable>
      ) : (
        <View style={styles.headerSide} />
      )}
    </View>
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

  if (!boot && !lastError) {
    return (
      <Screen padded={false} watercolor>
        {header}
        {searchBox}
        <View style={{ paddingHorizontal: space.lg, gap: space.md }}>
          {[0, 1, 2].map((i) => (
            <View key={i} style={styles.skeletonRow}>
              <Skeleton height={44} width={44} style={{ borderRadius: radius.avatar }} />
              <View style={{ flex: 1, gap: 6 }}>
                <Skeleton height={15} width="40%" />
                <Skeleton height={13} width="72%" />
              </View>
            </View>
          ))}
        </View>
      </Screen>
    );
  }

  if (!boot && lastError) {
    return (
      <Screen padded={false} watercolor>
        {header}
        <ErrorState message={lastError} onRetry={() => void refresh()} />
      </Screen>
    );
  }

  const nothing = orderedChars.length === 0 && filteredGroups.length === 0;

  return (
    <Screen padded={false} watercolor>
      {header}
      {searchBox}
      <ScrollView contentContainerStyle={styles.body} showsVerticalScrollIndicator={false}>
        {orderedChars.length > 0 ? (
          <>
            <View style={styles.sectionHead}>
              <Text style={[styles.sectionTitle, { color: theme.text2 }]}>她们</Text>
              <Text style={[type.meta, { color: theme.text3, fontSize: 12 }]}>
                {activatedCount} 位已激活
              </Text>
            </View>
            <View style={[styles.group, { backgroundColor: theme.surface }]}>
              {orderedChars.map((c, i) => (
                <CastRow
                  key={c.id}
                  c={c}
                  activated={Boolean(c.activated ?? c.chat_ready)}
                  selected={c.id === activeId}
                  last={i === orderedChars.length - 1}
                  busy={activatingId === c.id}
                  onPress={() => openProfile(c.id)}
                  onLongPress={() => void onActivate(c)}
                />
              ))}
            </View>
          </>
        ) : null}

        {filteredGroups.length > 0 || !q ? (
          <>
            <Text style={[styles.sectionTitle, { color: theme.text2 }]}>群聊</Text>
            <View style={[styles.group, { backgroundColor: theme.surface }]}>
              {filteredGroups.map((g, i) => (
                <GroupRow
                  key={g.room_id}
                  g={g}
                  last={i === filteredGroups.length - 1}
                  onPress={() => go(`/group/${g.room_id}`, () => showToast('这个还没连上，再试一次'))}
                  nameOf={(id) => characters.find((c) => c.id === id)?.name ?? ''}
                />
              ))}
              <Pressable
                onPress={() => go('/group/new', () => showToast('再等一下'))}
                style={({ pressed }) => [
                  styles.row,
                  {
                    backgroundColor: pressed ? theme.line : 'transparent',
                    borderTopWidth: filteredGroups.length ? StyleSheet.hairlineWidth : 0,
                    borderTopColor: theme.line,
                  },
                ]}
              >
                <View style={[styles.plusCircle, { backgroundColor: theme.accentSoft }]}>
                  <Ionicons name="add" size={18} color={theme.accent} />
                </View>
                <Text style={[type.body, { color: theme.text, fontSize: 16.5, flex: 1 }]}>
                  拉她们一起
                </Text>
                <Ionicons name="chevron-forward" size={16} color={theme.text3} />
              </Pressable>
            </View>
          </>
        ) : null}

        {nothing ? (
          <View style={styles.noResult}>
            <Text style={[type.meta, { color: theme.text3 }]}>没有找到相关联系人</Text>
          </View>
        ) : null}

        <Text style={[type.meta, styles.footer, { color: theme.text3 }]}>
          她们各自过着自己的日子
        </Text>
      </ScrollView>

      {toast ? (
        <View style={[styles.toast, { backgroundColor: theme.text }]}>
          <Text style={[type.meta, { color: theme.bg }]}>{toast}</Text>
        </View>
      ) : null}
    </Screen>
  );
}

function CastRow({
  c,
  activated,
  selected,
  last,
  busy,
  onPress,
  onLongPress,
}: {
  c: CharacterSummary;
  activated: boolean;
  selected: boolean;
  last: boolean;
  busy: boolean;
  onPress: () => void;
  onLongPress: () => void;
}) {
  const { theme, type } = useTheme();
  const badge = selected ? '当前选中' : activated ? '已激活' : null;
  return (
    <Pressable
      onPress={onPress}
      onLongPress={onLongPress}
      delayLongPress={400}
      style={({ pressed }) => [
        styles.row,
        { backgroundColor: pressed ? theme.line : 'transparent' },
      ]}
    >
      <Avatar id={c.id} name={c.name} size={44} online={activated} />
      <View style={styles.rowBody}>
        <View style={styles.rowTop}>
          <Text style={[type.body, styles.rowName, { color: theme.text }]} numberOfLines={1}>
            {c.name}
          </Text>
          {c.relationship ? (
            <Text style={[type.meta, { color: theme.text3, fontSize: 12 }]} numberOfLines={1}>
              {c.relationship}
            </Text>
          ) : null}
          {badge ? (
            <View
              style={[styles.activeTag, { backgroundColor: theme.accentSoft }]}
            >
              <Text style={[styles.activeTagText, { color: selected ? theme.her : theme.accent }]}>
                {badge}
              </Text>
            </View>
          ) : null}
        </View>
        <Text style={[type.meta, styles.rowSub, { color: theme.text2 }]} numberOfLines={1}>
          {busy ? '正在切换…' : c.tagline || ''}
        </Text>
      </View>
      {c.unread > 0 ? (
        <View style={[styles.unread, { backgroundColor: theme.danger }]}>
          <Text style={[styles.unreadText, { color: theme.onDanger }]}>{c.unread > 99 ? '99+' : c.unread}</Text>
        </View>
      ) : null}
      {!last ? <View style={[styles.rowDivider, { backgroundColor: theme.line }]} /> : null}
    </Pressable>
  );
}

function GroupRow({
  g,
  last,
  onPress,
  nameOf,
}: {
  g: GroupSummary;
  last: boolean;
  onPress: () => void;
  nameOf: (id: string) => string;
}) {
  const { theme, type } = useTheme();
  return (
    <Pressable
      onPress={onPress}
      style={({ pressed }) => [
        styles.row,
        { backgroundColor: pressed ? theme.line : 'transparent' },
      ]}
    >
      <View style={styles.stack}>
        {(g.avatar_stack || []).slice(0, 2).map((id, i) => (
          <View key={id} style={{ marginLeft: i === 0 ? 0 : -12 }}>
            <Avatar id={id} name={nameOf(id)} size={32} />
          </View>
        ))}
      </View>
      <View style={styles.rowBody}>
        <Text style={[type.body, styles.rowName, { color: theme.text }]} numberOfLines={1}>
          {g.name}
        </Text>
        <Text style={[type.meta, styles.rowSub, { color: theme.text2 }]} numberOfLines={1}>
          {g.member_count} 个人
        </Text>
      </View>
      {g.unread > 0 ? (
        <View style={[styles.unread, { backgroundColor: theme.danger }]}>
          <Text style={[styles.unreadText, { color: theme.onDanger }]}>{g.unread}</Text>
        </View>
      ) : null}
      {!last ? <View style={[styles.rowDivider, { backgroundColor: theme.line }]} /> : null}
    </Pressable>
  );
}

const styles = StyleSheet.create({
  header: {
    height: 46,
    paddingHorizontal: space.sm,
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
  },
  headerSide: { width: 44, height: 44, alignItems: 'center', justifyContent: 'center' },
  headerTitle: { flex: 1, textAlign: 'center' },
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
  body: { paddingBottom: 80 },
  sectionHead: {
    flexDirection: 'row',
    alignItems: 'baseline',
    gap: space.sm,
    paddingHorizontal: space.lg,
    paddingTop: 14,
    paddingBottom: 6,
  },
  sectionTitle: { fontSize: 12.5 },
  group: { width: '100%' },
  row: {
    flexDirection: 'row',
    alignItems: 'center',
    minHeight: 62,
    paddingHorizontal: space.lg,
    gap: 12,
    position: 'relative',
  },
  rowDivider: {
    position: 'absolute',
    left: 72,
    right: 0,
    bottom: 0,
    height: StyleSheet.hairlineWidth,
  },
  rowBody: { flex: 1, minWidth: 0 },
  rowTop: { flexDirection: 'row', alignItems: 'center', gap: 6 },
  rowName: { fontSize: 17, fontWeight: '600', fontFamily: serifFamily, letterSpacing: 0.4 },
  rowSub: { fontSize: 13.5, marginTop: 3 },
  activeTag: { paddingHorizontal: 6, paddingVertical: 1.5, borderRadius: 3 },
  activeTagText: { fontSize: 10.5, fontWeight: '600' },
  plusCircle: {
    width: 44,
    height: 44,
    borderRadius: 22,
    alignItems: 'center',
    justifyContent: 'center',
  },
  stack: { flexDirection: 'row', width: 52, justifyContent: 'center' },
  unread: {
    minWidth: 18,
    height: 18,
    borderRadius: 9,
    alignItems: 'center',
    justifyContent: 'center',
    paddingHorizontal: 5,
  },
  unreadText: { fontSize: 10, fontWeight: '600' },
  skeletonRow: { flexDirection: 'row', alignItems: 'center', gap: 12, height: 62 },
  noResult: { paddingVertical: 48, alignItems: 'center' },
  footer: { textAlign: 'center', marginTop: 24, letterSpacing: 0.4 },
  toast: {
    position: 'absolute',
    bottom: 40,
    alignSelf: 'center',
    paddingHorizontal: 14,
    paddingVertical: 8,
    borderRadius: radius.pill,
  },
});
