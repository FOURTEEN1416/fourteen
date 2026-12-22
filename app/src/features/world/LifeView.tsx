/**
 * 她的生活 ·「今天」段：纵向时间线——左侧圆点 + 竖连线，右侧 HH:mm + 一句话。
 *
 * 作为连续页的一块渲染（inline），不自带滚动容器、不画 AppBar，
 * 由外层「她的生活」页面统一滚动；只有单独作为整页复用时才包 ScrollView。
 */

import React, { useCallback, useMemo } from 'react';
import { Ionicons } from '@expo/vector-icons';
import { ScrollView, StyleSheet, Text, View } from 'react-native';

import { getLife } from '../../api/appApi';
import type { WorldLife } from '../../shared/contracts';
import { EmptyState, ErrorState, SectionLabel, Skeleton } from '../../components/ui';
import { useTheme } from '../../theme/ThemeProvider';
import { radius, space } from '../../theme/tokens';

import { useLoader } from './useLoader';
import { clock } from './format';

interface Props {
  cid: string;
  /** 连续页里的内嵌模式：不包 ScrollView、不出页级留白 */
  inline?: boolean;
  refreshKey?: number;
}

interface LifeItem {
  ts: number;
  text: string;
  event_id: string;
}

const WEEKDAYS = ['周日', '周一', '周二', '周三', '周四', '周五', '周六'];

/** 本地日期 →「12月14日 周日」 */
function dayLabel(d: Date): string {
  const wd = WEEKDAYS[d.getDay()] ?? '';
  return `${d.getMonth() + 1}月${d.getDate()}日 ${wd}`;
}

export default function LifeView({ cid, inline = false, refreshKey = 0 }: Props) {
  const { theme, type } = useTheme();
  const loader = useCallback((c: string) => getLife(c), []);
  const { status, data, error, reload } = useLoader<WorldLife>(cid, loader, refreshKey);
  const isLoading = status === 'loading';

  // 今天条目按时间正序；摘要取最后一条
  const today = useMemo<LifeItem[]>(
    () => [...(data?.today ?? [])].sort((a, b) => a.ts - b.ts),
    [data],
  );
  const summary = today.length > 0 ? today[today.length - 1].text : null;
  const tomorrow = useMemo(() => (data?.tomorrow ?? []).slice(0, 3), [data]);

  const dateLabel = useMemo(() => {
    const ref = today.length > 0 ? today[today.length - 1].ts : Date.now() / 1000;
    return dayLabel(new Date(ref * 1000));
  }, [today]);

  if (status === 'loading') {
    return (
      <View style={[styles.skeleton, inline ? null : styles.skeletonPage]}>
        <Skeleton height={44} width="100%" />
        <Skeleton height={44} width="100%" />
        <Skeleton height={44} width="100%" />
      </View>
    );
  }

  if (status === 'error') {
    return <ErrorState message={error ?? '读取她的这一天时出错'} onRetry={reload} />;
  }

  if (today.length === 0) {
    return (
      <EmptyState
        icon={<Ionicons name="sunny-outline" size={22} color={theme.her} />}
        title="她今天还没做什么特别的事"
        hint="等她想起来会告诉你"
      />
    );
  }

  const renderRow = (item: LifeItem, index: number, total: number, muted: boolean) => {
    const last = index === total - 1;
    const dotColor = muted ? theme.text3 : theme.her;
    return (
      <View key={item.event_id} style={styles.row}>
        <View style={styles.rail}>
          <View style={[styles.dot, { backgroundColor: dotColor }]} />
          {last ? null : <View style={[styles.railLine, { backgroundColor: theme.line }]} />}
        </View>
        <View style={styles.bodyRow}>
          <Text style={[type.meta, { color: theme.text3, width: 44 }]}>{clock(item.ts)}</Text>
          <Text
            style={[type.chat, { color: muted ? theme.text2 : theme.text, flex: 1 }]}
            numberOfLines={3}
          >
            {item.text}
          </Text>
        </View>
      </View>
    );
  };

  const content = (
    <>
      {/* 今天的一句话：最后一条 */}
      {summary ? (
        <View style={styles.summary}>
          <Text
            style={{
              color: theme.text,
              fontSize: 18,
              lineHeight: 24,
              fontWeight: '600',
              fontFamily: type.title.fontFamily,
            }}
          >
            {summary}
          </Text>
        </View>
      ) : null}

      {/* 今天时间线 */}
      <View style={styles.timeline}>{today.map((item, i) => renderRow(item, i, today.length, false))}</View>

      {/* 明天：前三条，灰化预告 */}
      {tomorrow.length > 0 ? (
        <View style={styles.tomorrow}>
          <SectionLabel text="明天" />
          <View style={styles.tomorrowList}>
            {tomorrow.map((item, i) =>
              renderRow(
                { ts: item.at, text: item.text, event_id: `tmr-${i}` },
                i,
                tomorrow.length,
                true,
              ),
            )}
          </View>
        </View>
      ) : null}
    </>
  );

  const dateBlock = (
    <View style={styles.dateRow}>
      <Text style={[type.meta, { color: theme.text3 }]} numberOfLines={1}>
        {dateLabel}
      </Text>
    </View>
  );

  // 内嵌：只出内容，滚动交给外层连续页；独立成页时才自己滚、自己下拉刷新。
  if (inline) {
    return (
      <View style={[styles.card, { backgroundColor: theme.surface, borderColor: theme.line }]}>
        {dateBlock}
        {content}
      </View>
    );
  }

  return (
    <ScrollView contentContainerStyle={styles.body} showsVerticalScrollIndicator={false}>
      {dateBlock}
      {content}
    </ScrollView>
  );
}

const styles = StyleSheet.create({
  body: { paddingBottom: 122 },
  skeleton: { padding: space.lg, gap: space.md },
  skeletonPage: { paddingBottom: 122 },
  card: {
    marginHorizontal: space.lg,
    borderRadius: radius.card,
    borderWidth: StyleSheet.hairlineWidth,
    padding: space.lg,
    gap: space.md,
  },
  dateRow: { paddingTop: 0, paddingBottom: 0 },
  summary: { paddingTop: 0, paddingBottom: space.xs },
  timeline: { gap: 12 },
  tomorrow: { marginTop: space.md },
  tomorrowList: { gap: 12 },
  row: {
    flexDirection: 'row',
    gap: space.md,
    minHeight: 40,
    paddingVertical: space.xs,
    borderRadius: radius.list,
  },
  rail: { width: 12, alignItems: 'center' },
  dot: { width: 10, height: 10, borderRadius: 5, marginTop: 6 },
  railLine: { width: 1, flex: 1, marginTop: 3 },
  bodyRow: { flex: 1, flexDirection: 'row', alignItems: 'center', gap: space.md },
});
