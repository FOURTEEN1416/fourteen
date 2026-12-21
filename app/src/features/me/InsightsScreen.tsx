/**
 * 情绪与心理（1.8.0，路径 /me/insights）。
 *
 * 上半：情绪趋势（纯 View 自绘柱状，不引原生图表库）；下半：心理快照
 * （一句话画像 + 特质条 + 强项 / 在意）。数据只读 insightApi；
 * 趋势脏值归一化走 insightModel.normalizeTrend。
 */

import React, { useCallback, useEffect, useState } from 'react';
import { ActivityIndicator, ScrollView, StyleSheet, Text, View } from 'react-native';

import { getEmotionTrend, getPsychSnapshot, type PsychSnapshot } from '../../api/insightApi';
import { AppBar, Card, ErrorState, Screen } from '../../components/ui';
import { useTheme } from '../../theme/ThemeProvider';
import { radius, space } from '../../theme/tokens';

import { normalizeTrend, type EmotionTrendPoint } from './insightModel';

const DAYS_OPTIONS = [7, 14, 30] as const;
const CHART_H = 120;

export default function InsightsScreen({ onBack }: { onBack: () => void }) {
  const { theme, type } = useTheme();
  const [days, setDays] = useState<number>(7);
  const [trend, setTrend] = useState<EmotionTrendPoint[]>([]);
  const [snapshot, setSnapshot] = useState<PsychSnapshot | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async (dayCount: number) => {
    setLoading(true);
    setError(null);
    try {
      const [trendRes, snapRes] = await Promise.all([
        getEmotionTrend(dayCount),
        getPsychSnapshot().catch(() => null),
      ]);
      setTrend(normalizeTrend(trendRes.trend ?? []));
      setSnapshot(snapRes);
    } catch (err) {
      setError(err instanceof Error ? err.message : '情绪与心理暂时读不到');
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load(days);
  }, [load, days]);

  const barHeight = (value: number) => {
    const pct = Math.max(0, Math.min(1, (value + 100) / 200));
    return Math.max(4, CHART_H * pct);
  };

  return (
    <Screen padded={false}>
      <AppBar title="情绪与心理" onBack={onBack} />
      {loading ? (
        <ActivityIndicator style={styles.center} color={theme.accent} />
      ) : error ? (
        <ErrorState message={error} onRetry={() => void load(days)} />
      ) : (
        <ScrollView contentContainerStyle={styles.body} showsVerticalScrollIndicator={false}>
          {/* 趋势天数切换 */}
          <View style={styles.dayRow}>
            {DAYS_OPTIONS.map((d) => (
              <Text
                key={d}
                onPress={() => setDays(d)}
                style={[
                  styles.dayChip,
                  {
                    color: days === d ? theme.accent : theme.text2,
                    borderColor: days === d ? theme.accent : theme.line,
                    backgroundColor: days === d ? theme.accentSoft : theme.surface2,
                  },
                ]}
              >
                {d} 天
              </Text>
            ))}
          </View>

          <Card>
            <Text style={[type.body, { color: theme.text, fontWeight: '600' }]}>情绪趋势</Text>
            {trend.length === 0 ? (
              <Text style={[type.meta, { color: theme.text3, marginTop: space.sm }]}>
                这段时间还没有情绪记录
              </Text>
            ) : (
              <View style={styles.chartWrap}>
                <View style={[styles.baseline, { backgroundColor: theme.line }]} />
                {trend.map((point) => (
                  <View key={point.day} style={styles.barCol}>
                    <Text style={[type.meta, { color: point.value >= 0 ? theme.accent : theme.danger, fontSize: 10 }]} numberOfLines={1}>
                      {point.value}
                    </Text>
                    <View
                      style={[
                        styles.bar,
                        {
                          height: barHeight(point.value),
                          backgroundColor: point.value >= 0 ? theme.accent : theme.danger,
                        },
                      ]}
                    />
                    <Text style={[type.meta, { color: theme.text3, fontSize: 10 }]} numberOfLines={1}>
                      {point.label}
                    </Text>
                  </View>
                ))}
              </View>
            )}
          </Card>

          {/* 心理快照 */}
          <Card>
            <Text style={[type.body, { color: theme.text, fontWeight: '600' }]}>心理快照</Text>
            {!snapshot ? (
              <Text style={[type.meta, { color: theme.text3, marginTop: space.sm }]}>
                快照暂时读不到，多聊几次会慢慢长出来
              </Text>
            ) : (
              <View style={{ gap: space.md }}>
                {snapshot.summary ? (
                  <Text style={[type.body, { color: theme.text, lineHeight: 22 }]}>{snapshot.summary}</Text>
                ) : null}

                {(snapshot.traits ?? []).map((trait) => {
                  const pct = Math.max(0, Math.min(100, trait.value));
                  return (
                    <View key={trait.key}>
                      <View style={styles.traitRow}>
                        <Text style={[type.meta, { color: theme.text2, flex: 1 }]}>{trait.label}</Text>
                        <Text style={[type.meta, { color: theme.text3 }]}>{pct}</Text>
                      </View>
                      <View style={[styles.traitTrack, { backgroundColor: theme.surfaceAlt }]}>
                        <View style={[styles.traitFill, { width: `${pct}%`, backgroundColor: theme.her }]} />
                      </View>
                    </View>
                  );
                })}

                {(snapshot.strengths ?? []).length > 0 ? (
                  <View>
                    <Text style={[type.meta, { color: theme.text3, marginBottom: space.xs }]}>强项</Text>
                    <View style={styles.chipRow}>
                      {snapshot.strengths.map((item) => (
                        <View key={item} style={[styles.chip, { borderColor: theme.line, backgroundColor: theme.surface2 }]}>
                          <Text style={[type.meta, { color: theme.text2 }]}>{item}</Text>
                        </View>
                      ))}
                    </View>
                  </View>
                ) : null}

                {(snapshot.concerns ?? []).length > 0 ? (
                  <View>
                    <Text style={[type.meta, { color: theme.text3, marginBottom: space.xs }]}>在意</Text>
                    <View style={styles.chipRow}>
                      {snapshot.concerns.map((item) => (
                        <View key={item} style={[styles.chip, { borderColor: theme.line, backgroundColor: theme.surface2 }]}>
                          <Text style={[type.meta, { color: theme.text2 }]}>{item}</Text>
                        </View>
                      ))}
                    </View>
                  </View>
                ) : null}
              </View>
            )}
          </Card>
        </ScrollView>
      )}
    </Screen>
  );
}

