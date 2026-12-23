/**
 * 无脸信息卡（视觉基座主视觉）。
 *
 * 所有角色位的默认渲染器：不出现真人照片、不堆 emoji；纸感层（硫酸纸衬、纸纹、
 * 墨笔短条）以毛边 / 羽化方式呈现，不做硬边框。纯 RN 实现，不引入新原生依赖。
 *
 * 两种比例：`2:3`（hero 竖卡）/ `1:1`（方形卡）；三档尺寸：
 * `list`（列表行小托）/ `presence`（在场位方卡）/ `hero`（详情 / 封面竖卡）。
 */

import React from 'react';
import {
  Image,
  StyleSheet,
  Text,
  View,
  type ViewStyle,
} from 'react-native';
import { LinearGradient } from 'expo-linear-gradient';

import { useTheme } from '../theme/ThemeProvider';
import { hairline, paper, radius, space } from '../theme/tokens';
import type { PortraitResult } from '../lib/portrait';

export type InfoCardSize = 'list' | 'presence' | 'hero';
export type InfoCardRatio = '2:3' | '1:1';

export interface InfoCardProps {
  /** 名字 */
  name?: string;
  /** 关系称谓 */
  relationship?: string;
  status?: string;
  /** 三句「可接的话」 */
  prompts?: string[];
  size?: InfoCardSize;
  ratio?: InfoCardRatio;
  style?: ViewStyle;
}

const FALLBACK_RELATIONSHIP = '唯一的你';
const FALLBACK_STATUS = '安静地在你身边';
const FALLBACK_PROMPTS = ['今天过得怎么样', '想和你说说话', '记得照顾好自己'];

/** 品牌记号（内置资产，非人脸）：用产品真实 icon 做卡面水印，不再借用启动图。 */
const BRAND_MARK = require('../../assets/icon.png');

function dimensions(size: InfoCardSize, ratio: InfoCardRatio): { width: number; height: number } {
  switch (size) {
    case 'list':
      return { width: 56, height: 56 };
    case 'presence':
      return { width: 96, height: 96 };
    case 'hero':
    default:
      return ratio === '1:1' ? { width: 240, height: 240 } : { width: 240, height: 360 };
  }
}

