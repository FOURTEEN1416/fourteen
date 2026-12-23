/**
 * Live2D-like 分层角色组件（桌宠 / 世界页共用）。
 *
 * 分层来自 `assets/pets/layers/<char>/<state>/`（见 layer_ir.json）：
 * 后发 → 身体 → 脸 → 眼（开 / 闭互斥）→ 嘴（含开口型）→ 前发 → 饰物。
 *
 * 动效（全部 useNativeDriver 的 transform / opacity）：
 *  - 呼吸：胸肩 / 头微动 scaleY + translateY 循环；
 *  - 眨眼：随机 2–5s 闭眼 120ms，eyes_open ↔ eyes_closed 层互斥；
 *  - 视差 / 倾斜：触摸 / 拖动归一化坐标驱动头、前发、饰物分层位移；
 *  - 视线跟随：眼睛层小幅 translate 到注视方向；
 *  - 发丝 / 饰物二阶弹簧摆动；说话时嘴层开合；按压回弹由外层包裹。
 *
 * 降级：仅 reduce-motion 时不挂循环 / 弹簧 / 眨眼；预览态保留全部生命感动效；缺层素材渲染跳过。
 */

import React, { useEffect, useMemo, useRef, useState } from 'react';
import {
  Animated,
  Image,
  StyleSheet,
  type StyleProp,
  type ViewStyle,
} from 'react-native';

import {
  PET_SPRITE_RATIO,
  nextIdleActionAt,
  pickIdleAction,
  type PetCharacter,
  type PetState,
} from './petLogic';
import {
  BLINK_DEFAULTS,
  LAYER_ORDER,
  gazeOffset,
  layerParallax,
  layerVisible,
  nextBlinkAt,
  STATE_MOTION,
  type LayerId,
} from './live2dLogic';
import { LIGHTING_SOURCES, RIG_OVERLAY_SOURCES, STATE_LAYER_SOURCES } from './live2dAssets';

interface LayeredCharacterProps {
  charKey: PetCharacter;
  state: PetState;
  /** 说话中：嘴层切换开口型 */
  speaking?: boolean;
  /** 摸头反馈：整帧轻轻弹一下再回落 */
  petting?: boolean;
  /** 触摸 / 拖动归一化坐标 [-1,1]；不传保持中性 */
  lookX?: number;
  lookY?: number;
  /** 系统减少动效：唯一静态降级开关 */
  reduceMotion?: boolean;
  /** 预览态：仅用于面板/世界页布局，不关闭呼吸、眨眼、视线与待机小动作 */
  preview?: boolean;
  /** 显示宽度 dp；高度按精灵画布比例 640/512 */
  width?: number;
  style?: StyleProp<ViewStyle>;
}

const PARALLAX_MAX = 10;
const HEAD_DEPTH = 1.0;
const FRONT_DEPTH = 1.15;

