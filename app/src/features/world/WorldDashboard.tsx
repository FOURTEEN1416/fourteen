/**
 * 立绘环绕数据仪表盘（精密 HUD 风格 · 浅色纸感）。
 *
 * 三栏并排：左列 3 张仪表卡（宽约 22%）、中央伪 3D 舞台（宽约 56%）、右列 3 张仪表卡，
 * 卡片经细线 + 端点圆点连向中央刻度环，不压住立绘主体。
 *
 * 数据只读真实接口字段：状态中心（情绪 / 亲密 / 记忆 / 主动）、世界此刻（地点 / 精力 / 章节）、
 * 情绪趋势与心理快照。真实为 0 的新账号显示「初次相识 / 暂无记录」等诚实状态，不伪造数值；
 * 不拿一堆 0 糊弄。当前活动横幅整屏只出现一次，进单聊走独立紧凑 CTA。
 */

import React from 'react';
import { Pressable, StyleSheet, Text, View, type ViewStyle } from 'react-native';

import { useTheme } from '../../theme/ThemeProvider';
import { radius, space } from '../../theme/tokens';
import type { StatusCenter, WorldNow } from '../../shared/contracts';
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
  /** 世界此刻原始返回（地点 / 精力 / 章节 / 下一步）；缺失为 null */
  now: WorldNow | null;
  sentence: string;
  place: string;
  moodWord: string;
  energyWord: string;
  onOpenChat: () => void;
}

type Theme = ReturnType<typeof useTheme>['theme'];

