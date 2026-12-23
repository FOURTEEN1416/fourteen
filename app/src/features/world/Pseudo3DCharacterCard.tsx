/**
 * 伪 3D 立绘舞台（世界页中心）。
 *
 * 分层（由后到前）：纸感衬底 → 同心轨道环 → 48 段精细刻度环 → 地面椭圆接触阴影
 * → 分层立绘（LayeredCharacter：眨眼 / 呼吸 / 视线 / 前发饰物多层视差）→ 高光扫掠层 → 立体铭牌。
 *
 * 交互：按住 / 拖动驱动 perspective 900 下的 rotateX（±10°）/ rotateY（±16°）/
 * rotateZ（±3°），同步把归一化坐标传给 LayeredCharacter 做头 / 前发 / 饰物 / 视线视差；
 * 松手弹簧回正；空闲叠加极轻呼吸与漂浮。点按为摸头反馈（弹一下 + 局部气泡），
 * 进单聊由外层独立 CTA 触发，二者不混用。
 *
 * 不引传感器 / svg / reanimated；仅 RN Animated + PanResponder + expo-linear-gradient。
 * reduce-motion 下停掉循环与手势动效，立体构图保留。
 */

import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  Animated,
  LayoutChangeEvent,
  PanResponder,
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

import { donutSegments, stageTilt, PSEUDO3D_DEFAULTS } from './pseudo3dLogic';

interface Pseudo3DCharacterCardProps {
  cid: string;
  name?: string;
  /** 铭牌上的当前状态词（心情 / 状态短句）；不传只显名字 */
  statusWord?: string;
  /** 左下角标签文案；不传只出头像 */
  caption?: string;
  /** 最新情绪比例 0..1，用于点亮刻度环 */
  moodRatio?: number;
  /** 点按摸头回调（弹一下 + 气泡）；不传则点按仅本地回弹 */
  onPet?: () => void;
  /** 进单聊回调；由外层独立 CTA 触发，不挂在立绘点按上 */
  onOpen?: () => void;
  /** 纯展示静态舞台：关手势、关循环 */
  static?: boolean;
  children?: React.ReactNode;
}

const inOut = (t: number) => 0.5 - Math.cos(Math.PI * t) / 2;

/** 立绘显示宽区间（dp）：放大但不被两侧仪表卡遮住。 */
const CHAR_W_MIN = 180;
const CHAR_W_MAX = 215;

