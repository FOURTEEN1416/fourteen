/**
 * 世界·日报：头条大字 + 心情曲线（分段色）+ 地点停留条形（按 minutes 排序）+ 共同人物头像行。
 * 数据来自 GET /world/{cid}/daily（appApi.getDaily），只读；曲线用 View 拼，不引图表库。
 */

import React, { useCallback, useState } from 'react';
import { RefreshControl, ScrollView, StyleSheet, Text, View } from 'react-native';

import { getDaily } from '../../api/appApi';
import type { DailyReport } from '../../shared/contracts';
import { Avatar, Card, EmptyState, ErrorState, SectionLabel, Skeleton } from '../../components/ui';
import { useTheme } from '../../theme/ThemeProvider';
import { radius, space } from '../../theme/tokens';

import { useLoader } from './useLoader';
import { dayLabel, minutesLabel, moodColor } from './format';

interface Props {
  cid: string;
}

const CURVE_H = 72;
const CENTER = CURVE_H / 2;
const AMP = CURVE_H / 2 - 10;

export default function DailyView({ cid }: Props) {
  const { theme, type } = useTheme();
  const loader = useCallback((c: string) => getDaily(c), []);
  const { status, data, error, reload } = useLoader<DailyReport>(cid, loader);
  const [curveWidth, setCurveWidth] = useState(0);
  const isLoading = status === 'loading';

  if (status === 'loading') {
    return (
      <ScrollView contentContainerStyle={styles.skeleton}>
        <Skeleton height={80} width="100%" />
        <Skeleton height={120} width="100%" />
        <Skeleton height={120} width="100%" />
      </ScrollView>
    );
  }

  if (status === 'error') {
    return <ErrorState message={error ?? '读取日报时出错'} onRetry={reload} />;
  }

  const daily = data;
  const hasContent =
    daily && (daily.places.length > 0 || daily.people.length > 0 || daily.mood_curve.length > 0);

  if (!daily || !hasContent) {
    return <EmptyState title="她今天很安静" hint="多聊几句，今天值得说的话会记在这里" />;
  }

  const curve = daily.mood_curve;
  const points = curve.map((point, i) => {
    const x = curve.length === 1 ? curveWidth / 2 : (i / (curve.length - 1)) * (curveWidth - 16) + 8;
    const y = CENTER - (Math.max(-100, Math.min(100, point.value)) / 100) * AMP;
    return { x, y, value: point.value };
  });

  const places = [...daily.places].sort((a, b) => b.minutes - a.minutes);
  const maxMinutes = Math.max(1, ...places.map((p) => p.minutes));

  return (
    <ScrollView
      contentContainerStyle={styles.body}
      refreshControl={<RefreshControl refreshing={isLoading} onRefresh={reload} />}
    >
      {/* 今日头条 */}
      <Card style={styles.headlineCard}>
        <Text style={[type.meta, { color: theme.textDim }]}>{dayLabel(daily.day)}</Text>
        <Text style={[type.body, { color: theme.text, marginTop: space.sm, fontSize: 22, lineHeight: 30, fontWeight: '600' }]}>{daily.headline}</Text>
      </Card>

      {/* 心情曲线：View 拼折线，分段着色 + 中线 */}
      <View style={styles.section}><SectionLabel text="心情起伏" /></View>
      <Card style={styles.curveCard}>
        {curve.length === 0 ? (
          <Text style={[type.meta, { color: theme.textDim }]}>今天还没有情绪起伏可记</Text>
        ) : (
          <View
            style={styles.curve}
            onLayout={(event) => setCurveWidth(event.nativeEvent.layout.width)}
          >
            <View style={[styles.baseline, { backgroundColor: theme.hair }]} />
            {curveWidth > 0
              ? points.slice(0, -1).map((from, i) => {
                  const to = points[i + 1];
                  const dx = to.x - from.x;
                  const dy = to.y - from.y;
                  const len = Math.hypot(dx, dy);
                  const angle = (Math.atan2(dy, dx) * 180) / Math.PI;
                  return (
                    <View
                      key={`seg-${i}`}
                      style={[
                        styles.segment,
                        {
                          left: from.x,
                          top: from.y,
                          width: len,
                          transform: [{ rotate: `${angle}deg` }],
                          backgroundColor: moodColor(from.value, theme.brand, theme.danger, theme.textDim),
                        },
                      ]}
                    />
                  );
                })
              : null}
            {curveWidth > 0
              ? points.map((point, i) => (
                  <View
                    key={`dot-${i}`}
                    style={[
                      styles.dot,
                      {
                        left: point.x - 3.5,
                        top: point.y - 3.5,
                        backgroundColor: moodColor(point.value, theme.brand, theme.danger, theme.textDim),
                      },
                    ]}
                  />
                ))
              : null}
          </View>
        )}
      </Card>

      {/* 去过的地方：停留时长条形，按分钟排序 */}
      {places.length > 0 ? (
        <>
          <View style={styles.section}><SectionLabel text="去过的地方" /></View>
          <Card style={styles.placeList}>
            {places.map((place) => (
              <View key={place.id} style={styles.placeRow}>
                <View style={styles.placeHead}>
                  <Text style={[type.body, { color: theme.text, flex: 1 }]} numberOfLines={1}>
                    {place.name}
                  </Text>
                  <Text style={[type.meta, { color: theme.textDim }]}>{minutesLabel(place.minutes)}</Text>
                </View>
                <View style={[styles.track, { backgroundColor: theme.surfaceAlt }]}>
                  <View
                    style={[
                      styles.fill,
                      {
                        width: `${(place.minutes / maxMinutes) * 100}%`,
                        backgroundColor: theme.brand,
                      },
                    ]}
                  />
                </View>
              </View>
            ))}
          </Card>
        </>
      ) : null}

      {/* 见过的人：头像行 */}
      {daily.people.length > 0 ? (
        <>
          <View style={styles.section}><SectionLabel text="见过的人" /></View>
          <View style={[styles.peopleRow, { backgroundColor: theme.surface, borderColor: theme.hair }]}>
            {daily.people.map((person) => (
              <View key={person.character_id} style={styles.person}>
                <Avatar id={person.character_id} name={person.name} size={48} />
                <Text style={[type.meta, { color: theme.textDim, marginTop: 4 }]} numberOfLines={1}>
                  {person.name}
                </Text>
                <Text style={[type.meta, { color: theme.textDim }]}>{`来往 ${person.count} 次`}</Text>
              </View>
            ))}
          </View>
        </>
      ) : null}
    </ScrollView>
  );
}

