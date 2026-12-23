/**
 * PaperBackdrop —— 纸间皮肤底衬（1.4.4 内页换皮）。
 *
 * 与登录页 LoginScreen 同一套素材与铺法：
 *  - 纸纹显式平铺网格（TILE=360，不依赖各端对 resizeMode="repeat" 的实现差异）；
 *  - 可选右上角水彩（只给四个根 Tab 页，淡彩衬在页眉 / 分组间隙后面）。
 * 绝对定位铺满父容器、pointerEvents="none"；全 App 仅浅色纸面主题。
 */

import React from 'react';
import { Image, StyleSheet, View, useWindowDimensions } from 'react-native';

import { cover } from '../theme/tokens';

const PAPER_GRAIN = require('../../assets/paper/paper-grain.webp');
const WATERCOLOR = require('../../assets/paper/watercolor-corner.webp');
const TILE = 360;

export interface PaperBackdropProps {
  /** 是否在右上角叠一层水彩（根 Tab 页用）。 */
  watercolor?: boolean;
  /** 消皱罩：在纸纹上再压一层纸色半透膜，降低皱褶对比度（聊天页用，让气泡与纸面衔接更柔和）。 */
  calm?: boolean;
}

export function PaperBackdrop({ watercolor = false, calm = false }: PaperBackdropProps) {
  const { width, height } = useWindowDimensions();
  const tileCols = Math.ceil((width + TILE - 1) / TILE);
  const tileRows = Math.ceil((height + TILE) / TILE);
  const columnWidth = Math.min(width, 560);
  // 与登录页同宽（0.96 栏宽）：水彩边落在屏幕边沿，不在页眉里露出一道矩形硬边
  const wcWidth = columnWidth * 0.96;
  const wcHeight = (wcWidth * 470) / 540;

  return (
    <View
      pointerEvents="none"
      importantForAccessibility="no-hide-descendants"
      accessible={false}
      style={[StyleSheet.absoluteFill, styles.wrap]}
    >  {Array.from({ length: tileRows }).map((_, row) => (
        <View key={row} style={styles.grainRow}>
          {Array.from({ length: tileCols }).map((__, col) => (
            <Image key={col} source={PAPER_GRAIN} style={styles.grainTile} />
          ))}
        </View>
      ))}
      {calm ? (
        <View pointerEvents="none" style={[StyleSheet.absoluteFill, { backgroundColor: cover.paperWash }]} />
      ) : null}
      {watercolor ? (
        <Image
          source={WATERCOLOR}
          style={{ position: 'absolute', top: 0, right: 0, width: wcWidth, height: wcHeight }}
          resizeMode="contain"
        />
      ) : null}
    </View>
  );
}

const styles = StyleSheet.create({
  wrap: { overflow: 'hidden' },
  grainRow: { flexDirection: 'row' },
  grainTile: { width: TILE, height: TILE },
});