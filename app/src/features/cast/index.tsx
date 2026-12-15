/**
 * 角色库：一位「正在陪你的人」+ 她们 + 她身边的人。
 *
 * 数据只读 bootstrap（characters / groups / active_character_id）。
 * 点人物进单聊；长按把她设为「正在陪你的人」。所有入口都指向真实路由。
 */

import React, { useMemo, useRef, useState } from 'react';
import { Ionicons } from '@expo/vector-icons';
import { Pressable, ScrollView, StyleSheet, Text, View } from 'react-native';

import { activateCharacter } from '../../api/appApi';
import { Avatar } from '../../components/Avatar';
import { EmptyState, ErrorState, Screen, Skeleton } from '../../components/ui';
import { useAppNavigate } from '../../navigation/appNavigate';
import { useApp } from '../../store/appStore';
import type { CharacterSummary, GroupSummary } from '../../shared/contracts';
import { useTheme } from '../../theme/ThemeProvider';
import { radius, space } from '../../theme/tokens';

export default function CastScreen() {
  const go = useAppNavigate();
  const { theme, type } = useTheme();
  const boot = useApp((s) => s.boot);
  const features = useApp((s) => s.features);
  const lastError = useApp((s) => s.lastError);
  const refresh = useApp((s) => s.refresh);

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
  const activeChar = characters.find((c) => c.id === activeId) ?? characters[0] ?? null;
  const others = characters.filter((c) => c.id !== activeChar?.id);

  const openChat = (cid: string) => go(`/chat/${cid}`, () => showToast('她暂时不在'));
  const openProfile = (cid: string) => go(`/cast/${cid}`, () => showToast('资料页暂时没准备好'));
  const openCreate = () => go('/character/new', () => showToast('创建入口暂时没准备好'));

  const onActivate = async (c: CharacterSummary) => {
    if (activatingId || c.id === activeId) return;
    setActivatingId(c.id);
    try {
      await activateCharacter(c.id);
      await refresh();
      showToast(`现在陪着你的是${c.name}`);
    } catch {
      showToast('她暂时没过来');
    } finally {
      setActivatingId(null);
    }
  };

  if (!boot && !lastError) {
    return (
      <Screen padded={false}>
        <View style={styles.header}>
          <Text style={[type.h1, { color: theme.text }]}>角色</Text>
        </View>
        <View style={{ paddingHorizontal: space.lg, gap: space.md }}>
          <Skeleton height={180} style={{ borderRadius: radius.card }} />
          {[0, 1].map((i) => (
            <View key={i} style={styles.skeletonRow}>
              <Skeleton height={48} width={48} style={{ borderRadius: radius.avatar }} />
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
      <Screen padded={false}>
        <View style={styles.header}>
          <Text style={[type.h1, { color: theme.text }]}>角色</Text>
        </View>
        <ErrorState message={lastError} onRetry={() => void refresh()} />
      </Screen>
    );
  }

  return (
    <Screen padded={false}>
      <View style={styles.header}>
        <View style={{ flex: 1 }}>
          <Text style={[type.h1, { color: theme.text }]}>角色</Text>
          <Text style={[type.meta, { color: theme.text3, marginTop: 2 }]}>
            她们各自过着自己的日子
          </Text>
        </View>
        {features.create_character ? (
          <Pressable
            onPress={openCreate}
            hitSlop={space.sm}
            accessibilityRole="button"
            accessibilityLabel="创建角色"
            style={[styles.addBtn, { borderColor: theme.line }]}
          >
            <Ionicons name="add" size={17} color={theme.text} />
            <Text style={[type.meta, { color: theme.text, marginLeft: 2 }]}>新建</Text>
          </Pressable>
        ) : null}
      </View>

      <ScrollView
        contentContainerStyle={styles.body}
        showsVerticalScrollIndicator={false}
      >
        {activeChar ? <Hero c={activeChar} onPress={() => openChat(activeChar.id)} /> : null}

        <Section title="她们" count={others.length} />
        {others.length === 0 ? (
          <View style={[styles.emptyCard, { backgroundColor: theme.surface, borderColor: theme.line }]}>
            <Text style={[type.body, { color: theme.text2 }]}>现在只有她一个人。</Text>
            <Text style={[type.meta, { color: theme.text3, marginTop: 4 }]}>
              等她们搬进来，这里会热闹一点。
            </Text>
          </View>
        ) : (
          <View style={[styles.card, { backgroundColor: theme.surface, borderColor: theme.line }]}>
            {others.map((c, i) => (
              <CastRow
                key={c.id}
                c={c}
                last={i === others.length - 1}
                busy={activatingId === c.id}
                onPress={() => openProfile(c.id)}
                onLongPress={() => void onActivate(c)}
              />
            ))}
          </View>
        )}

        <Section title="她身边的人" count={groups.length} />
        <View style={[styles.card, { backgroundColor: theme.surface, borderColor: theme.line }]}>
          {groups.map((g, i) => (
            <GroupRow
              key={g.room_id}
              g={g}
              last={i === groups.length - 1}
              onPress={() => go(`/group/${g.room_id}`, () => showToast('这个还没连上，再试一次'))}
              nameOf={(id) => characters.find((c) => c.id === id)?.name ?? ''}
            />
          ))}
          <Pressable
            onPress={() => go('/group/new', () => showToast('再等一下'))}
            style={({ pressed }) => [
              styles.row,
              {
                backgroundColor: pressed ? theme.surface2 : 'transparent',
                borderTopWidth: groups.length ? StyleSheet.hairlineWidth : 0,
                borderTopColor: theme.line,
              },
            ]}
          >
            <View style={[styles.plus, { borderColor: theme.line }]}>
              <Ionicons name="add" size={20} color={theme.her} />
            </View>
            <View style={{ flex: 1 }}>
              <Text style={[type.body, { color: theme.text, fontSize: 16 }]}>拉她们一起</Text>
              <Text style={[type.meta, { color: theme.text3, marginTop: 2 }]}>
                把她们拉到一个屋子里
              </Text>
            </View>
            <Ionicons name="chevron-forward" size={16} color={theme.text3} />
          </Pressable>
        </View>

        <View style={{ height: space.huge }} />
      </ScrollView>

      {toast ? (
        <View style={[styles.toast, { backgroundColor: theme.text }]}>
          <Text style={[type.meta, { color: theme.bg }]}>{toast}</Text>
        </View>
      ) : null}
    </Screen>
  );
}

function Hero({ c, onPress }: { c: CharacterSummary; onPress: () => void }) {
  const { theme, type } = useTheme();
  // 1.3.0：Hero 不再用真人照片，改成「纸感信息卡」：信息卡头像 + 关系 + 一句话 + 去聊天。
  return (
    <Pressable
      onPress={onPress}
      style={[styles.hero, { backgroundColor: theme.surface, borderColor: theme.line }]}
    >
      <View style={styles.heroTop}>
        <Avatar id={c.id} name={c.name} size={68} ring />
        <View style={styles.heroMeta}>
          <View style={styles.heroNameRow}>
            <Text style={[styles.heroName, { color: theme.text }]} numberOfLines={1}>
              {c.name}
            </Text>
            {c.relationship ? (
              <Text style={[type.badge, { color: theme.text3 }]}>{c.relationship}</Text>
            ) : null}
          </View>
          <Text style={[styles.heroTag, { color: theme.text2 }]} numberOfLines={2}>
            {c.tagline || '她在这里'}
          </Text>
        </View>
      </View>

      <View style={[styles.heroFoot, { borderTopColor: theme.line }]}>
        <Text style={[type.meta, { color: theme.text3 }]}>正在陪你的人</Text>
        <View style={[styles.heroCta, { backgroundColor: theme.her }]}>
          <Text style={styles.heroCtaText}>去聊天</Text>
          <Ionicons name="arrow-forward" size={14} color="#1B1712" />
        </View>
      </View>
    </Pressable>
  );
}

function Section({ title, count }: { title: string; count: number }) {
  const { theme, type } = useTheme();
  return (
    <View style={styles.section}>
      <Text style={[type.meta, { color: theme.text3, letterSpacing: 0.6 }]}>{title}</Text>
      {count > 0 ? (
        <Text style={[type.meta, { color: theme.text3 }]}>{count}</Text>
      ) : null}
    </View>
  );
}

function CastRow({
  c,
  last,
  busy,
  onPress,
  onLongPress,
}: {
  c: CharacterSummary;
  last: boolean;
  busy: boolean;
  onPress: () => void;
  onLongPress: () => void;
}) {
  const { theme, type } = useTheme();
  return (
    <Pressable
      onPress={onPress}
      onLongPress={onLongPress}
      delayLongPress={400}
      style={({ pressed }) => [
        styles.row,
        {
          backgroundColor: pressed ? theme.surface2 : 'transparent',
          borderBottomWidth: last ? 0 : StyleSheet.hairlineWidth,
          borderBottomColor: theme.line,
        },
      ]}
    >
      <Avatar id={c.id} name={c.name} size={48} online />
      <View style={styles.rowBody}>
        <View style={styles.rowTop}>
          <Text style={[type.body, { color: theme.text, fontSize: 16, fontWeight: '500' }]} numberOfLines={1}>
            {c.name}
          </Text>
          {c.relationship ? (
            <Text style={[type.badge, { color: theme.text3 }]} numberOfLines={1}>
              {c.relationship}
            </Text>
          ) : null}
        </View>
        <Text style={[type.meta, { color: theme.text2, marginTop: 2 }]} numberOfLines={1}>
          {busy ? '正在过来…' : c.tagline || ''}
        </Text>
      </View>
      {c.unread > 0 ? (
        <View style={[styles.unread, { backgroundColor: theme.her }]}>
          <Text style={styles.unreadText}>{c.unread > 99 ? '99+' : c.unread}</Text>
        </View>
      ) : (
        <Ionicons name="chevron-forward" size={15} color={theme.text3} />
      )}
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
        {
          backgroundColor: pressed ? theme.surface2 : 'transparent',
          borderBottomWidth: last ? 0 : StyleSheet.hairlineWidth,
          borderBottomColor: theme.line,
        },
      ]}
    >
      <View style={styles.stack}>
        {(g.avatar_stack || []).slice(0, 2).map((id, i) => (
          <View key={id} style={{ marginLeft: i === 0 ? 0 : -12 }}>
            <Avatar id={id} name={nameOf(id)} size={30} />
          </View>
        ))}
      </View>
      <View style={styles.rowBody}>
        <Text style={[type.body, { color: theme.text, fontSize: 15, fontWeight: '500' }]} numberOfLines={1}>
          {g.name}
        </Text>
        <Text style={[type.meta, { color: theme.text3, marginTop: 2 }]}>
          {g.member_count} 个人
        </Text>
      </View>
      {g.unread > 0 ? (
        <View style={[styles.unread, { backgroundColor: theme.her }]}>
          <Text style={styles.unreadText}>{g.unread}</Text>
        </View>
      ) : (
        <Ionicons name="chevron-forward" size={15} color={theme.text3} />
      )}
    </Pressable>
  );
}

const styles = StyleSheet.create({
  header: { paddingHorizontal: space.xl, paddingTop: space.lg, paddingBottom: space.md, flexDirection: 'row', alignItems: 'flex-end', justifyContent: 'space-between' },
  addBtn: {
    height: 34,
    paddingHorizontal: 12,
    borderRadius: 17,
    borderWidth: StyleSheet.hairlineWidth,
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'center',
    marginBottom: 2,
  },
  body: { paddingBottom: space.huge },
  hero: {
    marginHorizontal: space.lg,
    borderRadius: 14,
    borderWidth: StyleSheet.hairlineWidth,
    overflow: 'hidden',
  },
  heroTop: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: space.md,
    padding: space.lg,
  },
  heroMeta: { flex: 1 },
  heroNameRow: { flexDirection: 'row', alignItems: 'baseline', gap: 6 },
  heroName: { fontSize: 22, fontWeight: '600', letterSpacing: 0.5 },
  heroTag: { fontSize: 13, marginTop: 6, lineHeight: 19 },
  heroFoot: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
    paddingHorizontal: space.lg,
    paddingVertical: 10,
    borderTopWidth: StyleSheet.hairlineWidth,
  },
  heroCta: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 4,
    paddingHorizontal: 14,
    paddingVertical: 8,
    borderRadius: radius.pill,
  },
  heroCtaText: { color: '#1B1712', fontSize: 13, fontWeight: '600' },

  section: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
    marginTop: space.xl,
    marginBottom: space.sm,
    marginHorizontal: space.xl,
  },
  card: {
    marginHorizontal: space.lg,
    borderRadius: radius.card,
    borderWidth: StyleSheet.hairlineWidth,
    overflow: 'hidden',
  },
  emptyCard: {
    marginHorizontal: space.lg,
    padding: space.lg,
    borderRadius: radius.card,
    borderWidth: StyleSheet.hairlineWidth,
  },
  row: {
    flexDirection: 'row',
    alignItems: 'center',
    minHeight: 68,
    paddingHorizontal: space.md,
    gap: space.md,
  },
  rowBody: { flex: 1, minWidth: 0 },
  rowTop: { flexDirection: 'row', alignItems: 'center', gap: space.sm },
  plus: {
    width: 48,
    height: 48,
    borderRadius: 24,
    borderWidth: StyleSheet.hairlineWidth,
    alignItems: 'center',
    justifyContent: 'center',
  },
  stack: { flexDirection: 'row', width: 54, justifyContent: 'center' },
  unread: { minWidth: 18, height: 18, borderRadius: 9, alignItems: 'center', justifyContent: 'center', paddingHorizontal: 5 },
  unreadText: { color: '#FFF', fontSize: 10, fontWeight: '600' },
  skeletonRow: { flexDirection: 'row', alignItems: 'center', gap: space.md, height: 68 },
  toast: {
    position: 'absolute',
    bottom: space.huge,
    alignSelf: 'center',
    paddingHorizontal: 14,
    paddingVertical: 8,
    borderRadius: radius.pill,
  },
});