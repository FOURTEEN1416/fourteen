/**
 * 她的生活（/discover/life）：从「发现」进来的栈页，不是 Tab。
 *
 * 一页到底的连续内容，不做分段条、不做二级 Tab：
 *   顶部一张她此刻的生活照 + 一句人话 + 唯一主操作
 *   ——「今天」时间线
 *   ——「她身边的人」关系网
 * 三段只用 section 标题与留白分层，滚动是连续的，视觉上是一页而不是三页。
 *
 * 数据只读自 appApi；进入页面与回前台各结算一次离线事件（失败静默）。
 */

import React, { useCallback, useEffect, useState } from 'react';
import {
  AppState,
  Pressable,
  RefreshControl,
  ScrollView,
  StyleSheet,
  Text,
  View,
} from 'react-native';
import { Ionicons } from '@expo/vector-icons';

import { settleWorld } from '../../api/appApi';
import { EmptyState, ListRow, Screen } from '../../components/ui';
import { useAppNavigate } from '../../navigation/appNavigate';
import { useApp } from '../../store/appStore';
import { useTheme } from '../../theme/ThemeProvider';
import { space } from '../../theme/tokens';

import NowView from './NowView';
import LifeView from './LifeView';
import RelationsView from './RelationsView';
import { PetPanel } from '../pet/PetPanel';

export default function WorldScreen({ onBack }: { onBack?: () => void }) {
  const boot = useApp((s) => s.boot);
  const go = useAppNavigate();
  const { theme, type } = useTheme();
  const [refreshKey, setRefreshKey] = useState(0);
  const [refreshing, setRefreshing] = useState(false);
  const [petOpen, setPetOpen] = useState(false);

  const cid = boot?.active_character_id || boot?.characters?.[0]?.id || '';

  // 进入页面与回前台各结算一次离线事件；失败静默，不打断已有阅读内容
  useEffect(() => {
    if (!cid) return;
    let cancelled = false;
    const settle = () => {
      if (cancelled) return;
      settleWorld(cid).catch(() => undefined);
    };
    settle();
    const subscription = AppState.addEventListener('change', (state) => {
      if (state === 'active') settle();
    });
    return () => {
      cancelled = true;
      subscription.remove();
    };
  }, [cid]);

  const refresh = useCallback(() => {
    setRefreshing(true);
    setRefreshKey((n) => n + 1);
    // 三个子块的加载各自收尾，这里只负责把下拉圈收掉
    setTimeout(() => setRefreshing(false), 900);
  }, []);

  const header = (
    <View style={[styles.header, { borderBottomColor: theme.line }]}>
      {onBack ? (
        <Pressable
          onPress={onBack}
          hitSlop={space.sm}
          accessibilityRole="button"
          accessibilityLabel="返回"
          style={styles.backBtn}
        >
          <Ionicons name="chevron-back" size={22} color={theme.text} />
        </Pressable>
      ) : null}
      <View>
        <Text style={[type.h1, { color: theme.text }]}>她的生活</Text>
        <Text style={[type.meta, { color: theme.text3, marginTop: 2 }]}>
          她不在你身边的时候，也在好好过
        </Text>
      </View>
    </View>
  );

  if (!boot || !cid) {
    return (
      <Screen padded={false}>
        {header}
        {boot ? (
          <EmptyState title="还没有她" description="去「角色」里带一个她回来，她的生活才会开始" />
        ) : (
          <View style={styles.center}>
            <Text style={[type.meta, { color: theme.text3 }]}>正在打开她的今天…</Text>
          </View>
        )}
      </Screen>
    );
  }

  const me = boot.characters.find((item) => item.id === cid);
  const name = me?.name ?? '';

  return (
    <Screen padded={false}>
      {header}
      <ScrollView
        contentContainerStyle={styles.body}
        showsVerticalScrollIndicator={false}
        refreshControl={
          <RefreshControl refreshing={refreshing} onRefresh={refresh} tintColor={theme.accent} />
        }
      >
        <NowView cid={cid} name={name} refreshKey={refreshKey} onOpenChat={() => go(`/chat/${cid}`, () => go('messages'))} />

        <View>
          <SectionHeading title="今天" />
          <LifeView cid={cid} inline refreshKey={refreshKey} />
        </View>

        <View>
          <SectionHeading title="她身边的人" />
          <RelationsView cid={cid} inline refreshKey={refreshKey} />
        </View>

        <View>
          <SectionHeading title="创作与设定" />
          <ListRow
            icon={<Ionicons name="git-branch-outline" size={20} color={theme.accent} />}
            title="剧情线编辑器"
            subtitle="章节、节点与走向分支"
            chevron
            onPress={() => go('/world/storyline', () => undefined)}
          />
          <ListRow
            icon={<Ionicons name="book-outline" size={20} color={theme.accent} />}
            title="世界书"
            subtitle="背景、关系与规矩设定"
            chevron
            onPress={() => go('/world/bible', () => undefined)}
          />
          <ListRow
            icon={<Ionicons name="gift-outline" size={20} color={theme.accent} />}
            title="桌面宠物"
            subtitle="让她以小形象留在页面旁边"
            chevron
            onPress={() => setPetOpen(true)}
          />
        </View>
      </ScrollView>

      <PetPanel visible={petOpen} onClose={() => setPetOpen(false)} cid={cid} name={name} />
    </Screen>
  );
}

/** 连续页里的段落标题：一个字标 + 一条细线，不用 Tab、不用底色块。 */
function SectionHeading({ title }: { title: string }) {
  const { theme, type } = useTheme();
  return (
    <View style={styles.sectionRow}>
      <Text style={[styles.sectionTitle, type.meta, { color: theme.text3 }]}>{title}</Text>
      <View style={[styles.sectionLine, { backgroundColor: theme.line }]} />
    </View>
  );
}

const styles = StyleSheet.create({
  header: {
    paddingHorizontal: space.xl,
    paddingTop: space.lg,
    paddingBottom: space.md,
    flexDirection: 'row',
    alignItems: 'flex-end',
    gap: space.sm,
  },
  backBtn: { width: 32, height: 32, alignItems: 'flex-start', justifyContent: 'center' },
  body: { paddingBottom: 140, gap: space.xl },
  center: { flex: 1, alignItems: 'center', justifyContent: 'center' },
  sectionRow: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: space.sm,
    paddingHorizontal: space.xl,
    marginBottom: space.sm,
  },
  sectionTitle: { letterSpacing: 0.6 },
  sectionLine: { flex: 1, height: StyleSheet.hairlineWidth },
});