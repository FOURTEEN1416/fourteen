/**
 * 立绘环绕数据仪表盘（精密 HUD 风格 · 浅色纸感）。
 *
 * 布局：中央大舞台立绘（左 28% / 宽 44%），左右各 3 张参数卡沿上/中/下环绕分布
 * （左栏 left:0 宽 28%，右栏 right:0 宽 28%），卡片绝不压住立绘主体；
 * 卡边引导节点 + 细线指向立绘。趋势用 12 段细环 / 迷你柱表达，不堆成一列普通卡片。
 * 数据来自现有 loaders / contracts，不改契约；空值画成精致 0 刻度仪表，不写丧气文案。
 */

import React from 'react';
import { Pressable, StyleSheet, Text, View, type ViewStyle } from 'react-native';

import { useTheme } from '../../theme/ThemeProvider';
import { radius, space } from '../../theme/tokens';
import type { StatusCenter } from '../../shared/contracts';
import type { PsychSnapshot } from '../../api/insightApi';
import type { EmotionTrendPoint } from '../me/insightModel';

import { Pseudo3DCharacterCard } from './Pseudo3DCharacterCard';
import { clamp01, donutSegments, moodRatio } from './pseudo3dLogic';

interface Props {
  cid: string;
  name: string;
  status: StatusCenter | null;
  miniTrend: EmotionTrendPoint[];
  snapshot: PsychSnapshot | null;
  sentence: string;
  place: string;
  moodWord: string;
  energyWord: string;
  onOpenChat: () => void;
}

