/**
 * 伪 3D 立绘卡（2D 分层视差）。
 *
 * 分层：背景硫酸纸衬 → 氛围光晕 → 人物立绘 → 地面投影 → 前景顶光 → 标签条。
 * 交互：拖动产生 perspective 倾斜 + 分层视差；轻点回弹 + 触觉反馈；呼吸浮动。
 * 降级：
 *  - 关闭「减少动效」（settings.reduce_motion）或 `static`：静态卡，不挂手势、不跑呼吸循环；
 *  - 无立绘素材：纸感信息卡兜底（角色专属墨色首字），不出现灰块；
 *  - 不引入新图、不引入重原生依赖（仅 RN Animated / PanResponder / expo-linear-gradient）。
 *
 * 性能：动画值全部走 useNativeDriver；视差只改 transform/opacity，不触发 React 重渲染；
 * 图片复用现有 portrait 管线缓存。
 */

import React, { useCallback, useEffect, useRef, useState } from 'react';
import {
  Animated,
  Image,
  LayoutChangeEvent,
  PanResponder,
  Pressable,
  StyleSheet,
  Text,
  View,
  type ImageSourcePropType,
} from 'react-native';
import { LinearGradient } from 'expo-linear-gradient';

import { Avatar } from '../../components/Avatar';
import { useApp } from '../../store/appStore';
import { useTheme } from '../../theme/ThemeProvider';
import { radius, space } from '../../theme/tokens';
import { light as lightHaptic } from '../../lib/haptics';
import { usePortrait, type PortraitSlot } from '../../lib/portrait';
import { resolveCharacterKey } from '../pet/petLogic';
import { LayeredCharacter } from '../pet/LayeredCharacter';

import { normalizeTilt, PSEUDO3D_DEFAULTS } from './pseudo3dLogic';

interface Pseudo3DCharacterCardProps {
  cid: string;
  name?: string;
  /** 取哪条肖像槽位；默认 chat-hero（竖版立绘） */
  slot?: PortraitSlot;
  /** 外部已解析的场景图（life-*）；不传则走 portrait 管线 */
  sceneSource?: ImageSourcePropType | null;
  /** 左下角标签文案（如「名字 · 刚刚」）；不传只出头像 */
  caption?: string;
  aspectRatio?: number;
  /** 轻点回调（如去找她）；不传则卡片不可点 */
  onOpen?: () => void;
  /** 纯展示静态卡：关手势、关呼吸 */
  static?: boolean;
  children?: React.ReactNode;
}

