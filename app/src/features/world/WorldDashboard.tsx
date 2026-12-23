/**
 * 她的生活 · 首屏立绘世界舞台。
 *
 * 布局裁决：
 *  - 首屏区域只放立绘世界舞台（原生 OpenGL 3D 网格形变 + 法线/AO 重光照 + 惯性弹簧物理），
 *    「今天」「她身边的人」「深入了解」等其余内容全部由外层 ScrollView 排在舞台下方。
 *  - 周围参数文字仿苹果式透明悬浮排版：不套任何卡片 / 胶囊 / 边框 / 底衬容器，
 *    深色只用于文字；微标装饰条使用浅色 token（accentSoft），彻底去深色块面。
 *  - 字号关闭系统缩放、单行自适应收缩（allowFontScaling=false + adjustsFontSizeToFit），杜绝溢出。
 */

import React from 'react';
import { Pressable, StyleSheet, Text, View, useWindowDimensions } from 'react-native';
import Ionicons from '@expo/vector-icons/Ionicons';

import { useTheme } from '../../theme/ThemeProvider';
import { space, serifFamily } from '../../theme/tokens';
import { useApp } from '../../store/appStore';
import type { StatusCenter, WorldNow } from '../../shared/contracts';
import type { PsychSnapshot } from '../../api/insightApi';
import type { EmotionTrendPoint } from '../me/insightModel';
import { resolveCharacterKey } from '../pet/petLogic';

import { LiveStageNative } from './LiveStageNative';
import { clamp01, moodRatio } from './pseudo3dLogic';

interface Props {
  cid: string;
  name: string;
  status: StatusCenter | null;
  miniTrend: EmotionTrendPoint[];
  snapshot: PsychSnapshot | null;
  now: WorldNow | null;
  sentence: string;
  place: string;
  moodWord: string;
  energyWord: string;
  onOpenChat: () => void;
}

interface FloatItem {
  label: string;
  value: string;
  sub?: string;
}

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
  const { theme } = useTheme();
  const { height: winH } = useWindowDimensions();
  const reduceMotion = useApp((s) => s.settings.reduce_motion);

  // 首屏高度：从角色切换栏下方一直铺满到屏幕底部附近，其余内容自然落进下一屏
  const stageHeight = Math.round(Math.max(520, Math.min(700, winH - 168)));
  const charKey = resolveCharacterKey(cid, name);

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
    energyWord || (energyRatio >= 0.66 ? '充沛' : energyRatio >= 0.33 ? '平稳' : '疲惫');
  const stageText = intimacy?.stage?.trim() || '';
  const placeText = place || now?.place?.name || '';
  const chapterText = now?.chapter?.title?.trim() || '';
  const displayName = name?.trim() || '她';

  const leftItems: FloatItem[] = [
    {
      label: '心情',
      value: moodText,
      sub: trend.length > 0 ? `${trend.length} 日记录` : '初识伊始',
    },
    {
      label: '精力',
      value: energyText,
    },
    {
      label: '亲密',
      value: intimacy && intimacy.days_together > 0 ? `${intimacy.days_together} 天` : '初次相识',
      sub: stageText || undefined,
    },
  ];

  const rightItems: FloatItem[] = [
    {
      label: '记忆',
      value: `${memoryTotal} 条`,
      sub: profileFilled ? '画像已生成' : '画像养成中',
    },
    {
      label: '此刻',
      value: placeText || '未知地点',
      sub: chapterText || undefined,
    },
    {
      label: '主动',
      value: proactiveAvailable ? '可搭话' : '待机中',
      sub: proactiveAvailable ? '在线' : proactiveItems > 0 ? `${proactiveItems} 条储备` : '话题积累中',
    },
  ];

  const halo = {
    textShadowColor: theme.surface,
    textShadowRadius: 7,
    textShadowOffset: { width: 0, height: 0 },
  };
  const floatPositions = [0.14, 0.35, 0.56] as const;

  return (
    <View style={[styles.root, { height: stageHeight }]}>
      {/* 立绘世界舞台：原生 GL 透明画布（直接叠在页面纸纹上），水平拖动转头/光源，轻点摸头 */}
      <LiveStageNative
        character={charKey}
        bgColor={theme.bg}
        reduceMotion={reduceMotion}
        style={StyleSheet.absoluteFill}
      />

      {/* 左列苹果式透明悬浮参数：无底框、无胶囊、深色仅用于字体 */}
      {leftItems.map((item, i) => (
        <View
          key={item.label}
          pointerEvents="none"
          style={[styles.floatLeft, { top: stageHeight * floatPositions[i] }]}
        >
          <FloatMetric item={item} align="left" textColor={theme.text} labelColor={theme.text3} accentSoft={theme.accentSoft} halo={halo} />
        </View>
      ))}

      {/* 右列悬浮参数 */}
      {rightItems.map((item, i) => (
        <View
          key={item.label}
          pointerEvents="none"
          style={[styles.floatRight, { top: stageHeight * floatPositions[i] }]}
        >
          <FloatMetric item={item} align="right" textColor={theme.text} labelColor={theme.text3} accentSoft={theme.accentSoft} halo={halo} />
        </View>
      ))}

      {/* 舞台底部透明悬浮区：名字 / 此刻一句话 / 文本按钮「去找她」 */}
      <View style={styles.bottomZone} pointerEvents="box-none">
        <Text
          numberOfLines={1}
          allowFontScaling={false}
          style={[styles.nameLine, halo, { color: theme.text, fontFamily: serifFamily }]}
        >
          {displayName}
          <Text style={[styles.moodInline, { color: theme.text2 }]} numberOfLines={1} allowFontScaling={false}>
            {`  ·  ${moodText}`}
          </Text>
        </Text>
        <Text
          numberOfLines={1}
          adjustsFontSizeToFit
          allowFontScaling={false}
          style={[styles.sentence, halo, { color: theme.text2 }]}
        >
          {sentence || placeText || '她在忙自己的事'}
        </Text>
        <Pressable
          onPress={onOpenChat}
          accessibilityRole="button"
          accessibilityLabel="去找她"
          hitSlop={8}
          style={styles.ctaBtn}
        >
          <Text style={[styles.ctaText, halo, { color: theme.accent }]} allowFontScaling={false}>去找她</Text>
          <Ionicons name="chevron-forward" size={13} color={theme.accent} style={styles.ctaChevron} />
        </Pressable>
      </View>
    </View>
  );
}

