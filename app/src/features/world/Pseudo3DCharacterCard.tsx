/**
 * 伪 3D 立绘舞台（世界页中心）。
 *
 * 分层（由后到前）：纸感衬底渐变 → 同心轨道环 → 刻度环 → 地面扁投影 → 分层立绘 → 前景细环 → 标签条。
 * 交互：拖动产生 perspective 倾斜（rotateX/rotateY，deg 字符串）+ 分层视差；松手弹簧回正；
 * 空闲缓慢微摆 + 呼吸漂浮；触摸位置同时驱动 LayeredCharacter 视线跟随（lookX/lookY）。
 *
 * 立绘必须走 LayeredCharacter（preview=false 开启眨眼/呼吸/发丝摆动/待机小动作）；
 * 不使用 life-* 场景图替换主立绘。降级：reduce-motion / static 时静态展示；缺层素材跳过。
 * 不引传感器 / svg / reanimated；仅 RN Animated + PanResponder + expo-linear-gradient。
 */

import React, { useCallback, useEffect, useRef, useState } from 'react';
import {
  Animated,
  LayoutChangeEvent,
  PanResponder,
  Pressable,
  StyleSheet,
  Text,
  View,
} from 'react-native';
import { LinearGradient } from 'expo-linear-gradient';

import { Avatar } from '../../components/Avatar';
import { useApp } from '../../store/appStore';
import { useTheme } from '../../theme/ThemeProvider';
import { radius, space } from '../../theme/tokens';
import { light as lightHaptic } from '../../lib/haptics';
import { resolveCharacterKey } from '../pet/petLogic';
import { LayeredCharacter } from '../pet/LayeredCharacter';

import { donutSegments, normalizeTilt, PSEUDO3D_DEFAULTS } from './pseudo3dLogic';

interface Pseudo3DCharacterCardProps {
  cid: string;
  name?: string;
  /** 左下角标签文案；不传只出头像 */
  caption?: string;
  aspectRatio?: number;
  /** 最新情绪比例 0..1，用于点亮刻度环 */
  moodRatio?: number;
  /** 轻点回调（如去找她）；不传则舞台不可点 */
  onOpen?: () => void;
  /** 纯展示静态舞台：关手势、关循环 */
  static?: boolean;
  children?: React.ReactNode;
}

const inOut = (t: number) => 0.5 - Math.cos(Math.PI * t) / 2;