const styles = StyleSheet.create({
  body: { paddingVertical: 0 },
  skeleton: { padding: space.lg, gap: space.sm },
  section: { paddingHorizontal: 16 },
  headlineCard: {
    gap: space.xs,
    borderRadius: 0,
    borderLeftWidth: 0,
    borderRightWidth: 0,
    padding: 16,
    marginTop: 8,
    marginBottom: 8,
  },
  curveCard: {
    paddingVertical: space.md,
    paddingHorizontal: 16,
    borderRadius: 0,
    borderLeftWidth: 0,
    borderRightWidth: 0,
    marginTop: 6,
    marginBottom: 8,
  },
  curve: { height: CURVE_H, position: 'relative' },
  baseline: { position: 'absolute', left: 0, right: 0, top: CENTER, height: 0.5 },
  segment: { position: 'absolute', height: 1.5, borderRadius: 1 },
  dot: { position: 'absolute', width: 7, height: 7, borderRadius: 3.5 },
  placeList: {
    gap: space.md,
    borderRadius: 0,
    borderLeftWidth: 0,
    borderRightWidth: 0,
    padding: 16,
    marginTop: 6,
    marginBottom: 8,
  },
  placeRow: { gap: space.xs },
  placeHead: { flexDirection: 'row', alignItems: 'center', gap: space.sm },
  track: { height: 6, borderRadius: radius.pill, overflow: 'hidden' },
  fill: { height: '100%', borderRadius: radius.pill },
  peopleRow: {
    flexDirection: 'row',
    flexWrap: 'wrap',
    gap: space.md,
    padding: 16,
    borderTopWidth: StyleSheet.hairlineWidth,
    borderBottomWidth: StyleSheet.hairlineWidth,
    marginTop: 6,
    marginBottom: 8,
  },
  person: { alignItems: 'center', width: 76 },
});