export function WorldDashboard({
  cid,
  name,
  status,
  miniTrend,
  snapshot,
  now,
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
  const moodText = emotion?.label || moodWord || '平静';
  const energyRatio = Number.isFinite(now?.energy) ? clamp01((now?.energy ?? 0) / 100) : latestRatio;
  const energyText =
    energyWord || (energyRatio >= 0.66 ? '精力充沛' : energyRatio >= 0.33 ? '平稳' : '有些疲惫');
  const traitCount = snapshot?.traits?.length ?? 0;
  const stageText = intimacy?.stage?.trim() || '';
  const nextText = now?.next?.text?.trim() || '';
  const placeText = place || now?.place?.name || '';
  const chapterText = now?.chapter?.title?.trim() || '';

  return (
    <View style={styles.root}>
      <View style={styles.stageRow}>
        {/* 左栏：心情效价 / 精力状态 / 亲密相伴 */}
        <View style={styles.column}>
          <DashCard side="l" tag="MOOD·01" label="心情效价" theme={theme}>
            <Text style={[type.body, styles.bigWord, { color: theme.text }]} numberOfLines={1}>
              {moodText}
            </Text>
            <View style={styles.gaugeRow}>
              <RingGauge ratio={latestRatio} size={28} />
              <Text style={[type.meta, styles.mini, { color: theme.text2 }]} numberOfLines={1}>
                {`${Math.round(latestRatio * 100)}%`}
              </Text>
            </View>
            <Text style={[type.meta, styles.note, { color: theme.text3 }]} numberOfLines={2}>
              {trend.length > 0 ? `${trend.length} 日记录` : '初识，暂无情绪记录'}
            </Text>
          </DashCard>

          <DashCard side="l" tag="ENERGY·02" label="精力状态" theme={theme}>
            <Text style={[type.body, styles.bigWord, { color: theme.text }]} numberOfLines={1}>
              {energyText}
            </Text>
            <PhaseBar ratio={energyRatio} />
            <Text style={[type.meta, styles.note, { color: theme.text3 }]} numberOfLines={2}>
              {placeText || '今日状态'}
            </Text>
          </DashCard>

          <DashCard side="l" tag="RELATION·03" label="亲密相伴" theme={theme}>
            <Text style={[type.body, styles.bigWord, { color: theme.text }]} numberOfLines={1}>
              {intimacy && intimacy.days_together > 0 ? `${intimacy.days_together} 天` : '初次相识'}
            </Text>
            <View style={[styles.track, { backgroundColor: theme.surfaceAlt }]}>
              <View
                style={[
                  styles.trackFill,
                  { width: `${clamp01((intimacy?.days_together ?? 0) / 30) * 100}%`, backgroundColor: theme.her },
                ]}
              />
            </View>
            <Text style={[type.meta, styles.note, { color: theme.text3 }]} numberOfLines={2}>
              {stageText ? `${stageText}` : `${intimacy?.message_count ?? 0} 条消息`}
            </Text>
          </DashCard>
        </View>

        {/* 中央舞台 */}
        <View style={styles.centerStage}>
          <Pseudo3DCharacterCard
            cid={cid}
            name={name}
            statusWord={moodWord || emotion?.label || undefined}
            moodRatio={latestRatio}
          />
        </View>

        {/* 右栏：记忆画像 / 此刻世界 / 主动连接 */}
        <View style={styles.column}>
          <DashCard side="r" tag="MEMORY·04" label="记忆画像" theme={theme}>
            <Text style={[type.body, styles.bigWord, { color: theme.text }]} numberOfLines={1}>
              {`${memoryTotal} 条`}
            </Text>
            <View style={[styles.chip, { backgroundColor: profileFilled ? theme.accentSoft : theme.surfaceAlt }]}>
              <Text style={[type.meta, styles.chipText, { color: profileFilled ? theme.accent : theme.text2 }]} numberOfLines={1}>
                {profileFilled ? '画像已就绪' : '养成中'}
              </Text>
            </View>
            <Text style={[type.meta, styles.note, { color: theme.text3 }]} numberOfLines={2}>
              {traitCount > 0 ? `${traitCount} 个维度` : '画像积累中'}
            </Text>
          </DashCard>

          <DashCard side="r" tag="WORLD·05" label="此刻世界" theme={theme}>
            <Text style={[type.body, styles.bigWord, { color: theme.text }]} numberOfLines={1}>
              {placeText || '未知地点'}
            </Text>
            <Text style={[type.meta, styles.note, { color: theme.text2 }]} numberOfLines={2}>
              {now?.action?.text || '忙自己的事'}
            </Text>
            {chapterText ? (
              <View style={[styles.chip, { backgroundColor: theme.surfaceAlt }]}>
                <Text style={[type.meta, styles.chipText, { color: theme.text2 }]} numberOfLines={1}>
                  {chapterText}
                </Text>
              </View>
            ) : null}
          </DashCard>

          <DashCard side="r" tag="PROACTIVE·06" label="主动连接" theme={theme}>
            <Text style={[type.body, styles.bigWord, { color: theme.text }]} numberOfLines={1}>
              {proactiveAvailable ? '可搭话' : '待机中'}
            </Text>
            <View style={[styles.dotRow, { backgroundColor: proactiveAvailable ? theme.her : theme.surfaceAlt }]}>
              <Text style={[type.meta, styles.chipText, { color: proactiveAvailable ? theme.onHer : theme.text2 }]} numberOfLines={1}>
                {proactiveAvailable ? '在线' : '离线'}
              </Text>
            </View>
            <Text style={[type.meta, styles.note, { color: theme.text3 }]} numberOfLines={2}>
              {nextText || (proactiveItems > 0 ? `${proactiveItems} 条储备` : '话题积累中')}
            </Text>
          </DashCard>
        </View>
      </View>

      {/* 当前状态横幅：整屏只出现这一次 */}
      <View style={[styles.capsule, { backgroundColor: theme.surfaceGlass, borderColor: theme.line }]}>
        <Text style={[type.meta, styles.capsuleText, { color: theme.text2 }]} numberOfLines={2}>
          {sentence || placeText || '她在忙自己的事'}
        </Text>
      </View>

      {/* 紧凑 CTA：独立进单聊，不挂在立绘点按上 */}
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

/** 环绕参数卡：微标 + 主数值 + 可视化微组件 + 朝向立绘的引导节点。 */
function DashCard({
  side,
  tag,
  label,
  theme,
  children,
}: {
  side: 'l' | 'r';
  tag: string;
  label: string;
  theme: Theme;
  children: React.ReactNode;
}) {
  const { type } = useTheme();
  const haloStyle: ViewStyle = side === 'l' ? { right: -13, top: '50%' } : { left: -13, top: '50%' };
  const dotStyle: ViewStyle = side === 'l' ? { right: -10, top: '50%' } : { left: -10, top: '50%' };
  const lineStyle: ViewStyle = side === 'l' ? { right: -8, top: '50%', width: 8 } : { left: -8, top: '50%', width: 8 };
  return (
    <View
      style={[
        styles.card,
        { borderColor: theme.line, backgroundColor: theme.surface },
      ]}
    >
      <View style={[styles.connectorLine, lineStyle, { backgroundColor: theme.line }]} />
      <View style={[styles.connectorHalo, haloStyle, { backgroundColor: theme.accentSoft }]} />
      <View style={[styles.connectorDot, dotStyle, { borderColor: theme.accent, backgroundColor: theme.accent }]} />
      <Text style={[type.meta, styles.tag, { color: theme.text3 }]} numberOfLines={1}>
        {tag}
      </Text>
      <Text style={[type.badge, styles.cardLabel, { color: theme.text3 }]} numberOfLines={1}>
        {label}
      </Text>
      {children}
    </View>
  );
}

/** 12 段细环 gauge：按比例点亮。 */
function RingGauge({ ratio, size = 32 }: { ratio: number; size?: number }) {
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
              height: 7,
              borderRadius: radius.pill,
              backgroundColor: t.filled ? theme.accent : theme.surfaceAlt,
            }}
          />
        </View>
      ))}
    </View>
  );
}