export function Pseudo3DCharacterCard({
  cid,
  name,
  statusWord,
  caption,
  moodRatio = 0.5,
  onPet,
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
  const rz = useRef(new Animated.Value(0)).current;
  const px = useRef(new Animated.Value(0)).current;
  const py = useRef(new Animated.Value(0)).current;
  // 空闲微摆 / 呼吸漂浮 / 按压
  const swayX = useRef(new Animated.Value(0)).current;
  const swayY = useRef(new Animated.Value(0)).current;
  const floatY = useRef(new Animated.Value(0)).current;
  const breath = useRef(new Animated.Value(1)).current;
  const press = useRef(new Animated.Value(1)).current;
  // 摸头回弹
  const [petting, setPetting] = useState(false);
  const petTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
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

  useEffect(
    () => () => {
      if (petTimer.current) clearTimeout(petTimer.current);
    },
    [],
  );

  const onLayout = useCallback((event: LayoutChangeEvent) => {
    const { width, height } = event.nativeEvent.layout;
    setSize((prev) => (Math.abs(prev.w - width) < 0.5 && Math.abs(prev.h - height) < 0.5 ? prev : { w: width, h: height }));
  }, []);

  const applyTilt = useCallback(
    (gx: number, gy: number) => {
      const base = Math.min(size.w, size.h);
      const tilt = stageTilt(gx, gy, base);
      rx.setValue(tilt.rx);
      ry.setValue(tilt.ry);
      rz.setValue(tilt.rz);
      px.setValue(tilt.px);
      py.setValue(tilt.py);
      const nx = Math.max(-1, Math.min(1, gx / (base / 2)));
      const ny = Math.max(-1, Math.min(1, gy / (base / 2)));
      setGaze({ x: nx, y: ny });
    },
    [size.w, size.h, rx, ry, rz, px, py],
  );

  const releaseTilt = useCallback(() => {
    Animated.spring(rx, { toValue: 0, useNativeDriver: true, stiffness: 180, damping: 18 }).start();
    Animated.spring(ry, { toValue: 0, useNativeDriver: true, stiffness: 180, damping: 18 }).start();
    Animated.spring(rz, { toValue: 0, useNativeDriver: true, stiffness: 180, damping: 18 }).start();
    Animated.spring(px, { toValue: 0, useNativeDriver: true, stiffness: 180, damping: 18 }).start();
    Animated.spring(py, { toValue: 0, useNativeDriver: true, stiffness: 180, damping: 18 }).start();
    setGaze({ x: 0, y: 0 });
  }, [rx, ry, rz, px, py]);

  useEffect(() => {
    if (motionDisabled) {
      responderRef.current = null;
      return;
    }
    responderRef.current = PanResponder.create({
      // 不在按下瞬间抢占 responder，纵向滚动交给外层 ScrollView。
      onStartShouldSetPanResponder: () => false,
      // 仅横向 / 斜向拖动接管视角。
      onMoveShouldSetPanResponder: (_, g) =>
        Math.abs(g.dx) > 6 && Math.abs(g.dx) > Math.abs(g.dy) * 1.2,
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

  // 轻点旁路监听：不占 responder，与纵向滚动零冲突。
  const tapStartRef = useRef<{ x: number; y: number; t: number } | null>(null);

  const label = name?.trim() ? `${name} 的立绘` : '她的立绘';
  const charWidth = Math.min(Math.max(size.w * 0.66, CHAR_W_MIN), CHAR_W_MAX);
  const w = size.w || 180;
  const h = size.h || 340;
  const cx = w / 2;
  const cy = h * 0.52;
  const ringFarD = h * 0.82;
  const ringMidD = h * 0.64;
  const ringFrontD = h * 0.47;
  const discD = w * 1.2;
  const tickRadius = h * 0.42;

  // 各层视差系数：背景反向、轨道环分层、人物本位、前景放大。
  // 铁律：rx/ry/rz 单位是「度」，原生驱动把纯数值当「弧度」，
  // 必须 interpolate 成 `${v}deg` 字符串再传给 rotateX / rotateY / rotateZ。
  const rotateXDeg = useMemo(
    () => Animated.add(swayY, rx).interpolate({ inputRange: [-45, 45], outputRange: ['-45deg', '45deg'], extrapolate: 'extend' }),
    [swayY, rx],
  );
  const rotateYDeg = useMemo(
    () => Animated.add(swayX, ry).interpolate({ inputRange: [-45, 45], outputRange: ['-45deg', '45deg'], extrapolate: 'extend' }),
    [swayX, ry],
  );
  const rotateZDeg = useMemo(
    () => rz.interpolate({ inputRange: [-45, 45], outputRange: ['-45deg', '45deg'], extrapolate: 'extend' }),
    [rz],
  );
  const backParallax = useMemo(
    () => ({ transform: [{ translateX: Animated.multiply(px, -0.3) }, { translateY: Animated.multiply(py, -0.3) }] }),
    [px, py],
  );
  const ringFarParallax = useMemo(
    () => ({ transform: [{ translateX: Animated.multiply(px, -0.15) }, { translateY: Animated.multiply(py, -0.15) }] }),
    [px, py],
  );
  const ringNearParallax = useMemo(
    () => ({ transform: [{ translateX: Animated.multiply(px, 0.15) }, { translateY: Animated.multiply(py, 0.15) }] }),
    [px, py],
  );
  const tickParallax = useMemo(
    () => ({ transform: [{ translateX: Animated.multiply(px, 0.3) }, { translateY: Animated.multiply(py, 0.3) }] }),
    [px, py],
  );
  const characterParallax = useMemo(
    () => ({ transform: [{ translateX: px }, { translateY: Animated.add(py, floatY) }] }),
    [px, py, floatY],
  );
  const shadowParallax = useMemo(
    () => ({ transform: [{ translateX: Animated.multiply(px, 0.9) }, { translateY: Animated.multiply(py, 0.9) }] }),
    [px, py],
  );
  const glowParallax = useMemo(
    () => ({ transform: [{ translateX: Animated.multiply(px, 1.35) }, { translateY: Animated.multiply(py, 1.35) }] }),
    [px, py],
  );
  const stageScale = useMemo(() => Animated.multiply(press, breath), [press, breath]);

  // 刻度环：48 根精细径向刻度，按情绪比例点亮。
  const ticks = donutSegments(48, Math.round(Math.max(0, Math.min(1, moodRatio)) * 48));

  const circleAt = (d: number, leftOffset = 0, topOffset = 0) => ({
    position: 'absolute' as const,
    width: d,
    height: d,
    left: cx - d / 2 + leftOffset,
    top: cy - d / 2 + topOffset,
  });

  const handlePet = useCallback(() => {
    setPetting(true);
    if (petTimer.current) clearTimeout(petTimer.current);
    petTimer.current = setTimeout(() => setPetting(false), 1600);
    onPet?.();
  }, [onPet]);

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
        if (!s) return;
        const t = e.nativeEvent;
        if (Math.hypot(t.pageX - s.x, t.pageY - s.y) < 12 && Date.now() - s.t < 450) {
          void lightHaptic().then(handlePet);
        }
      }}
      accessibilityRole="button"
      accessibilityLabel={label}
      accessibilityHint="拖动可转动视角，轻点摸头"
    >
      <Animated.View
        pointerEvents="none"
        style={[
          StyleSheet.absoluteFill,
          {
            transform: [
              { perspective: 900 },
              { rotateX: rotateXDeg },
              { rotateY: rotateYDeg },
              { rotateZ: rotateZDeg },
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

        {/* 48 段精细刻度环 */}
        <Animated.View pointerEvents="none" style={[StyleSheet.absoluteFill, tickParallax]}>
          {ticks.map((t, k) => {
            const angleDeg = k * (360 / 48) - 90;
            const rad = (angleDeg * Math.PI) / 180;
            return (
              <View
                key={t.key}
                style={{
                  position: 'absolute',
                  width: 1.5,
                  height: k % 4 === 0 ? 10 : 7,
                  borderRadius: radius.pill,
                  left: cx + tickRadius * Math.cos(rad) - 0.75,
                  top: cy + tickRadius * Math.sin(rad) - (k % 4 === 0 ? 5 : 3.5),
                  transform: [{ rotate: `${angleDeg + 90}deg` }],
                  backgroundColor: t.filled ? theme.accent : theme.line,
                }}
              />
            );
          })}
        </Animated.View>

        {/* 地面椭圆接触阴影：贴脚低透明，随呼吸轻缩，不出现灰色横条 */}
        <Animated.View pointerEvents="none" style={[StyleSheet.absoluteFill, shadowParallax]}>
          <Animated.View
            style={{
              width: charWidth * 0.62,
              left: cx - charWidth * 0.31,
              bottom: 8,
              height: 14,
              borderRadius: radius.pill,
              backgroundColor: theme.shadow,
              opacity: 0.4,
              transform: [{ scaleX: breath }, { scaleY: breath }],
            }}
          />
        </Animated.View>

        {/* 分层立绘：居中对齐，本位视差 + 漂浮 + 眨眼 / 呼吸 / 视线 */}
        <Animated.View style={[styles.character, characterParallax]}>
          <LayeredCharacter
            charKey={charKey}
            state="idle"
            width={charWidth}
            preview={false}
            lookX={gaze.x}
            lookY={gaze.y}
            petting={petting}
            reduceMotion={reduceMotion}
          />
        </Animated.View>

        {/* 前景细环：放大视差 */}
        <Animated.View pointerEvents="none" style={[StyleSheet.absoluteFill, glowParallax]}>
          <View style={[circleAt(ringFrontD), styles.circleLine, { borderColor: theme.line }]} />
        </Animated.View>

        {/* 高光扫掠层：随倾角移动的低透明纸面高光，不压人物脸部 */}
        <LinearGradient
          pointerEvents="none"
          colors={[theme.glowA, theme.accentSoft, theme.glowB]}
          start={{ x: 0, y: 0 }}
          end={{ x: 1, y: 1 }}
          style={[StyleSheet.absoluteFill, styles.sweep, glowParallax]}
        />
      </Animated.View>

      {/* 立体铭牌：名字 + 当前状态词 */}
      <View style={[styles.plaque, { backgroundColor: theme.surfaceGlass, borderColor: theme.line }]}>
        <Avatar id={cid} name={name} size={22} />
        <Text style={[type.meta, styles.plaqueName, { color: theme.text }]} numberOfLines={1}>
          {name || '她'}
        </Text>
        {statusWord ? (
          <View style={[styles.plaqueChip, { backgroundColor: theme.accentSoft }]}>
            <Text style={[type.meta, styles.plaqueChipText, { color: theme.accent }]} numberOfLines={1}>
              {statusWord}
            </Text>
          </View>
        ) : null}
      </View>

      {/* 仅显式传入 caption 时显示的左下角标签条 */}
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
    <Animated.View style={[StyleSheet.absoluteFill, { transform: [{ scale: stageScale }] }]}>
      {body}
      {children}
    </Animated.View>
  );
}

const styles = StyleSheet.create({
  outer: { width: '100%', height: '100%', overflow: 'visible' },
  circleLine: { borderRadius: radius.pill, borderWidth: StyleSheet.hairlineWidth },
  sweep: { opacity: 0.5, borderRadius: radius.pill },
  character: {
    position: 'absolute',
    top: 0,
    bottom: 0,
    left: 0,
    right: 0,
    alignItems: 'center',
    justifyContent: 'flex-end',
    paddingBottom: 26,
  },
  plaque: {
    position: 'absolute',
    left: '50%',
    bottom: space.sm,
    transform: [{ translateX: '-50%' }],
    flexDirection: 'row',
    alignItems: 'center',
    gap: space.sm,
    maxWidth: '92%',
    paddingRight: space.sm,
    paddingVertical: 4,
    borderRadius: radius.pill,
    borderWidth: StyleSheet.hairlineWidth,
  },
  plaqueName: { fontWeight: '600' },
  plaqueChip: {
    height: 20,
    paddingHorizontal: space.sm,
    borderRadius: radius.pill,
    alignItems: 'center',
    justifyContent: 'center',
  },
  plaqueChipText: { fontSize: 11, lineHeight: 14 },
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
