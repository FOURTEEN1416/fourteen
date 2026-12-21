/**
 * App 内桌宠悬浮层（全局可复用）。
 *
 * 能力：
 *  - 拖动换位（边界钳制，位置持久化）；
 *  - 轻点互动：状态循环（发呆 / 看书 / 听歌 / 睡觉 / 聊天）+ 气泡短句；
 *  - 收起为小图标、关闭总开关；
 *  - 素材复用现有头像 / 立绘管线，不生成新图；
 *  - 减少动效开启时不跑回弹动画；手势与动画全部走 RN 原生能力，不引重依赖。
 *
 * 注意：本组件只在 App 内悬浮（z-index 叠在当前屏之上）。
 * 系统级桌面悬浮窗（跨应用 OVERLAY）的可行性评估见交付报告 D。
 */

import React, { useCallback, useEffect, useRef, useState } from 'react';
import {
  Animated,
  PanResponder,
  Pressable,
  StyleSheet,
  Text,
  View,
  useWindowDimensions,
  type GestureResponderEvent,
  type PanResponderGestureState,
} from 'react-native';
import { Ionicons } from '@expo/vector-icons';
import { useSafeAreaInsets } from 'react-native-safe-area-context';

import { Avatar } from '../../components/Avatar';
import { useApp } from '../../store/appStore';
import { useTheme } from '../../theme/ThemeProvider';
import { radius, space } from '../../theme/tokens';
import { light as lightHaptic } from '../../lib/haptics';

import { usePetStore } from './petStore';
import { PET_MOOD_LABEL, PET_SIZE, clampPosition, type PetMood, type PetPosition } from './petLogic';

interface PetOverlayProps {
  characterId?: string;
  name?: string;
  /** 轻点主体时回调（如打开聊天）；不传则只做状态循环 */
  onOpenChat?: () => void;
  /** 预览模式：不显示关闭按钮（世界页面板内自用） */
  preview?: boolean;
}

const MOOD_ICON: Record<PetMood, keyof typeof Ionicons.glyphMap> = {
  idle: 'happy-outline',
  reading: 'book-outline',
  music: 'musical-notes-outline',
  sleeping: 'moon-outline',
  chatting: 'chatbubble-ellipses-outline',
};

const LINE_VISIBLE_MS = 4500;

