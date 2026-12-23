/**
 * 她的生活 ·「今天」可视化生活流。
 *
 * 不再是竖排文字时间轴：顶部为早/午/晚/夜时段密度光带（每段刻度小条 + 标签计数），
 * 下方为带场景插画的宽幅横滑生活卡（场景图 / 渐变艺术底 + 底部局部深色渐变遮罩叠标签标题）。
 * 接口与加载逻辑保持不变；无活动时展示优雅占位卡，不空洞。
 *
 * 作为连续页的一块渲染（inline），不自带页级滚动容器；只有单独整页复用时才包 ScrollView。
 */

import React, { useCallback, useMemo } from 'react';
import { Ionicons } from '@expo/vector-icons';
import { Image, ScrollView, StyleSheet, Text, View } from 'react-native';
import { LinearGradient } from 'expo-linear-gradient';

import { getLife } from '../../api/appApi';
import type { CharacterPhotoKey, WorldLife } from '../../shared/contracts';
import { ErrorState, SectionLabel, Skeleton } from '../../components/ui';
import { useTheme } from '../../theme/ThemeProvider';
import { radius, space } from '../../theme/tokens';
import { characterImage } from '../../lib/characterImage';

import { useLoader } from './useLoader';
import { clock } from './format';
import { daypartOf, type Daypart } from './pseudo3dLogic';

interface Props {
  cid: string;
  /** 连续页里的内嵌模式：不包页级 ScrollView、不出页级留白 */
  inline?: boolean;
  refreshKey?: number;
}

interface LifeItem {
  ts: number;
  text: string;
  event_id: string;
}

const WEEKDAYS = ['周日', '周一', '周二', '周三', '周四', '周五', '周六'];

const DAYPART_META: Record<Daypart, { label: string; icon: string }> = {
  morning: { label: '早', icon: 'restaurant-outline' },
  noon: { label: '午', icon: 'book-outline' },
  evening: { label: '晚', icon: 'time-outline' },
  night: { label: '夜', icon: 'moon-outline' },
};

/** 本地日期 →「12月14日 周日」 */
function dayLabel(d: Date): string {
  const wd = WEEKDAYS[d.getDay()] ?? '';
  return `${d.getMonth() + 1}月${d.getDate()}日 ${wd}`;
}

/** 文案关键词 → 活动图标。 */
function iconFor(text: string): string {
  if (/饭|煮|炒|面|菜|蛋|吃|食/.test(text)) return 'restaurant-outline';
  if (/书|读|看|字|报|信|笔/.test(text)) return 'book-outline';
  if (/衣|洗|晾|叠/.test(text)) return 'shirt-outline';
  if (/走|路|街|市|买|逛/.test(text)) return 'walk-outline';
  if (/茶|咖啡|音乐|歌|琴/.test(text)) return 'headset-outline';
  if (/窗|坐|闲|发呆/.test(text)) return 'sunny-outline';
  return 'time-outline';
}

/** 文案 / 时段 → 无脸生活场景图键；未收录返回 null 走渐变艺术底。 */
function sceneKeyFor(dp: Daypart, text: string): CharacterPhotoKey | null {
  if (/饭|煮|炒|面|菜|蛋|吃|食|番茄/.test(text)) return 'life-tomato';
  if (/书|读|写|工|课|桌|笔|报|信|学|电脑|手机|回复|聊/.test(text)) return 'life-desk';
  if (/窗|落|黄昏|散步|街|闲|晚/.test(text)) return 'life-dusk';
  return dp === 'night' ? 'life-desk' : dp === 'evening' ? 'life-dusk' : 'life-tomato';
}

const DP_ORDER: Daypart[] = ['morning', 'noon', 'evening', 'night'];
const DP_SCENE: Record<Daypart, CharacterPhotoKey> = {
  morning: 'life-tomato',
  noon: 'life-desk',
  evening: 'life-dusk',
  night: 'life-dusk',
};
const DP_LINE: Record<Daypart, string> = {
  morning: '晨光与热乎的早饭',
  noon: '窗边的一点专注',
  evening: '落日把影子拉长',
  night: '留一盏灯慢慢收尾',
};