export function InfoCard({
  name,
  relationship,
  status,
  prompts,
  size = 'presence',
  ratio = '2:3',
  style,
}: InfoCardProps) {
  const { theme, type } = useTheme();
  const dim = dimensions(size, ratio);

  const displayName = (name ?? '').trim() || '未命名';
  const displayRel = (relationship ?? '').trim() || FALLBACK_RELATIONSHIP;
  const displayStatus = (status ?? '').trim() || FALLBACK_STATUS;
  const lines = (prompts && prompts.length > 0 ? prompts : FALLBACK_PROMPTS).slice(0, 3);

  const isList = size === 'list';
  const isPresence = size === 'presence';
  const initial = displayName.charAt(0).toUpperCase();
  const a11yLabel = [displayRel, displayName, displayStatus].filter(Boolean).join(' · ');

  return (
    <View
      style={[{ width: dim.width, height: dim.height }, style]}
      accessible
      accessibilityRole="image"
      accessibilityLabel={a11yLabel}
    >
      {/* 硫酸纸衬：错位半透明层，毛边不做硬投影 */}
      <View
        style={{
          ...StyleSheet.absoluteFill,
          backgroundColor: theme.surfaceGlass,
          opacity: paper.vellumOpacity,
          borderRadius: radius.card,
          transform: [{ translateX: 2 }, { translateY: 3 }],
        }}
      />

      <View
        style={{
          position: 'relative',
          flex: 1,
          borderRadius: radius.card,
          backgroundColor: theme.surface,
          borderWidth: hairline.width,
          borderColor: theme.line,
          overflow: 'hidden',
          padding: isList ? space.sm : space.lg,
        }}
      >
        {/* 顶部纸纹渐变：极浅纤维感，边缘羽化到透明 */}
        <LinearGradient
          colors={[theme.surface2, 'transparent']}
          start={{ x: 0, y: 0 }}
          end={{ x: 0, y: 1 }}
          style={StyleSheet.absoluteFill}
          pointerEvents="none"
        />

        {/* 品牌水印：纸面右下角淡印，不占排版版面 */}
        {!isList && !isPresence ? (
          <Image
            source={BRAND_MARK}
            style={{
              position: 'absolute',
              right: -10,
              bottom: -10,
              width: 96,
              height: 96,
              opacity: 0.1,
            }}
            resizeMode="contain"
            pointerEvents="none"
          />
        ) : null}

        {isList ? (
          <View style={{ flex: 1, alignItems: 'center', justifyContent: 'center' }}>
            <Text
              style={{
                color: theme.her,
                fontSize: 22,
                fontWeight: '600',
                fontFamily: type.title.fontFamily,
              }}
              numberOfLines={1}
            >
              {initial}
            </Text>
          </View>
        ) : (
          <View style={{ flex: 1, justifyContent: 'space-between' }}>
            {/* 上部：称谓 + 名字 + 墨笔短条（presence 紧凑，收掉短条） */}
            <View>
              <Text
                style={[
                  type.meta,
                  { color: theme.text3, letterSpacing: 0.3, textTransform: 'uppercase' },
                ]}
                numberOfLines={1}
              >
                {displayRel}
              </Text>
              <Text
                style={[
                  isPresence ? type.nav : type.title,
                  { color: theme.text, marginTop: space.xs },
                ]}
                numberOfLines={1}
              >
                {displayName}
              </Text>
              {!isPresence ? (
                /* 墨笔短条：铜色圆头，像一笔落在纸上 */
                <View
                  style={{
                    width: paper.inkBar.width,
                    height: paper.inkBar.height,
                    borderRadius: paper.inkBar.radius,
                    backgroundColor: theme.her,
                    marginTop: space.sm,
                  }}
                />
              ) : null}
            </View>

            {/* 下部：状态 + 可接的话（presence 只露一句状态） */}
            <View>
              <Text
                style={[type.body, { color: theme.text2, lineHeight: type.chat.lineHeight }]}
                numberOfLines={isPresence ? 1 : 2}
              >
                {displayStatus}
              </Text>
              {!isPresence ? (
                <View style={{ marginTop: space.md, gap: space.sm }}>
                  {lines.map((line, idx) => (
                    <View
                      key={idx}
                      style={{ flexDirection: 'row', alignItems: 'center', gap: space.sm }}
                    >
                      <View
                        style={{
                          width: 3,
                          height: 12,
                          borderRadius: radius.pill,
                          backgroundColor: theme.her,
                          opacity: 0.7,
                        }}
                      />
                      <Text style={[type.meta, { color: theme.text2, flex: 1 }]} numberOfLines={1}>
                        {line}
                      </Text>
                    </View>
                  ))}
                </View>
              ) : null}
            </View>
          </View>
        )}
      </View>
    </View>
  );
}

/**
 * 肖像管线默认渲染器：`kind: 'info-card'` 由信息卡承接；
 * `custom` / `scene` 由调用方按 source 渲染（本组件只兜底信息卡形态）。
 */
export function InfoCardPortrait({
  portrait,
  size = 'presence',
  ratio = '2:3',
  style,
}: {
  portrait: PortraitResult;
  size?: InfoCardSize;
  ratio?: InfoCardRatio;
  style?: ViewStyle;
}) {
  const { theme } = useTheme();
  const { meta } = portrait;
  // 2026-12-15：有二次元形象（或自定义形象）时直接出图，不再一律画纸感信息卡。
  if (portrait.source) {
    const dim = dimensions(size, ratio);
    return (
      <View
        style={[
          {
            width: dim.width,
            height: dim.height,
            borderRadius: radius.card,
            borderWidth: hairline.width,
            borderColor: theme.line,
            backgroundColor: theme.surface2,
            overflow: 'hidden',
          },
          style,
        ]}
      >
        <Image
          source={portrait.source}
          style={{ width: '100%', height: '100%' }}
          resizeMode="cover"
        />
      </View>
    );
  }
  return (
    <InfoCard
      name={meta.name}
      relationship={meta.relationship}
      status={meta.status}
      prompts={meta.prompts}
      size={size}
      ratio={ratio}
      style={style}
    />
  );
}