/** 纯文字悬浮指标：任何背景/边框/胶囊都不存在，文字恒单行自适应不溢出。 */
function FloatMetric({
  item,
  align,
  textColor,
  labelColor,
  accentSoft,
  halo,
}: {
  item: FloatItem;
  align: 'left' | 'right';
  textColor: string;
  labelColor: string;
  accentSoft: string;
  halo: object;
}) {
  const isLeft = align === 'left';
  return (
    <View style={[styles.metricInner, isLeft ? styles.alignLeft : styles.alignRight]}>
      <View style={[styles.softTick, { backgroundColor: accentSoft }]} />
      <Text
        numberOfLines={1}
        allowFontScaling={false}
        style={[styles.label, halo, { color: labelColor, textAlign: align }]}
      >
        {item.label}
      </Text>
      <Text
        numberOfLines={1}
        adjustsFontSizeToFit
        allowFontScaling={false}
        style={[styles.value, halo, { color: textColor, textAlign: align }]}
      >
        {item.value}
      </Text>
      {item.sub ? (
        <Text
          numberOfLines={1}
          adjustsFontSizeToFit
          allowFontScaling={false}
          style={[styles.sub, halo, { color: labelColor, textAlign: align }]}
        >
          {item.sub}
        </Text>
      ) : null}
    </View>
  );
}

const styles = StyleSheet.create({
  root: {
    width: '100%',
    position: 'relative',
    marginBottom: space.sm,
  },
  floatLeft: {
    position: 'absolute',
    left: 6,
    width: 112,
    zIndex: 5,
  },
  floatRight: {
    position: 'absolute',
    right: 6,
    width: 112,
    zIndex: 5,
  },
  metricInner: {
    width: '100%',
    paddingVertical: 2,
  },
  alignLeft: { alignItems: 'flex-start' },
  alignRight: { alignItems: 'flex-end' },
  softTick: {
    width: 18,
    height: 3,
    borderRadius: 2,
    marginBottom: 6,
  },
  label: {
    fontSize: 11,
    lineHeight: 15,
    letterSpacing: 1.5,
    marginBottom: 3,
  },
  value: {
    fontSize: 20,
    lineHeight: 25,
    fontWeight: '600',
    width: '100%',
  },
  sub: {
    fontSize: 10,
    lineHeight: 15,
    marginTop: 2,
    width: '100%',
  },
  bottomZone: {
    position: 'absolute',
    left: space.xl,
    right: space.xl,
    bottom: 0,
    alignItems: 'center',
    zIndex: 6,
  },
  nameLine: {
    fontSize: 20,
    lineHeight: 24,
    fontWeight: '500',
  },
  moodInline: {
    fontSize: 12,
    fontWeight: '400',
  },
  sentence: {
    fontSize: 11.5,
    lineHeight: 16,
    marginTop: 2,
    width: '100%',
    textAlign: 'center',
  },
  ctaBtn: {
    marginTop: 0,
    minHeight: 34,
    paddingHorizontal: space.md,
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'center',
    backgroundColor: 'transparent',
  },
  ctaText: {
    fontSize: 14,
    fontWeight: '600',
    letterSpacing: 0.5,
  },
  ctaChevron: {
    marginLeft: 2,
    marginTop: 1,
  },
});

export default WorldDashboard;