export function Pseudo3DCharacterCard({
  cid,
  name,
  caption,
  moodRatio = 0.5,
  onOpen,
  static: isStatic = false,
  children,
}: Pseudo3DCharacterCardProps) {
  const { theme, type } = useTheme();
  const reduceMotion = useApp((s) => s.settings.reduce_motion);
  const charKey = resolveCharacterKey(cid, name);

  const [size, setSize] = useState({ w: 0, h: 0 });
  const responderRef = useRef<ReturnType<typeof PanResponder.create> | null>(null);

  // 触摸倾斜 / 视差
  const rx = useRef(new Animated.Value(0)).current;
  const ry = useRef(new Animated.Value(0)).current;
  const px = useRef(new Animated.Value(0)).current;
  const py = useRef(new Animated.Value(0)).current;
  // 空闲微摆 / 呼吸漂浮 / 按压
  const swayX = useRef(new Animated.Value(0)).current;
  const swayY = useRef(new Animated.Value(0)).current;
  const floatY = useRef(new Animated.Value(0)).current;
  const breath = useRef(new Animated.Value(1)).current;
  const press = useRef(new Animated.Value(1)).current;
  // 视线跟随坐标（触摸归一化 [-1,1]，静止回中）
  const [gaze, setGaze] = useState({ x: 0, y: 0 });

  const motionDisabled = isStatic || reduceMotion;

  useEffect(() => {
    if (motionDisabled) {
      swayX.setValue(0);
      swayY.setValue(0);
      floatY.setValue(0);
      breath.setValue(1);
      return;
    }
    const idleTilt = PSEUDO3D_DEFAULTS.idleTilt;
    const swayXLoop = Animated.loop(
      Animated.sequence([
        Animated.timing(swayX, { toValue: idleTilt, duration: 4200, easing: inOut, useNativeDriver: true }),
        Animated.timing(swayX, { toValue: -idleTilt, duration: 4200, easing: inOut, useNativeDriver: true }),
      ]),
    );
    const swayYLoop = Animated.loop(
      Animated.sequence([
        Animated.timing(swayY, { toValue: idleTilt * 0.6, duration: 3600, easing: inOut, useNativeDriver: true }),
        Animated.timing(swayY, { toValue: -idleTilt * 0.6, duration: 3600, easing: inOut, useNativeDriver: true }),
      ]),
    );
    const floatLoop = Animated.loop(
      Animated.sequence([
        Animated.timing(floatY, { toValue: -4, duration: PSEUDO3D_DEFAULTS.breathDuration, easing: inOut, useNativeDriver: true }),
        Animated.timing(floatY, { toValue: 0, duration: PSEUDO3D_DEFAULTS.breathDuration, easing: inOut, useNativeDriver: true }),
      ]),
    );
    const breathLoop = Animated.loop(
      Animated.sequence([
        Animated.timing(breath, { toValue: 1.015, duration: PSEUDO3D_DEFAULTS.breathDuration, easing: inOut, useNativeDriver: true }),
        Animated.timing(breath, { toValue: 1, duration: PSEUDO3D_DEFAULTS.breathDuration, easing: inOut, useNativeDriver: true }),
      ]),
    );
    swayXLoop.start();
    swayYLoop.start();
    floatLoop.start();
    breathLoop.start();
    return () => {
      swayXLoop.stop();
      swayYLoop.stop();
      floatLoop.stop();
      breathLoop.stop();
    };
  }, [motionDisabled, swayX, swayY, floatY, breath]);

  const onLayout = useCallback((event: LayoutChangeEvent) => {
    const { width, height } = event.nativeEvent.layout;
    setSize({ w: width, h: height });
  }, []);

  const applyTilt = useCallback(
    (gx: number, gy: number) => {
      const base = Math.min(size.w, size.h);
      const tilt = normalizeTilt(gx, gy, base);
      rx.setValue(tilt.rx);
      ry.setValue(tilt.ry);
      px.setValue(tilt.px);
      py.setValue(tilt.py);
      const nx = Math.max(-1, Math.min(1, gx / (base / 2)));
      const ny = Math.max(-1, Math.min(1, gy / (base / 2)));
      setGaze({ x: nx, y: ny });
    },
    [size.w, size.h, rx, ry, px, py],
  );

  const releaseTilt = useCallback(() => {
    Animated.spring(rx, { toValue: 0, useNativeDriver: true, stiffness: 180, damping: 18 }).start();
    Animated.spring(ry, { toValue: 0, useNativeDriver: true, stiffness: 180, damping: 18 }).start();
    Animated.spring(px, { toValue: 0, useNativeDriver: true, stiffness: 180, damping: 18 }).start();
    Animated.spring(py, { toValue: 0, useNativeDriver: true, stiffness: 180, damping: 18 }).start();
    setGaze({ x: 0, y: 0 });
  }, [rx, ry, px, py]);

  useEffect(() => {
    if (motionDisabled) {
      responderRef.current = null;
      return;
    }
    responderRef.current = PanResponder.create({
      // 不在按下瞬间抢占 responder，纵向滚动完全交给外层 ScrollView（原生驱动不被阻塞）。
      onStartShouldSetPanResponder: () => false,
      // 仅横向拖动接管旋转视角。
      onMoveShouldSetPanResponder: (_, g) =>
        Math.abs(g.dx) > 6 && Math.abs(g.dx) > Math.abs(g.dy) * 1.5,
      onShouldBlockNativeResponder: () => false,
      onPanResponderTerminationRequest: () => true,
      onPanResponderGrant: () => {
        Animated.spring(press, { toValue: 0.98, useNativeDriver: true, stiffness: 260, damping: 20 }).start();
      },
      onPanResponderMove: (evt) => {
        applyTilt(evt.nativeEvent.locationX - size.w / 2, evt.nativeEvent.locationY - size.h / 2);
      },
      onPanResponderRelease: () => {
        Animated.spring(press, { toValue: 1, useNativeDriver: true, stiffness: 260, damping: 20 }).start();
        releaseTilt();
      },
      onPanResponderTerminate: () => {
        Animated.spring(press, { toValue: 1, useNativeDriver: true, stiffness: 260, damping: 20 }).start();
        releaseTilt();
      },
    });
  }, [motionDisabled, applyTilt, releaseTilt, size.w, size.h, press]);

  // 轻点互动走原生 touch 事件旁路监听（不占 responder，与纵向滚动零冲突）。
  const tapStartRef = useRef<{ x: number; y: number; t: number } | null>(null);

  const label = name?.trim() ? `${name} 的立绘` : '她的立绘';
  // 立绘画布宽：人物主体（含头发约画布宽 50%）稳定落在左右卡之间（卡间走廊宽约 191dp）。
  const charWidth = Math.min(Math.max(size.w * 1.55, 240), 290);
  const w = size.w || 180;
  const h = size.h || 450;
  const cx = w / 2;
  const cy = h * 0.55;
  const ringFarD = h * 0.8;
  const ringMidD = h * 0.63;
  const ringFrontD = h * 0.46;
  const discD = w * 1.25;
  const tickRadius = h * 0.415;

  // 各层视差系数：背景反向、轨道环分层、人物本位、前景放大。
  // 铁律：rx/ry/swayX/swayY 数值单位是「度」，但原生驱动把纯数值当「弧度」，
  // 必须 interpolate 成 `${v}deg` 字符串再传给 rotateX / rotateY。
  const rotateXDeg = Animated.add(swayY, rx).interpolate({
    inputRange: [-45, 45],
    outputRange: ['-45deg', '45deg'],
    extrapolate: 'extend',
  });
  const rotateYDeg = Animated.add(swayX, ry).interpolate({
    inputRange: [-45, 45],
    outputRange: ['-45deg', '45deg'],
    extrapolate: 'extend',
  });
  const backParallax = {
    transform: [
      { translateX: Animated.multiply(px, -0.3) },
      { translateY: Animated.multiply(py, -0.3) },
    ],
  };
  const ringFarParallax = {
    transform: [
      { translateX: Animated.multiply(px, -0.15) },
      { translateY: Animated.multiply(py, -0.15) },
    ],
  };
  const ringNearParallax = {
    transform: [
      { translateX: Animated.multiply(px, 0.15) },
      { translateY: Animated.multiply(py, 0.15) },
    ],
  };
  const tickParallax = {
    transform: [
      { translateX: Animated.multiply(px, 0.3) },
      { translateY: Animated.multiply(py, 0.3) },
    ],
  };
  const characterParallax = {
    transform: [
      { translateX: px },
      { translateY: Animated.add(py, floatY) },
    ],
  };
  const shadowParallax = {
    transform: [
      { translateX: Animated.multiply(px, 0.9) },
      { translateY: Animated.multiply(py, 0.9) },
    ],
  };
  const glowParallax = {
    transform: [
      { translateX: Animated.multiply(px, 1.35) },
      { translateY: Animated.multiply(py, 1.35) },
    ],
  };

  // 刻度环：20 根径向刻度，按情绪比例点亮（0..1）；坐标直接由 (cx, cy) 三角定位，不受父级尺寸影响。
  const ticks = donutSegments(20, Math.round(Math.max(0, Math.min(1, moodRatio)) * 20));

  const circleAt = (d: number, leftOffset = 0, topOffset = 0) => ({
    position: 'absolute' as const,
    width: d,
    height: d,
    left: cx - d / 2 + leftOffset,
    top: cy - d / 2 + topOffset,
  });

  const body = (
    <View
      style={styles.outer}
      onLayout={onLayout}
      {...(responderRef.current?.panHandlers ?? {})}
      onTouchStart={(e) => {
        const t = e.nativeEvent;
        tapStartRef.current = { x: t.pageX, y: t.pageY, t: Date.now() };
      }}
      onTouchEnd={(e) => {
        const s = tapStartRef.current;
        tapStartRef.current = null;
        if (!s || !onOpen) return;
        const t = e.nativeEvent;
        if (Math.hypot(t.pageX - s.x, t.pageY - s.y) < 12 && Date.now() - s.t < 450) {
          void lightHaptic().then(onOpen);
        }
      }}
      accessibilityRole={onOpen ? 'button' : undefined}
      accessibilityLabel={label}
      accessibilityHint="拖动可转动视角，轻点可互动"
    >
      <Animated.View
        pointerEvents="none"
        style={[
          StyleSheet.absoluteFill,
          {
            transform: [
              { perspective: 1000 },
              { rotateX: rotateXDeg },
              { rotateY: rotateYDeg },
            ],
          },
        ]}
      >
        {/* 纸感圆盘衬底：居中正圆柔光盘 */}
        <Animated.View pointerEvents="none" style={[StyleSheet.absoluteFill, backParallax]}>
          <View
            style={[
              circleAt(discD),
              styles.circleLine,
              { backgroundColor: theme.surface, borderColor: theme.line },
            ]}
          />
        </Animated.View>

        {/* 同心轨道细圆环（按真实圆心定位，非椭圆） */}
        <Animated.View pointerEvents="none" style={[StyleSheet.absoluteFill, ringFarParallax]}>
          <View style={[circleAt(ringFarD), styles.circleLine, { borderColor: theme.line }]} />
        </Animated.View>
        <Animated.View pointerEvents="none" style={[StyleSheet.absoluteFill, ringNearParallax]}>
          <View style={[circleAt(ringMidD), styles.circleLine, { borderColor: theme.line }]} />
        </Animated.View>

        {/* 刻度环：20 根细刻度 */}
        <Animated.View pointerEvents="none" style={[StyleSheet.absoluteFill, tickParallax]}>
          {ticks.map((t, k) => {
            const angleDeg = k * 18 - 90;
            const rad = (angleDeg * Math.PI) / 180;
            return (
              <View
                key={t.key}
                style={{
                  position: 'absolute',
                  width: 2,
                  height: 9,
                  borderRadius: radius.pill,
                  left: cx + tickRadius * Math.cos(rad) - 1,
                  top: cy + tickRadius * Math.sin(rad) - 4.5,
                  transform: [{ rotate: `${angleDeg + 90}deg` }],
                  backgroundColor: t.filled ? theme.accent : theme.line,
                }}
              />
            );
          })}
        </Animated.View>

        {/* 地面扁投影：贴脚低透明 */}
        <Animated.View pointerEvents="none" style={[StyleSheet.absoluteFill, shadowParallax]}>
          <View
            style={[
              styles.groundShadowEllipse,
              {
                width: charWidth * 0.56,
                left: cx - charWidth * 0.28,
                bottom: 8,
                backgroundColor: theme.shadow,
              },
            ]}
          />
        </Animated.View>

        {/* 分层立绘：按 512×640 原比例放大（不拉伸），居中对齐，本位视差 + 漂浮 + 眨眼/呼吸/视线 */}
        <Animated.View style={[styles.character, characterParallax]}>
          <LayeredCharacter
            charKey={charKey}
            state="idle"
            width={charWidth}
            preview={false}
            lookX={gaze.x}
            lookY={gaze.y}
            reduceMotion={reduceMotion}
          />
        </Animated.View>

        {/* 前景细环：放大视差 */}
        <Animated.View pointerEvents="none" style={[StyleSheet.absoluteFill, glowParallax]}>
          <View style={[circleAt(ringFrontD), styles.circleLine, { borderColor: theme.line }]} />
        </Animated.View>
      </Animated.View>

      {/* 标签条：仅显式传入 caption 时显示 */}
      {caption ? (
        <View style={[styles.label, { backgroundColor: theme.surfaceGlass, borderColor: theme.line }]}>
          <Avatar id={cid} name={name} size={24} />
          <Text style={[type.meta, { color: theme.text2 }]} numberOfLines={1}>
            {caption}
          </Text>
        </View>
      ) : null}
    </View>
  );

  return (
    <Animated.View style={[StyleSheet.absoluteFill, { transform: [{ scale: Animated.multiply(press, breath) }] }]}>
      {body}
      {children}
    </Animated.View>
  );
}

const styles = StyleSheet.create({
  outer: { width: '100%', height: '100%', overflow: 'visible' },
  circleLine: { borderRadius: radius.pill, borderWidth: StyleSheet.hairlineWidth },
  groundShadowEllipse: {
    position: 'absolute',
    height: 16,
    borderRadius: radius.pill,
    opacity: 0.5,
  },
  character: {
    position: 'absolute',
    top: 0,
    bottom: 0,
    left: 0,
    right: 0,
    alignItems: 'center',
    justifyContent: 'flex-end',
    paddingBottom: 14,
  },
  label: {
    position: 'absolute',
    left: space.lg,
    bottom: space.md,
    flexDirection: 'row',
    alignItems: 'center',
    gap: space.sm,
    paddingRight: 10,
    paddingVertical: 4,
    borderRadius: radius.pill,
    borderWidth: StyleSheet.hairlineWidth,
  },
});

export default Pseudo3DCharacterCard;