export function PetOverlay({ characterId, name, onOpenChat, preview = false }: PetOverlayProps) {
  const { theme, type } = useTheme();
  const reduceMotion = useApp((s) => s.settings.reduce_motion);
  const prefs = usePetStore((s) => s.prefs);
  const hydrate = usePetStore((s) => s.hydrate);
  const setMinimized = usePetStore((s) => s.setMinimized);
  const setPosition = usePetStore((s) => s.setPosition);
  const cycleMood = usePetStore((s) => s.cycleMood);
  const dismiss = usePetStore((s) => s.dismiss);

  const { width, height } = useWindowDimensions();
  const insets = useSafeAreaInsets();
  /** 允许落区顶部：避开状态栏 + 二级页标题栏/返回键，避免桌宠盖住标题。 */
  const minTop = insets.top + 52;
  /** 默认落在右下角安全区（避开状态栏 / 顶部操作栏 / 底部手势条）。 */
  const defaultPosition = useCallback<() => PetPosition>(() => ({
    x: Math.max(8, width - PET_SIZE - 12),
    y: Math.max(minTop, height - insets.bottom - PET_SIZE - 88),
  }), [width, height, insets.bottom, minTop]);
  const [position, setLocalPosition] = useState<PetPosition>(() => defaultPosition());
  const [lineVisible, setLineVisible] = useState(false);
  const bounce = useRef(new Animated.Value(1)).current;
  const lineTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const dragRef = useRef({ dragging: false, moved: false, startX: 0, startY: 0, baseX: 0, baseY: 0 });

  // 首次挂载拉取持久化偏好；之后由 store 动作同步。
  useEffect(() => {
    void hydrate();
  }, [hydrate]);

  // 尺寸变化 / 偏好位置越界时回收到可视区内；未自定义过位置(0,0)或被旧版
  // 落在标题栏高度的位置，给右下角默认落点。预览态只读，绝不回写全局偏好。
  useEffect(() => {
    if (preview || !prefs.enabled || width <= 0 || height <= 0) return;
    const legacyPosition = (prefs.position.x === 0 && prefs.position.y === 0)
      || prefs.position.y < minTop;
    const raw = legacyPosition ? defaultPosition() : prefs.position;
    const clampedRaw = clampPosition(raw.x, raw.y, PET_SIZE, width, height - insets.bottom);
    const clamped = {
      x: clampedRaw.x,
      y: Math.max(minTop, clampedRaw.y),
    };
    setLocalPosition(clamped);
    if (clamped.x !== prefs.position.x || clamped.y !== prefs.position.y) {
      setPosition(clamped);
    }
  }, [
    preview,
    prefs.enabled,
    width,
    height,
    minTop,
    insets.bottom,
    prefs.position,
    setPosition,
    defaultPosition,
  ]);

  // 气泡短句自动隐藏。
  useEffect(() => {
    if (!prefs.line) {
      setLineVisible(false);
      return;
    }
    setLineVisible(true);
    if (lineTimer.current) clearTimeout(lineTimer.current);
    lineTimer.current = setTimeout(() => setLineVisible(false), LINE_VISIBLE_MS);
    return () => {
      if (lineTimer.current) clearTimeout(lineTimer.current);
    };
  }, [prefs.line]);

  useEffect(() => () => {
    if (lineTimer.current) clearTimeout(lineTimer.current);
  }, []);

  const bounceIn = useCallback(() => {
    if (reduceMotion) return;
    bounce.setValue(0.92);
    Animated.spring(bounce, { toValue: 1, useNativeDriver: true, stiffness: 280, damping: 18 }).start();
  }, [bounce, reduceMotion]);

  const onGrant = useCallback(
    (_: GestureResponderEvent, g: PanResponderGestureState) => {
      dragRef.current = {
        dragging: true,
        moved: false,
        startX: g.dx,
        startY: g.dy,
        baseX: position.x,
        baseY: position.y,
      };
    },
    [position.x, position.y],
  );

  const onMove = useCallback(
    (_: GestureResponderEvent, g: PanResponderGestureState) => {
      const drag = dragRef.current;
      if (!drag.dragging) return;
      if (Math.abs(g.dx) > 6 || Math.abs(g.dy) > 6) drag.moved = true;
      const bounded = clampPosition(drag.baseX + g.dx, drag.baseY + g.dy, PET_SIZE, width, height - insets.bottom);
      setLocalPosition({ x: bounded.x, y: Math.max(minTop, bounded.y) });
    },
    [width, height, minTop, insets.bottom],
  );

  const onRelease = useCallback(() => {
    const drag = dragRef.current;
    drag.dragging = false;
    if (drag.moved) {
      setPosition(position);
    } else {
      // 轻点：状态循环 + 短句 + 触觉反馈；有 onOpenChat 时先触发打开回调。
      void lightHaptic();
      bounceIn();
      cycleMood();
      if (onOpenChat) onOpenChat();
    }
  }, [position, setPosition, cycleMood, bounceIn, onOpenChat]);

  const responder = PanResponder.create({
    onStartShouldSetPanResponder: () => true,
    onMoveShouldSetPanResponder: (_, g) => Math.abs(g.dx) > 2 || Math.abs(g.dy) > 2,
    onPanResponderGrant: onGrant,
    onPanResponderMove: onMove,
    onPanResponderRelease: onRelease,
    onPanResponderTerminate: onRelease,
  });

  if (!prefs.enabled) return null;

  // 收起态：小图标，轻点展开。
  if (prefs.minimized) {
    return (
      <View
        style={[styles.miniWrap, preview ? styles.previewMini : { left: position.x, top: position.y }]}
        pointerEvents="box-none"
      >
        <Pressable
          onPress={() => {
            void lightHaptic();
            setMinimized(false);
          }}
          accessibilityRole="button"
          accessibilityLabel={`展开桌宠${name ? `（${name}）` : ''}`}
          hitSlop={8}
          style={[styles.miniChip, { backgroundColor: theme.surface, borderColor: theme.line }]}
        >
          <Ionicons name="happy-outline" size={22} color={theme.her} />
        </Pressable>
      </View>
    );
  }

  const moodIcon = MOOD_ICON[prefs.mood] ?? MOOD_ICON.idle;

  return (
    <View style={[styles.overlay, preview && styles.previewOverlay]} pointerEvents="box-none">
      <Animated.View
        style={[
          styles.bubble,
          preview ? styles.previewBubble : { left: position.x, top: position.y },
          { transform: [{ scale: bounce }] },
        ]}
      >
        {/* 气泡短句 */}
        {lineVisible && prefs.line ? (
          <View style={[styles.speech, { backgroundColor: theme.surface, borderColor: theme.line }]}>
            <Text style={[type.meta, { color: theme.text }]} numberOfLines={3}>
              {prefs.line}
            </Text>
          </View>
        ) : null}

        {/* 头像体：拖动 / 轻点手势挂在这里，避免劫持旁边的收起 / 关闭按钮 */}
        <View
          style={[styles.avatarTile, { backgroundColor: theme.surface2, borderColor: theme.line }]}
          {...(preview ? {} : responder.panHandlers)}
          onTouchEnd={preview ? () => { void lightHaptic(); bounceIn(); cycleMood(); } : undefined}
          accessibilityRole="button"
          accessibilityLabel={`桌宠${name ? `（${name}）` : ''}，当前${PET_MOOD_LABEL[prefs.mood]}，轻点互动`}
        >
          <Avatar id={characterId ?? ''} name={name} size={PET_SIZE - 16} radius={(PET_SIZE - 16) / 2} />
        </View>

        {/* 状态徽章 */}
        <View style={[styles.moodBadge, { backgroundColor: theme.her, borderColor: theme.bg }]}>
          <Ionicons name={moodIcon} size={12} color={theme.surface} />
        </View>

        {/* 收起 / 关闭：预览态不挂操作，避免面板内误改全局偏好 */}
        {!preview ? (
          <View style={styles.actions}>
            <Pressable
              onPress={() => {
                void lightHaptic();
                setMinimized(true);
              }}
              accessibilityRole="button"
              accessibilityLabel="收起桌宠"
              hitSlop={9}
              style={[styles.actionBtn, { backgroundColor: theme.surface, borderColor: theme.line }]}
            >
              <Ionicons name="chevron-down" size={14} color={theme.text2} />
            </Pressable>
            <Pressable
              onPress={() => {
                void lightHaptic();
                dismiss();
              }}
              accessibilityRole="button"
              accessibilityLabel="关闭桌宠"
              hitSlop={9}
              style={[styles.actionBtn, { backgroundColor: theme.surface, borderColor: theme.line }]}
            >
              <Ionicons name="close" size={14} color={theme.danger} />
            </Pressable>
          </View>
        ) : null}

        {/* 状态名（读屏 / 可辨） */}
        <Text style={[styles.moodLabel, type.meta, { color: theme.text3 }]} numberOfLines={1}>
          {PET_MOOD_LABEL[prefs.mood]}
        </Text>
      </Animated.View>
    </View>
  );
}