export function WorldDashboard({
  cid,
  name,
  status,
  miniTrend,
  snapshot,
  sentence,
  place,
  moodWord,
  energyWord,
  onOpenChat,
}: Props) {
  const { theme, type } = useTheme();
  const trend = miniTrend.slice(-7);
  const emotion = status?.emotion ?? null;
  const intimacy = status?.intimacy ?? null;
  const memoryTotal = status?.memory.total ?? 0;
  const profileFilled = status?.profile_filled ?? false;
  const proactiveAvailable = status?.proactive.available ?? false;
  const proactiveItems = status?.proactive.items?.length ?? 0;

  const latestValue = trend.length ? trend[trend.length - 1].value : 0;
  const latestRatio = moodRatio(latestValue);
  const moodText = emotion?.label || moodWord || '--';
  const energyText = emotion?.energy || energyWord || '--';

  return (
    <View style={styles.root}>
      <View style={styles.stageWrap}>
      {/* 中央立绘舞台：左 29% 起，宽 42%，立绘按 640:512 原比例放大 */}
      <View style={styles.centerStage}>
        <Pseudo3DCharacterCard
          cid={cid}
          name={name}
          moodRatio={latestRatio}
          onOpen={onOpenChat}
        />
      </View>

      {/* 左栏：情绪指数 / 亲密相伴 / 今日精力 */}
      <DashCard side="l" label="情绪指数" theme={theme}>
        <Text style={[type.body, styles.bigWord, { color: theme.text }]} numberOfLines={1}>
          {moodText}
        </Text>
        <View style={styles.gaugeRow}>
          <RingGauge ratio={latestRatio} size={34} />
          <Text style={[type.meta, styles.mini, { color: theme.text2 }]} numberOfLines={1}>
            {`${Math.round(latestRatio * 100)}%`}
          </Text>
        </View>
      </DashCard>

      <DashCard side="l" label="亲密相伴" theme={theme} top="34%">
        <Text style={[type.body, styles.bigWord, { color: theme.text }]} numberOfLines={1}>
          {`${intimacy?.days_together ?? 0} 天`}
        </Text>
        <Text style={[type.meta, styles.mini, { color: theme.text2 }]} numberOfLines={1}>
          {`聊天 ${intimacy?.message_count ?? 0} 条`}
        </Text>
        <View style={[styles.track, { backgroundColor: theme.surfaceAlt }]}>
          <View
            style={[
              styles.trackFill,
              { width: `${clamp01((intimacy?.days_together ?? 0) / 30) * 100}%`, backgroundColor: theme.her },
            ]}
          />
        </View>
      </DashCard>

      <DashCard side="l" label="今日精力" theme={theme} top="64%">
        <Text style={[type.body, styles.bigWord, { color: theme.text }]} numberOfLines={1}>
          {energyText}
        </Text>
        <View style={[styles.track, { backgroundColor: theme.surfaceAlt }]}>
          <View
            style={[styles.trackFill, { width: `${clamp01(latestRatio) * 100}%`, backgroundColor: theme.accent }]}
          />
        </View>
        <Text style={[type.meta, styles.mini, { color: theme.text2 }]} numberOfLines={1}>
          {place || '今日状态'}
        </Text>
      </DashCard>

      {/* 右栏：记忆沉淀 / 主动关怀 / 近 7 日活跃 */}
      <DashCard side="r" label="记忆沉淀" theme={theme}>
        <Text style={[type.body, styles.bigWord, { color: theme.text }]} numberOfLines={1}>
          {`${memoryTotal} 条`}
        </Text>
        <View style={[styles.track, { backgroundColor: theme.surfaceAlt }]}>
          <View
            style={[styles.trackFill, { width: `${clamp01(memoryTotal / 50) * 100}%`, backgroundColor: theme.her }]}
          />
        </View>
        <View style={[styles.chip, { backgroundColor: profileFilled ? theme.accentSoft : theme.surfaceAlt }]}>
          <Text style={[styles.chipText, { color: profileFilled ? theme.accent : theme.text2 }]} numberOfLines={1}>
            {profileFilled ? '画像已就绪' : '画像养成中'}
          </Text>
        </View>
      </DashCard>

      <DashCard side="r" label="主动关怀" theme={theme} top="34%">
        <Text style={[type.body, styles.bigWord, { color: theme.text }]} numberOfLines={1}>
          {`${proactiveItems} 条`}
        </Text>
        <View style={[styles.chip, { backgroundColor: proactiveAvailable ? theme.her : theme.surfaceAlt }]}>
          <Text style={[styles.chipText, { color: proactiveAvailable ? theme.onHer : theme.text2 }]} numberOfLines={1}>
            {proactiveAvailable ? '可搭话' : '待机中'}
          </Text>
        </View>
      </DashCard>

      <DashCard side="r" label="近 7 日活跃" theme={theme} top="64%">
        <MiniBars trend={trend} barColor={(v) => (v >= 0 ? theme.accent : theme.danger)} />
        <Text style={[type.meta, styles.mini, { color: theme.text2 }]} numberOfLines={1}>
          {`${trend.length} 日记录`}
        </Text>
      </DashCard>

      </View>

      {/* 底部半透磨砂胶囊：当前活动一句话，一行不挡脚 */}
      <View style={[styles.capsule, { backgroundColor: theme.surfaceGlass, borderColor: theme.line }]}>
        <Text style={[type.meta, styles.capsuleText, { color: theme.text2 }]} numberOfLines={1}>
          {sentence || place || '--'}
        </Text>
        {moodWord ? (
          <View style={[styles.capsuleChip, { backgroundColor: theme.accentSoft }]}>
            <Text style={[type.meta, styles.chipText, { color: theme.accent }]}>{moodWord}</Text>
          </View>
        ) : null}
      </View>

      {/* 紧凑 CTA：小胶囊，不大蓝 */}
      <Pressable
        onPress={onOpenChat}
        accessibilityRole="button"
        accessibilityLabel="去找她"
        style={[styles.cta, { backgroundColor: theme.accentSoft, borderColor: theme.accent }]}
      >
        <Text style={[type.body, styles.ctaText, { color: theme.accent }]}>去找她</Text>
      </Pressable>
    </View>
  );
}

/** 环绕参数卡：label + 内容区 + 朝向立绘的引导节点。 */
function DashCard({
  side,
  label,
  theme,
  top = '4%',
  children,
}: {
  side: 'l' | 'r';
  label: string;
  theme: ReturnType<typeof useTheme>['theme'];
  top?: string;
  children: React.ReactNode;
}) {
  const { type } = useTheme();
  const haloStyle: ViewStyle =
    side === 'l'
      ? { right: -27, top: '50%' }
      : { left: -27, top: '50%' };
  const dotStyle: ViewStyle =
    side === 'l'
      ? { right: -24, top: '50%' }
      : { left: -24, top: '50%' };
  const lineStyle: ViewStyle =
    side === 'l'
      ? { right: -20, top: '50%', width: 20 }
      : { left: -20, top: '50%', width: 20 };
  return (
    <View
      style={[
        styles.card,
        side === 'l' ? styles.cardL : styles.cardR,
        { top, backgroundColor: theme.surface, borderColor: theme.line },
      ]}
    >
      <View style={[styles.connectorLine, lineStyle, { backgroundColor: theme.line }]} />
      <View style={[styles.connectorHalo, haloStyle, { backgroundColor: theme.accentSoft }]} />
      <View style={[styles.connectorDot, dotStyle, { borderColor: theme.accent, backgroundColor: theme.accent }]} />
      <Text style={[type.meta, styles.label, { color: theme.text3 }]}>{label}</Text>
      {children}
    </View>
  );
}