/** 5 段相位条：按比例点亮段规。 */
function PhaseBar({ ratio }: { ratio: number }) {
  const { theme } = useTheme();
  const segments = donutSegments(5, Math.round(clamp01(ratio) * 5));
  return (
    <View style={styles.phaseRow}>
      {segments.map((s) => (
        <View
          key={s.key}
          style={[
            styles.phaseSeg,
            { backgroundColor: s.filled ? theme.accent : theme.surfaceAlt },
          ]}
        />
      ))}
    </View>
  );
}

const styles = StyleSheet.create({
  root: { gap: space.sm, marginHorizontal: space.lg },
  stageRow: { flexDirection: 'row', alignItems: 'stretch', height: 336, gap: space.sm, marginTop: space.xs },
  column: { flex: 1, gap: space.sm, justifyContent: 'space-between' },
  centerStage: { flex: 3, overflow: 'visible' },
  card: {
    flex: 1,
    paddingHorizontal: 6,
    paddingVertical: space.xs,
    gap: 3,
    borderRadius: radius.card,
    borderWidth: StyleSheet.hairlineWidth,
    zIndex: 5,
    justifyContent: 'center',
  },
  tag: { fontSize: 8, letterSpacing: 0 },
  cardLabel: { fontSize: 10, letterSpacing: 0, marginBottom: 1 },
  bigWord: { fontSize: 15, lineHeight: 20, fontWeight: '700' },
  mini: { fontSize: 10, lineHeight: 14 },
  note: { fontSize: 10, lineHeight: 13 },
  gaugeRow: { flexDirection: 'row', alignItems: 'center', gap: 4, marginTop: 2 },
  track: { height: 4, borderRadius: radius.pill, overflow: 'hidden', marginTop: 4 },
  trackFill: { height: '100%', borderRadius: radius.pill },
  chip: {
    alignSelf: 'flex-start',
    maxWidth: '100%',
    height: 20,
    marginTop: 2,
    paddingHorizontal: 5,
    borderRadius: radius.pill,
    alignItems: 'center',
    justifyContent: 'center',
  },
  dotRow: {
    alignSelf: 'flex-start',
    height: 20,
    marginTop: 2,
    paddingHorizontal: 5,
    borderRadius: radius.pill,
    alignItems: 'center',
    justifyContent: 'center',
  },
  chipText: { fontSize: 10, lineHeight: 13, fontWeight: '500' },
  phaseRow: { flexDirection: 'row', gap: 3, marginTop: 6 },
  phaseSeg: { flex: 1, height: 5, borderRadius: radius.pill },
  connectorLine: { position: 'absolute', height: StyleSheet.hairlineWidth },
  connectorHalo: {
    position: 'absolute',
    width: 12,
    height: 12,
    borderRadius: radius.pill,
    opacity: 0.5,
    transform: [{ translateY: -6 }],
  },
  connectorDot: {
    position: 'absolute',
    width: 7,
    height: 7,
    borderRadius: radius.pill,
    borderWidth: StyleSheet.hairlineWidth,
    transform: [{ translateY: -3.5 }],
  },
  capsule: {
    flexDirection: 'row',
    alignItems: 'center',
    paddingHorizontal: space.md,
    paddingVertical: space.sm,
    borderRadius: radius.pill,
    borderWidth: StyleSheet.hairlineWidth,
  },
  capsuleText: { flex: 1, fontSize: 13, lineHeight: 18 },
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