const styles = StyleSheet.create({
  overlay: { ...StyleSheet.absoluteFill, position: 'absolute' },
  previewOverlay: {
    position: 'relative',
    flex: 1,
    alignSelf: 'stretch',
    alignItems: 'center',
    justifyContent: 'center',
  },
  miniWrap: { position: 'absolute' },
  previewMini: { position: 'relative' },
  previewBubble: { position: 'relative', left: 0, top: 0 },
  miniChip: {
    width: 44,
    height: 44,
    borderRadius: radius.pill,
    borderWidth: StyleSheet.hairlineWidth,
    alignItems: 'center',
    justifyContent: 'center',
  },
  bubble: {
    position: 'absolute',
    width: PET_SIZE,
    alignItems: 'center',
  },
  avatarTile: {
    width: PET_SIZE - 8,
    height: PET_SIZE - 8,
    borderRadius: radius.pill,
    borderWidth: StyleSheet.hairlineWidth,
    alignItems: 'center',
    justifyContent: 'center',
  },
  speech: {
    position: 'absolute',
    bottom: PET_SIZE - 4,
    left: 0,
    maxWidth: 180,
    borderRadius: radius.bubble,
    borderWidth: StyleSheet.hairlineWidth,
    paddingHorizontal: space.sm,
    paddingVertical: space.xs,
    marginBottom: 6,
  },
  moodBadge: {
    position: 'absolute',
    top: -2,
    right: 2,
    width: 18,
    height: 18,
    borderRadius: radius.pill,
    borderWidth: 1.5,
    alignItems: 'center',
    justifyContent: 'center',
  },
  actions: {
    position: 'absolute',
    top: 2,
    left: 0,
    flexDirection: 'row',
    gap: space.xxs,
  },
  actionBtn: {
    width: 26,
    height: 26,
    borderRadius: radius.pill,
    borderWidth: StyleSheet.hairlineWidth,
    alignItems: 'center',
    justifyContent: 'center',
  },
  moodLabel: { marginTop: space.xxs, fontSize: 10 },
});

export default PetOverlay;