export function LayeredCharacter({
  charKey,
  state,
  speaking = false,
  petting = false,
  lookX = 0,
  lookY = 0,
  reduceMotion = false,
  preview = false,
  width = 120,
  style,
}: LayeredCharacterProps) {
  // 预览态仍保持呼吸/眨眼/视线/待机小动作；仅 reduce-motion 整体静态降级。
  const motionDisabled = reduceMotion;
  const flags = STATE_MOTION[state] ?? STATE_MOTION.idle;

  // 呼吸 / 摇摆动画值
  const breath = useRef(new Animated.Value(1)).current;
  const breathY = useRef(new Animated.Value(0)).current;
  const sway = useRef(new Animated.Value(0)).current;
  // 歪头角度（deg）与轻跳上浮量（dp）
  const tilt = useRef(new Animated.Value(0)).current;
  const hopY = useRef(new Animated.Value(0)).current;
  // 摸头回弹缩放（1 = 常态）
  const bounce = useRef(new Animated.Value(1)).current;

  // 头 / 前发 / 视线视差动画值
  const headX = useRef(new Animated.Value(0)).current;
  const headY = useRef(new Animated.Value(0)).current;
  const frontX = useRef(new Animated.Value(0)).current;
  const frontY = useRef(new Animated.Value(0)).current;
  const gazeX = useRef(new Animated.Value(0)).current;
  const gazeY = useRef(new Animated.Value(0)).current;

  const [blinking, setBlinking] = useState(false);
  const timersRef = useRef<ReturnType<typeof setTimeout>[]>([]);

  // 呼吸 + 摇摆循环；周期彼此错开相位，静态降级时回落到恒等。
  useEffect(() => {
    if (motionDisabled) {
      breath.setValue(1);
      breathY.setValue(0);
      sway.setValue(0);
      tilt.setValue(0);
      hopY.setValue(0);
      return;
    }
    const breathLoop = Animated.loop(
      Animated.sequence([
        Animated.timing(breath, { toValue: 1.04, duration: 1700, useNativeDriver: true }),
        Animated.timing(breath, { toValue: 1, duration: 1700, useNativeDriver: true }),
      ]),
    );
    const breathYLoop = Animated.loop(
      Animated.sequence([
        Animated.timing(breathY, { toValue: -3, duration: 2100, useNativeDriver: true }),
        Animated.timing(breathY, { toValue: 0, duration: 2100, useNativeDriver: true }),
      ]),
    );
    const swayLoop = Animated.loop(
      Animated.sequence([
        Animated.timing(sway, { toValue: 1.4, duration: 2300, useNativeDriver: true }),
        Animated.timing(sway, { toValue: -1.4, duration: 2300, useNativeDriver: true }),
      ]),
    );
    breathLoop.start();
    breathYLoop.start();
    swayLoop.start();
    return () => {
      breathLoop.stop();
      breathYLoop.stop();
      swayLoop.stop();
    };
  }, [motionDisabled, breath, breathY, sway, tilt, hopY]);

  // 待机小动作：随机间隔张望 / 歪头 / 轻跳 / 视线游移，做完回中性。
  useEffect(() => {
    if (motionDisabled) return;
    let alive = true;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const runs: Animated.CompositeAnimation[] = [];

    const settle = () => {
      Animated.spring(headX, { toValue: 0, stiffness: 180, damping: 16, useNativeDriver: true }).start();
      Animated.spring(headY, { toValue: 0, stiffness: 180, damping: 16, useNativeDriver: true }).start();
      Animated.spring(tilt, { toValue: 0, stiffness: 200, damping: 15, useNativeDriver: true }).start();
      Animated.spring(hopY, { toValue: 0, stiffness: 200, damping: 15, useNativeDriver: true }).start();
      Animated.spring(gazeX, { toValue: 0, stiffness: 200, damping: 22, useNativeDriver: true }).start();
      Animated.spring(gazeY, { toValue: 0, stiffness: 200, damping: 22, useNativeDriver: true }).start();
    };

    const perform = (action: string) => {
      switch (action) {
        case 'look-left':
          Animated.spring(headX, { toValue: -5, stiffness: 160, damping: 16, useNativeDriver: true }).start();
          Animated.spring(gazeX, { toValue: -3, stiffness: 200, damping: 22, useNativeDriver: true }).start();
          break;
        case 'look-right':
          Animated.spring(headX, { toValue: 5, stiffness: 160, damping: 16, useNativeDriver: true }).start();
          Animated.spring(gazeX, { toValue: 3, stiffness: 200, damping: 22, useNativeDriver: true }).start();
          break;
        case 'tilt':
          runs.push(
            Animated.timing(tilt, { toValue: Math.random() > 0.5 ? -4 : 4, duration: 260, useNativeDriver: true }),
          );
          runs[runs.length - 1].start();
          break;
        case 'hop':
          runs.push(
            Animated.sequence([
              Animated.timing(hopY, { toValue: -6, duration: 130, useNativeDriver: true }),
              Animated.spring(hopY, { toValue: 0, stiffness: 220, damping: 14, useNativeDriver: true }),
            ]),
          );
          runs[runs.length - 1].start();
          break;
        case 'wander':
          Animated.spring(gazeX, { toValue: Math.random() * 4 - 2, stiffness: 200, damping: 22, useNativeDriver: true }).start();
          Animated.spring(gazeY, { toValue: Math.random() * 2 - 1, stiffness: 200, damping: 22, useNativeDriver: true }).start();
          break;
        default:
          break;
      }
      const back = setTimeout(settle, 900);
      timersRef.current.push(back);
    };

    const schedule = () => {
      if (!alive) return;
      perform(pickIdleAction(Date.now()));
      timer = setTimeout(schedule, nextIdleActionAt(Date.now()) - Date.now());
    };
    timer = setTimeout(schedule, 2600);

    return () => {
      alive = false;
      if (timer) clearTimeout(timer);
      runs.forEach((r) => r.stop());
    };
  }, [motionDisabled, headX, headY, tilt, hopY, gazeX, gazeY, timersRef]);

  // 摸头回弹：轻轻顶起 + 小跳再落回；静态降级时保持常态。
  useEffect(() => {
    if (motionDisabled || !petting) {
      bounce.setValue(1);
      hopY.setValue(0);
      return;
    }
    bounce.setValue(1);
    hopY.setValue(0);
    const bounceAnim = Animated.sequence([
      Animated.timing(bounce, { toValue: 1.08, duration: 120, useNativeDriver: true }),
      Animated.spring(bounce, { toValue: 1, stiffness: 220, damping: 14, useNativeDriver: true }),
    ]);
    const hopAnim = Animated.sequence([
      Animated.timing(hopY, { toValue: -7, duration: 120, useNativeDriver: true }),
      Animated.spring(hopY, { toValue: 0, stiffness: 220, damping: 14, useNativeDriver: true }),
    ]);
    bounceAnim.start();
    hopAnim.start();
    return () => {
      bounceAnim.stop();
      hopAnim.stop();
    };
  }, [motionDisabled, petting, bounce, hopY]);

  // 眨眼调度：可眨眼状态下随机间隔闭眼 120ms。
  useEffect(() => {
    timersRef.current.forEach(clearTimeout);
    timersRef.current = [];
    setBlinking(false);
    if (motionDisabled || !flags.blink) return;

    const schedule = () => {
      const start = nextBlinkAt(Date.now());
      const openTimer = setTimeout(() => {
        setBlinking(true);
        const closeTimer = setTimeout(() => {
          setBlinking(false);
          schedule();
        }, BLINK_DEFAULTS.closedMs);
        timersRef.current.push(closeTimer);
      }, Math.max(0, start - Date.now()));
      timersRef.current.push(openTimer);
    };
    schedule();
    return () => {
      timersRef.current.forEach(clearTimeout);
      timersRef.current = [];
    };
  }, [motionDisabled, flags.blink]);

  // 视差 / 视线：跟随触摸归一化坐标，弹簧回中。
  useEffect(() => {
    if (motionDisabled) {
      headX.setValue(0);
      headY.setValue(0);
      frontX.setValue(0);
      frontY.setValue(0);
      gazeX.setValue(0);
      gazeY.setValue(0);
      return;
    }
    const head = layerParallax(lookX, lookY, HEAD_DEPTH, PARALLAX_MAX);
    const front = layerParallax(lookX, lookY, FRONT_DEPTH, PARALLAX_MAX);
    const gaze = flags.gaze ? gazeOffset(lookX, lookY) : { x: 0, y: 0 };
    Animated.spring(headX, { toValue: head.x, useNativeDriver: true, stiffness: 160, damping: 18 }).start();
    Animated.spring(headY, { toValue: head.y, useNativeDriver: true, stiffness: 160, damping: 18 }).start();
    Animated.spring(frontX, { toValue: front.x, useNativeDriver: true, stiffness: 120, damping: 14 }).start();
    Animated.spring(frontY, { toValue: front.y, useNativeDriver: true, stiffness: 120, damping: 14 }).start();
    Animated.spring(gazeX, { toValue: gaze.x, useNativeDriver: true, stiffness: 200, damping: 22 }).start();
    Animated.spring(gazeY, { toValue: gaze.y, useNativeDriver: true, stiffness: 200, damping: 22 }).start();
  }, [motionDisabled, lookX, lookY, flags.gaze, headX, headY, frontX, frontY, gazeX, gazeY]);

  const stateLayers = STATE_LAYER_SOURCES[charKey]?.[state] ?? {};
  const overlays = RIG_OVERLAY_SOURCES[charKey] ?? {};

  const sourceFor = (layer: LayerId) => {
    if (layer === 'eyes_closed') return overlays.eyes_closed;
    if (layer === 'mouth_open') return overlays.mouth_open;
    return stateLayers[layer];
  };

  const renderLayer = (layer: LayerId) => {
    if (!layerVisible(layer, state, speaking, blinking)) return null;
    const source = sourceFor(layer);
    if (!source) return null;

    let parallax: Animated.Value | undefined;
    let parallaxY: Animated.Value | undefined;
    switch (layer) {
      case 'front_hair':
      case 'ornament':
        parallax = frontX;
        parallaxY = frontY;
        break;
      case 'back_hair':
      case 'body':
      case 'face':
      case 'eyes_open':
      case 'eyes_closed':
      case 'mouth':
        parallax = headX;
        parallaxY = headY;
        break;
      default:
        break;
    }

    const isEye = layer === 'eyes_open' || layer === 'eyes_closed';
    const opacity =
      layer === 'eyes_open' ? (blinking ? 0 : 1) : layer === 'eyes_closed' ? (blinking ? 1 : 0) : 1;

    return (
      <Animated.View
        key={layer}
        style={[
          styles.layer,
          parallax ? { transform: [{ translateX: parallax }, { translateY: parallaxY ?? parallax }] } : null,
        ]}
      >
        <Animated.Image
          source={source}
          style={[
            styles.layerImage,
            isEye ? { transform: [{ translateX: gazeX }, { translateY: gazeY }] } : null,
            { opacity },
          ]}
          resizeMode="contain"
        />
      </Animated.View>
    );
  };

  const height = width * PET_SPRITE_RATIO;
  const swayDeg = useMemo(
    () => sway.interpolate({ inputRange: [-10, 10], outputRange: ['-10deg', '10deg'], extrapolate: 'clamp' }),
    [sway],
  );
  const tiltDeg = useMemo(
    () => tilt.interpolate({ inputRange: [-10, 10], outputRange: ['-10deg', '10deg'], extrapolate: 'clamp' }),
    [tilt],
  );

  return (
    <Animated.View
      style={[
        styles.root,
        { width, height },
        style,
        { transform: [{ scaleX: bounce }, { scaleY: bounce }] },
      ]}
      pointerEvents="none"
    >
      <Animated.View
        style={[
          StyleSheet.absoluteFill,
          { transform: [{ scaleY: breath }, { translateY: breathY }, { translateY: hopY }] },
        ]}
      >
        <Animated.View
          style={[
            styles.head,
            {
              transform: [{ rotate: swayDeg }, { rotate: tiltDeg }],
            },
          ]}
        >
          {LAYER_ORDER.map(renderLayer)}
          {/* 伪光照：AO 软阴影 / 顶部高光 / 发丝流向，低透明度整帧叠加，随头层微视差 */}
          <Animated.View
            pointerEvents="none"
            style={[
              styles.lighting,
              { transform: [{ translateX: headX }, { translateY: headY }] },
            ]}
          >
            <Image source={LIGHTING_SOURCES.ao} style={styles.lightingImage} resizeMode="contain" />
            <Image source={LIGHTING_SOURCES.highlight} style={styles.lightingImage} resizeMode="contain" />
            <Image source={LIGHTING_SOURCES.hairFlow} style={styles.lightingImage} resizeMode="contain" />
          </Animated.View>
        </Animated.View>
      </Animated.View>
    </Animated.View>
  );
}

const styles = StyleSheet.create({
  root: { position: 'relative', overflow: 'visible' },
  head: { ...StyleSheet.absoluteFill },
  layer: { ...StyleSheet.absoluteFill },
  layerImage: { width: '100%', height: '100%' },
  lighting: { ...StyleSheet.absoluteFill, opacity: 0.55 },
  lightingImage: { ...StyleSheet.absoluteFill, width: '100%', height: '100%' },
});

export default LayeredCharacter;