export default function LifeView({ cid, inline = false, refreshKey = 0 }: Props) {
  const { theme, type } = useTheme();
  const loader = useCallback((c: string) => getLife(c), []);
  const { status, data, error, reload } = useLoader<WorldLife>(cid, loader, refreshKey);

  const today = useMemo<LifeItem[]>(() => {
    const raw = [...(data?.today ?? [])].sort((a, b) => a.ts - b.ts);
    // 「回复」等 2–3 字的机械回执不算生活片段；过滤后为空才回退原始列表。
    const meaningful = raw.filter((i) => i.text.trim().length >= 4);
    return meaningful.length > 0 ? meaningful : raw;
  }, [data]);
  const summary = today.length > 0 ? today[today.length - 1].text : null;
  const tomorrow = useMemo(() => (data?.tomorrow ?? []).slice(0, 3), [data]);

  const dateLabel = useMemo(() => {
    const ref = today.length > 0 ? today[today.length - 1].ts : Date.now() / 1000;
    return dayLabel(new Date(ref * 1000));
  }, [today]);

  // 时段分布计数
  const counts = useMemo(() => {
    const c: Record<Daypart, number> = { morning: 0, noon: 0, evening: 0, night: 0 };
    today.forEach((i) => c[daypartOf(i.ts)]++);
    return c;
  }, [today]);

  const imageCid = cid === 'fourteen' ? 'shisi' : cid;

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

  const total = today.length;
  const gradientFor = (dp: Daypart): [string, string] =>
    dp === 'morning'
      ? [theme.accentSoft, theme.surface2]
      : dp === 'noon'
        ? [theme.brandSoft, theme.surface2]
        : dp === 'evening'
          ? [theme.surfaceAlt, theme.surface2]
          : [theme.surface2, theme.surfaceAlt];

  const scenePool: CharacterPhotoKey[] = ['life-tomato', 'life-desk', 'life-dusk'];
  let lastUsedScene: CharacterPhotoKey | null = null;
  const distinctSceneKey = (dp: Daypart, text: string): CharacterPhotoKey => {
    let key = sceneKeyFor(dp, text) ?? DP_SCENE[dp];
    if (key === lastUsedScene) {
      const nextIdx = (scenePool.indexOf(key) + 1) % scenePool.length;
      key = scenePool[nextIdx];
    }
    lastUsedScene = key;
    return key;
  };

  // 横滑流由「今日片段 + 明日预告卡」组成（真实接口数据），避免只有 1 条时大片留白。
  const flowItems = [
    ...today.map((item) => ({ key: item.event_id, ts: item.ts, text: item.text, tag: clock(item.ts), upcoming: false })),
    ...tomorrow.map((item, i) => ({
      key: `tmr-card-${i}`,
      ts: item.at,
      text: item.text,
      tag: `明天 ${clock(item.at)}`,
      upcoming: true,
    })),
  ];

  const content = (
    <>
      {/* 日期 + 今日一句话 */}
      <View style={styles.head}>
        <Text style={[type.meta, { color: theme.text3 }]} numberOfLines={1}>
          {dateLabel}
        </Text>
        <Text
          style={{
            color: summary ? theme.text : theme.text2,
            fontSize: summary ? 18 : 15,
            lineHeight: summary ? 24 : 22,
            fontWeight: '600',
            fontFamily: type.title.fontFamily,
          }}
          numberOfLines={2}
        >
          {summary || '今天的故事正慢慢落笔'}
        </Text>
      </View>

      {/* 时段密度光带：早/午/晚/夜 四段，刻度小条 + 标签计数 */}
      <View style={styles.band}>
        {DP_ORDER.map((dp) => {
          const ratio = total === 0 ? 0.18 : counts[dp] / total;
          return (
            <View key={dp} style={styles.bandCol}>
              <Text style={[type.meta, styles.bandLabel, { color: theme.text3 }]}>
                {DAYPART_META[dp].label}
              </Text>
              <View style={[styles.bandTrack, { backgroundColor: theme.surfaceAlt }]}>
                <View
                  style={[
                    styles.bandFill,
                    {
                      height: `${Math.max(12, ratio * 100)}%`,
                      borderRadius: radius.pill,
                      backgroundColor: total === 0 ? theme.line : theme.accent,
                    },
                  ]}
                />
              </View>
              <Text style={[type.meta, styles.bandCount, { color: theme.text2 }]}>
                {total === 0 ? '·' : counts[dp]}
              </Text>
            </View>
          );
        })}
      </View>

      {/* 宽幅横滑生活卡：场景图 / 渐变艺术底 + 底部局部深色遮罩叠标签标题 */}
      <ScrollView horizontal showsHorizontalScrollIndicator={false} contentContainerStyle={styles.flow}>
        {flowItems.length === 0
          ? DP_ORDER.map((dp) => {
              const scene = characterImage(imageCid, DP_SCENE[dp]);
              const [g0] = gradientFor(dp);
              return (
                <View
                  key={`dp-${dp}`}
                  style={[styles.activityCard, { borderColor: theme.line, backgroundColor: theme.surface2 }]}
                >
                  {scene ? (
                    <Image source={scene} style={styles.cardImg} resizeMode="cover" />
                  ) : (
                    <View style={[styles.cardBg, { backgroundColor: g0 }]}>
                      <View style={[styles.artOrb, { backgroundColor: theme.surface }]} />
                      <Ionicons name={DAYPART_META[dp].icon as never} size={80} color={theme.brand} style={styles.artWatermark} />
                    </View>
                  )}
                  <LinearGradient
                    pointerEvents="none"
                    colors={['transparent', theme.overlay]}
                    locations={[0, 1]}
                    start={{ x: 0, y: 0 }}
                    end={{ x: 0, y: 1 }}
                    style={styles.cardScrim}
                  />
                  <View style={styles.cardTop}>
                    <View style={[styles.iconChip, { backgroundColor: theme.surface }]}>
                      <Ionicons name={DAYPART_META[dp].icon as never} size={14} color={theme.accent} />
                    </View>
                  </View>
                  <View style={styles.cardBottom}>
                    <Text style={[type.meta, styles.cardTime, { color: theme.onAccent }]}>
                      {DAYPART_META[dp].label}
                    </Text>
                    <Text style={[type.chat, styles.cardTitle, { color: theme.onAccent }]} numberOfLines={2}>
                      {DP_LINE[dp]}
                    </Text>
                  </View>
                </View>
              );
            })
          : flowItems.map((item) => {
          const dp = daypartOf(item.ts);
          const sceneKey = distinctSceneKey(dp, item.text);
          const scene = characterImage(imageCid, sceneKey);
          const [g0] = gradientFor(dp);
          return (
            <View
              key={item.key}
              style={[
                styles.activityCard,
                item.upcoming ? styles.upcomingCard : null,
                { borderColor: theme.line, backgroundColor: theme.surface2 },
              ]}
            >
              {scene ? (
                <Image source={scene} style={styles.cardImg} resizeMode="cover" />
              ) : (
                <View style={[styles.cardBg, { backgroundColor: g0 }]}>
                  <View style={[styles.artOrb, { backgroundColor: theme.surface }]} />
                  <Ionicons
                    name={iconFor(item.text) as never}
                    size={84}
                    color={theme.brand}
                    style={styles.artWatermark}
                  />
                </View>
              )}
              <LinearGradient
                pointerEvents="none"
                colors={['transparent', theme.overlay]}
                locations={[0, 1]}
                start={{ x: 0, y: 0 }}
                end={{ x: 0, y: 1 }}
                style={styles.cardScrim}
              />
              <View style={styles.cardTop}>
                <View style={[styles.iconChip, { backgroundColor: theme.surface }]}>
                  <Ionicons name={iconFor(item.text) as never} size={14} color={theme.accent} />
                </View>
              </View>
              <View style={styles.cardBottom}>
                <Text style={[type.meta, styles.cardTime, { color: theme.onAccent }]}>{item.tag}</Text>
                <Text style={[type.chat, styles.cardTitle, { color: theme.onAccent }]} numberOfLines={2}>
                  {item.text}
                </Text>
              </View>
            </View>
          );
        })}
      </ScrollView>

      {/* 明天：紧凑事件胶囊流 */}
      {tomorrow.length > 0 ? (
        <View style={styles.tomorrow}>
          <SectionLabel text="明天" />
          <View style={styles.tomorrowChips}>
            {tomorrow.map((item, i) => (
              <View key={`tmr-${i}`} style={[styles.tomorrowChip, { borderColor: theme.line, backgroundColor: theme.surface2 }]}>
                <Text style={[type.meta, { color: theme.text3 }]}>{clock(item.at)}</Text>
                <Text style={[type.chat, { color: theme.text2, flex: 1 }]} numberOfLines={2}>
                  {item.text}
                </Text>
              </View>
            ))}
          </View>
        </View>
      ) : null}
    </>
  );

  if (inline) {
    return (
      <View style={[styles.card, { backgroundColor: theme.surface, borderColor: theme.line }]}>
        {content}
      </View>
    );
  }

  return (
    <ScrollView contentContainerStyle={styles.body} showsVerticalScrollIndicator={false}>
      {content}
    </ScrollView>
  );
}