export function Pseudo3DCharacterCard({
  cid,
  name,
  slot = 'chat-hero',
  sceneSource,
  caption,
  aspectRatio = 4 / 3,
  onOpen,
  static: isStatic = false,
  children,
}: Pseudo3DCharacterCardProps) {
  const { theme, type } = useTheme();
  const reduceMotion = useApp((s) => s.settings.reduce_motion);
  const portrait = usePortrait(cid, slot, name ? { name } : {});

  // 生活照（life-*）走原图；其余角色形象走同套分层 LayeredCharacter。
  const photoSource = sceneSource ?? (portrait.uri ? { uri: portrait.uri } : null);
  const charKey = resolveCharacterKey(cid, name);

  const [size, setSize] = useState({ w: 0, h: 0 });
  const responderRef = useRef<ReturnType<typeof PanResponder.create> | null>(null);

  // 动画值：倾斜 / 视差 / 呼吸 / 按压回弹
  const rx = useRef(new Animated.Value(0)).current;
  const ry = useRef(new Animated.Value(0)).current;
  const px = useRef(new Animated.Value(0)).current;
  const py = useRef(new Animated.Value(0)).current;
  const breath = useRef(new Animated.Value(1)).current;
  const press = useRef(new Animated.Value(1)).current;

  const motionDisabled = isStatic || reduceMotion;

  // 呼吸浮动：1 → 1.015 缓入缓出循环；关闭动效时不启动。
  useEffect(() => {
    if (motionDisabled) {
      breath.setValue(1);
      return;
    }
    const loop = Animated.loop(
      Animated.sequence([
        Animated.timing(breath, {
          toValue: 1.015,
          duration: PSEUDO3D_DEFAULTS.breathDuration,
          easing: (t) => 0.5 - Math.cos(Math.PI * t) / 2,
          useNativeDriver: true,
        }),
        Animated.timing(breath, {
          toValue: 1,
          duration: PSEUDO3D_DEFAULTS.breathDuration,
          easing: (t) => 0.5 - Math.cos(Math.PI * t) / 2,
          useNativeDriver: true,
        }),
      ]),
    );
    loop.start();
    return () => loop.stop();
  }, [breath, motionDisabled]);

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
    },
    [size.w, size.h, rx, ry, px, py],
  );

  const releaseTilt = useCallback(() => {
    Animated.spring(rx, { toValue: 0, useNativeDriver: true, stiffness: 180, damping: 18 }).start();
    Animated.spring(ry, { toValue: 0, useNativeDriver: true, stiffness: 180, damping: 18 }).start();
    Animated.spring(px, { toValue: 0, useNativeDriver: true, stiffness: 180, damping: 18 }).start();
    Animated.spring(py, { toValue: 0, useNativeDriver: true, stiffness: 180, damping: 18 }).start();
  }, [rx, ry, px, py]);

  useEffect(() => {
    if (motionDisabled) {
      responderRef.current = null;
      return;
    }
    responderRef.current = PanResponder.create({
      onStartShouldSetPanResponder: () => true,
      onMoveShouldSetPanResponder: (_, g) => Math.abs(g.dx) > 2 || Math.abs(g.dy) > 2,
      onPanResponderGrant: (evt) => {
        applyTilt(evt.nativeEvent.locationX - size.w / 2, evt.nativeEvent.locationY - size.h / 2);
      },
      onPanResponderMove: (evt) => {
        applyTilt(evt.nativeEvent.locationX - size.w / 2, evt.nativeEvent.locationY - size.h / 2);
      },
      onPanResponderRelease: releaseTilt,
      onPanResponderTerminate: releaseTilt,
    });
  }, [motionDisabled, applyTilt, releaseTilt, size.w, size.h]);

  const onPressIn = useCallback(() => {
    if (motionDisabled) return;
    Animated.spring(press, { toValue: 0.97, useNativeDriver: true, stiffness: 260, damping: 20 }).start();
  }, [press, motionDisabled]);

  const onPressOut = useCallback(() => {
    Animated.spring(press, { toValue: 1, useNativeDriver: true, stiffness: 260, damping: 20 }).start();
  }, [press]);

  const handlePress = useCallback(() => {
    if (onOpen) void lightHaptic().then(onOpen);
  }, [onOpen]);

  const label = name?.trim() ? `${name} 的立绘` : '她的立绘';

  // 各层视差系数：背景反向、光晕偏后、人物本位、前景放大。
  const backParallax = {
    transform: [
      { translateX: Animated.multiply(px, -0.3) },
      { translateY: Animated.multiply(py, -0.3) },
    ],
  };
  const haloParallax = {
    transform: [
      { translateX: Animated.multiply(px, 0.6) },
      { translateY: Animated.multiply(py, 0.6) },
    ],
  };
  const characterParallax = { transform: [{ translateX: px }, { translateY: py }] };
  const glowParallax = {
    transform: [
      { translateX: Animated.multiply(px, 1.3) },
      { translateY: Animated.multiply(py, 1.3) },
    ],
  };

  const body = (
    <Animated.View
      style={[
        styles.tiltWrap,
        { aspectRatio },
        { transform: [{ perspective: 900 }, { rotateX: rx }, { rotateY: ry }] },
      ]}
      onLayout={onLayout}
      {...(responderRef.current?.panHandlers ?? {})}
    >
      {/* 背景硫酸纸衬：竖向纸感渐变 + 反向小视差 */}
      <Animated.View style={[styles.backdrop, { backgroundColor: theme.surface2 }, backParallax]}>
        <LinearGradient
          style={StyleSheet.absoluteFill}
          start={{ x: 0.5, y: 0 }}
          end={{ x: 0.5, y: 1 }}
          colors={[theme.surface, theme.surface2]}
        />
      </Animated.View>

      {/* 氛围光晕：人物身后柔光，偏后视差 */}
      <Animated.View pointerEvents="none" style={[styles.halo, haloParallax]}>
        <View style={[styles.haloBlob, { backgroundColor: theme.brandSoft }]} />
      </Animated.View>

      {/* 地面投影：椭圆贴底，把人物从纸面上托起来 */}
      <View pointerEvents="none" style={[styles.groundShadow, { backgroundColor: theme.shadow }]} />

      {/* 人物层：本位视差；生活照走原图，其余走分层立绘 */}
      <Animated.View style={[styles.character, characterParallax]}>
        {photoSource ? (
          <Image source={photoSource} style={styles.characterImage} resizeMode="cover" />
        ) : (
          <LayeredCharacter
            charKey={charKey}
            state="idle"
            reduceMotion={reduceMotion}
            style={styles.characterImage}
          />
        )}
      </Animated.View>

      {/* 前景光晕：放大视差，纸感顶光 */}
      <Animated.View pointerEvents="none" style={[styles.glow, glowParallax]}>
        <LinearGradient
          style={StyleSheet.absoluteFill}
          start={{ x: 0.5, y: 0 }}
          end={{ x: 0.5, y: 1 }}
          colors={[theme.glowA, theme.glowB]}
        />
      </Animated.View>

      {/* 标签条：半透纸带，描边走发丝线 */}
      <View style={[styles.label, { backgroundColor: theme.surfaceGlass, borderColor: theme.line }]}>
        <Avatar id={cid} name={name} size={24} />
        {caption ? (
          <Text style={[type.meta, { color: theme.text2 }]} numberOfLines={1}>
            {caption}
          </Text>
        ) : null}
      </View>
    </Animated.View>
  );

  return (
    <Animated.View style={{ transform: [{ scale: Animated.multiply(press, breath) }] }}>
      {onOpen ? (
        <Pressable
          onPress={handlePress}
          onPressIn={onPressIn}
          onPressOut={onPressOut}
          accessibilityRole="button"
          accessibilityLabel={label}
          accessibilityHint="拖动可转动视角，轻点可互动"
        >
          {body}
        </Pressable>
      ) : (
        body
      )}
      {children}
    </Animated.View>
  );
}

const styles = StyleSheet.create({
  tiltWrap: { width: '100%', overflow: 'hidden', borderRadius: radius.card },
  backdrop: StyleSheet.absoluteFill,
  halo: StyleSheet.absoluteFill,
  haloBlob: {
    position: 'absolute',
    width: '72%',
    height: '58%',
    left: '14%',
    bottom: '10%',
    borderRadius: radius.pill,
  },
  character: { width: '100%', height: '100%' },
  characterImage: { width: '100%', height: '100%' },
  groundShadow: {
    position: 'absolute',
    width: '52%',
    height: '9%',
    left: '24%',
    bottom: '7%',
    borderRadius: radius.pill,
    opacity: 0.55,
  },
  glow: StyleSheet.absoluteFill,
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