const styles = StyleSheet.create({
  center: { flex: 1, alignItems: 'center', justifyContent: 'center' },
  body: { paddingHorizontal: space.lg, paddingTop: space.md, paddingBottom: 80, gap: space.md },
  dayRow: { flexDirection: 'row', gap: space.sm },
  dayChip: {
    paddingHorizontal: space.md,
    height: 32,
    borderRadius: radius.button,
    borderWidth: StyleSheet.hairlineWidth,
    textAlign: 'center',
    lineHeight: 32,
  },
  chartWrap: { flexDirection: 'row', alignItems: 'flex-end', gap: 8, marginTop: space.md, height: CHART_H },
  baseline: { position: 'absolute', left: 0, right: 0, bottom: 0, height: StyleSheet.hairlineWidth },
  barCol: { flex: 1, alignItems: 'center', gap: 4, },
  bar: { width: '70%', borderRadius: radius.sm, minHeight: 4 },
  traitRow: { flexDirection: 'row', alignItems: 'center', gap: space.sm, marginBottom: space.xs },
  traitTrack: { height: 6, borderRadius: radius.pill, overflow: 'hidden' },
  traitFill: { height: '100%', borderRadius: radius.pill },
  chipRow: { flexDirection: 'row', flexWrap: 'wrap', gap: space.sm },
  chip: { paddingHorizontal: space.sm, height: 24, borderRadius: radius.pill, borderWidth: StyleSheet.hairlineWidth },
});