const styles = StyleSheet.create({
  body: { paddingBottom: 122 },
  skeleton: { padding: space.lg, gap: space.md },
  skeletonPage: { paddingBottom: 122 },
  pagePad: { marginHorizontal: space.lg },
  card: {
    borderRadius: radius.card,
    borderWidth: StyleSheet.hairlineWidth,
    padding: space.lg,
    gap: space.md,
  },
  head: { gap: space.xs },
  emptyBand: { alignItems: 'center', gap: space.sm, paddingVertical: space.lg },
  band: { flexDirection: 'row', gap: space.sm },
  bandCol: { flex: 1, alignItems: 'center', gap: space.xs },
  bandLabel: { fontSize: 11, lineHeight: 15 },
  bandTrack: { width: '64%', height: 38, borderRadius: radius.pill, overflow: 'hidden', justifyContent: 'flex-end' },
  bandFill: { width: '100%' },
  bandCount: { fontSize: 11, lineHeight: 15 },
  flow: { gap: space.sm, paddingVertical: space.xs },
  activityCard: {
    width: 210,
    height: 160,
    borderRadius: radius.card,
    borderWidth: StyleSheet.hairlineWidth,
    overflow: 'hidden',
  },
  cardBg: StyleSheet.absoluteFill,
  cardImg: { position: 'absolute', left: 0, top: 0, width: 210, height: 160 },
  cardScrim: { position: 'absolute', left: 0, right: 0, bottom: 0, height: 58 },
  upcomingCard: { opacity: 0.78 },
  artOrb: { position: 'absolute', width: 160, height: 160, borderRadius: 80, right: -36, top: -40, opacity: 0.55 },
  artWatermark: { position: 'absolute', right: 14, top: 32, opacity: 0.28 },
  cardTop: { position: 'absolute', top: space.sm, left: space.sm, flexDirection: 'row', gap: space.sm },
  iconChip: {
    width: 28,
    height: 28,
    borderRadius: radius.pill,
    alignItems: 'center',
    justifyContent: 'center',
  },
  cardBottom: { position: 'absolute', left: space.sm, right: space.sm, bottom: space.sm, gap: 2 },
  cardTime: { fontSize: 11, lineHeight: 15, opacity: 0.85 },
  cardTitle: { fontSize: 14, lineHeight: 19, fontWeight: '600' },
  tomorrow: { marginTop: space.xs },
  tomorrowChips: { flexDirection: 'row', flexWrap: 'wrap', gap: space.sm },
  tomorrowChip: {
    flexBasis: '47%',
    flexDirection: 'row',
    gap: space.sm,
    padding: space.sm,
    borderRadius: radius.card,
    borderWidth: StyleSheet.hairlineWidth,
    alignItems: 'flex-start',
  },
});