/** 12 段细环 gauge：按比例点亮。 */
function RingGauge({ ratio, size = 40 }: { ratio: number; size?: number }) {
  const { theme } = useTheme();
  const ticks = donutSegments(12, Math.round(clamp01(ratio) * 12));
  return (
    <View style={{ width: size, height: size }}>
      {ticks.map((t) => (
        <View
          key={t.key}
          style={{ position: 'absolute', width: size, height: size, transform: [{ rotate: `${t.start}deg` }] }}
        >
          <View
            style={{
              position: 'absolute',
              top: 0,
              left: size / 2 - 1.5,
              width: 3,
              height: 8,
              borderRadius: radius.pill,
              backgroundColor: t.filled ? theme.accent : theme.surfaceAlt,
            }}
          />
        </View>
      ))}
    </View>
  );
}

/** 近七日迷你柱：高度由心情比例决定。 */
function MiniBars({ trend, barColor }: { trend: EmotionTrendPoint[]; barColor: (v: number) => string }) {
  const { theme } = useTheme();
  const items = Array.from({ length: 7 }, (_, i) => trend[trend.length - 7 + i] ?? null);
  return (
    <View style={styles.bars}>
      {items.map((t, i) =>
        t ? (
          <View key={t.day ?? i} style={styles.barCol}>
            <View
              style={[styles.bar, { height: 4 + moodRatio(t.value) * 26, backgroundColor: barColor(t.value) }]}
            />
          </View>
        ) : (
          <View key={`empty-${i}`} style={styles.barCol}>
            <View style={[styles.bar, { height: 4, backgroundColor: theme.surfaceAlt }]} />
          </View>
        ),
      )}
    </View>
  );
}

const styles = StyleSheet.create({
  root: { gap: space.sm, marginHorizontal: space.lg },
  stageWrap: { position: 'relative', height: 450 },
  centerStage: { position: 'absolute', left: '28%', width: '44%', top: 0, bottom: 0, overflow: 'visible' },
  card: { position: 'absolute', width: '28%', padding: space.sm, gap: 4, borderRadius: radius.card, borderWidth: StyleSheet.hairlineWidth, zIndex: 5 },
  cardL: { left: 0 },
  cardR: { right: 0 },
  label: { fontSize: 10, letterSpacing: 0.5 },
  bigWord: { fontSize: 18, lineHeight: 24, fontWeight: '700' },
  mini: { fontSize: 11, lineHeight: 15 },
  gaugeRow: { flexDirection: 'row', alignItems: 'center', gap: 4 },
  track: { height: 4, borderRadius: radius.pill, overflow: 'hidden', marginTop: 2 },
  trackFill: { height: '100%', borderRadius: radius.pill },
  chip: {
    alignSelf: 'flex-start',
    maxWidth: '100%',
    height: 22,
    paddingHorizontal: 6,
    borderRadius: radius.pill,
    alignItems: 'center',
    justifyContent: 'center',
  },
  chipText: { fontSize: 11, lineHeight: 14, fontWeight: '500' },
  bars: { flexDirection: 'row', alignItems: 'flex-end', gap: 3, height: 30 },
  barCol: { flex: 1, alignItems: 'center' },
  bar: { width: '70%', borderRadius: radius.sm },
  connectorLine: { position: 'absolute', height: StyleSheet.hairlineWidth },
  connectorHalo: {
    position: 'absolute',
    width: 14,
    height: 14,
    borderRadius: radius.pill,
    opacity: 0.5,
    transform: [{ translateY: -7 }],
  },
  connectorDot: {
    position: 'absolute',
    width: 8,
    height: 8,
    borderRadius: radius.pill,
    borderWidth: StyleSheet.hairlineWidth,
    transform: [{ translateY: -4 }],
  },
  capsule: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: space.sm,
    paddingHorizontal: space.md,
    paddingVertical: space.sm,
    borderRadius: radius.pill,
    borderWidth: StyleSheet.hairlineWidth,
  },
  capsuleText: { flex: 1, fontSize: 13, lineHeight: 18 },
  capsuleChip: {
    height: 22,
    paddingHorizontal: space.sm,
    borderRadius: radius.pill,
    alignItems: 'center',
    justifyContent: 'center',
  },
  cta: {
    alignSelf: 'center',
    height: 38,
    paddingHorizontal: space.xl,
    borderRadius: radius.pill,
    borderWidth: StyleSheet.hairlineWidth,
    alignItems: 'center',
    justifyContent: 'center',
  },
  ctaText: { fontWeight: '600', fontSize: 15 },
});

export default WorldDashboard;
