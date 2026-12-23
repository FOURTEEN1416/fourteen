/**
 * App 内桌宠悬浮层（全局可复用）。
 *
 * 视觉：透明底分层立绘（无方形头像 tile / 无边框卡片 / 无图标徽章），
 * 待机呼吸 + 轻微摇摆 + 椭圆落影；头顶气泡短句自动消失。
 *
 * 双实例根治：
 *  - `preview` 分支是面板内「舞台角色」：`relative` 容器内定位，不挂全局拖拽、
 *    不落盘、不遮挡面板控件；
 *  - 全局非 preview 实例在面板打开（panelOpen）期间隐藏，只保留面板内预览；
 *  - 全局实例纵向钳在安全区与 Tab 栏之间，默认停靠左缘中部偏下，不压底栏「我」与正文。
 *
 * 交互（全局实例）：拖动带阻尼 / 限位，松手吸附左右边缘；轻点摸头（happy + 台词 + 轻触觉）；
 * 双击打开聊天；长按呼出小菜单；收起态为小立绘，轻点展开；reduce-motion 关闭呼吸 / 摇摆。
 *
 * 世界联动：优先读真实接口（world now / me status）拿心情、精力、亲密度档位，
 * 映射精灵状态与台词；失败本地降级，不阻塞、不弹错误层。
 */

import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  Animated,
  AppState,
  Easing,
  Modal,
  PanResponder,
  Platform,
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

import { getNow, getStatus } from '../../api/appApi';
import { light as lightHaptic } from '../../lib/haptics';
import { useAppNavigate } from '../../navigation/appNavigate';
import { useApp } from '../../store/appStore';
import { hairline, motion, radius, shadow, space, touch } from '../../theme/tokens';
import { useTheme } from '../../theme/ThemeProvider';

import { usePetStore } from './petStore';
import {
  DOUBLE_TAP_MS,
  LONG_PRESS_MS,
  PET_BUBBLE_MAX_WIDTH,
  PET_OVERLAY_SIZE,
  PET_SIZE,
  PET_SPRITE_RATIO,
  PET_STATE_LABEL,
  PET_STATE_ORDER,
  TAB_BAR_HEIGHT,
  TAP_MOVE_PX,
  affinityTier,
  clampPetPosition,
  defaultOverlayPosition,
  isLegacyPosition,
  isLongPress,
  isTap,
  pickLine,
  resolveCharacterKey,
  resolveSpriteState,
  selectStateFromWorld,
  type PetCharacter,
  type PetPosition,
  type PetState,
} from './petLogic';
import { LayeredCharacter } from './LayeredCharacter';
import {
  addPetOverlayClosedListener,
  consumeOverlayClosedFlag,
  stopSystemOverlay,
  updateSystemOverlay,
} from './petOverlayNative';

interface PetOverlayProps {
  characterId?: string;
  name?: string;
  /** 双击主体时回调（打开聊天）；不传则只做摸头互动 */
  onOpenChat?: () => void;
  /** 预览模式：面板内舞台角色，relative 定位、不挂手势、不写全局偏好 */
  preview?: boolean;
}

const CHARACTERS: Array<{ key: PetCharacter; label: string }> = [
  { key: 'shisi', label: '十四' },
  { key: 'alan', label: '阿岚' },
  { key: 'xiaoman', label: '小满' },
  { key: 'generic', label: '挽夏' },
];

const LINE_VISIBLE_MS = 4500;
const PETTING_MS = 1600;

type Theme = ReturnType<typeof useTheme>['theme'];

interface HeartConfig {
  leftPct: number;
  dx: number;
  size: number;
}

/** 摸头瞬间的小爱心：低饱和暖色图标，轻柔向上飘起后淡出；无圆点颗粒感。 */
function PettingBurst({ theme }: { theme: Theme }) {
  const hearts = useMemo<HeartConfig[]>(
    () => [
      { leftPct: 16, dx: -10, size: 13 },
      { leftPct: 42, dx: 0, size: 16 },
      { leftPct: 68, dx: 10, size: 13 },
    ],
    [],
  );
  return (
    <View style={StyleSheet.absoluteFill} pointerEvents="none">
      {hearts.map((h, i) => (
        <HeartDot key={i} heart={h} theme={theme} />
      ))}
    </View>
  );
}

function HeartDot({ heart, theme }: { heart: HeartConfig; theme: Theme }) {
  const t = useRef(new Animated.Value(0)).current;
  useEffect(() => {
    const anim = Animated.timing(t, {
      toValue: 1,
      duration: 420,
      easing: Easing.out(Easing.quad),
      useNativeDriver: true,
    });
    anim.start();
    return () => anim.stop();
  }, [t]);
  const opacity = t.interpolate({ inputRange: [0, 0.65, 1], outputRange: [0, 0.75, 0] });
  const translateY = t.interpolate({ inputRange: [0, 1], outputRange: [0, -24] });
  const translateX = t.interpolate({ inputRange: [0, 1], outputRange: [0, heart.dx] });
  const scale = t.interpolate({ inputRange: [0, 1], outputRange: [0.6, 1.05] });
  return (
    <Animated.View
      style={{
        position: 'absolute',
        left: `${heart.leftPct}%`,
        bottom: '55%',
        opacity,
        transform: [{ translateY }, { translateX }, { scale }],
      }}
    >
      <Ionicons name="heart" size={heart.size} color={theme.her} />
    </Animated.View>
  );
}

export function PetOverlay({ characterId, name, onOpenChat, preview = false }: PetOverlayProps) {
  const { theme, type } = useTheme();
  const reduceMotion = useApp((s) => s.settings.reduce_motion);
  const boot = useApp((s) => s.boot);
  const go = useAppNavigate();

  const prefs = usePetStore((s) => s.prefs);
  const hydrate = usePetStore((s) => s.hydrate);
  const setMinimized = usePetStore((s) => s.setMinimized);
  const setPosition = usePetStore((s) => s.setPosition);
  const setState = usePetStore((s) => s.setState);
  const say = usePetStore((s) => s.say);
  const dismiss = usePetStore((s) => s.dismiss);
  const setSystemOverlay = usePetStore((s) => s.setSystemOverlay);
  const panelOpen = usePetStore((s) => s.panelOpen);

  const { width, height } = useWindowDimensions();
  const insets = useSafeAreaInsets();
  const minTop = insets.top + 52;

  const fallbackId = characterId ?? boot?.active_character_id ?? boot?.characters?.[0]?.id ?? null;
  const fallbackName = name ?? boot?.characters.find((c) => c.id === fallbackId)?.name ?? null;
  const currentId = fallbackId ?? '';
  const resolvedChar = resolveCharacterKey(fallbackId, fallbackName);
  const [charOverride, setCharOverride] = useState<PetCharacter | null>(null);
  const charKey = charOverride ?? resolvedChar;

  // 预览舞台用大尺寸 PET_SIZE；全局悬浮实例收窄到 PET_OVERLAY_SIZE（72–86dp 区间）。
  const spriteW = preview ? PET_SIZE : PET_OVERLAY_SIZE;
  const spriteHeight = spriteW * PET_SPRITE_RATIO;

  const [position, setLocalPosition] = useState<PetPosition>(() =>
    defaultOverlayPosition(width, height, spriteW, spriteHeight, insets.top, insets.bottom, TAB_BAR_HEIGHT),
  );
  const [lineVisible, setLineVisible] = useState(false);
  const [menuOpen, setMenuOpen] = useState(false);
  const [petting, setPetting] = useState(false);
  /** 最近触摸点归一化坐标 [-1,1]，驱动视线/头部朝向；松手回中。 */
  const [look, setLook] = useState({ x: 0, y: 0 });

  const dragRef = useRef({
    dragging: false,
    moved: false,
    baseX: 0,
    baseY: 0,
    curX: 0,
    curY: 0,
    grantTs: 0,
    longFired: false,
    lastTapTs: 0,
  });
  const lineTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const petTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const longTimer = useRef<ReturnType<typeof setTimeout> | null>(null);

  // 入场 / 按压 / 气泡动画值（reduce-motion 下回落静态）。
  const appear = useRef(new Animated.Value(0)).current;
  const press = useRef(new Animated.Value(1)).current;
  const bubbleAnim = useRef(new Animated.Value(0)).current;

  // 首次挂载拉取持久化偏好；之后由 store 动作同步。
  useEffect(() => {
    void hydrate();
  }, [hydrate]);

  // 入场：淡入 + 轻微抬升 + 回弹缩放；减少动效时直接落到常态。
  useEffect(() => {
    if (reduceMotion) {
      appear.setValue(1);
      return;
    }
    appear.setValue(0);
    const anim = Animated.timing(appear, {
      toValue: 1,
      duration: motion.slow,
      easing: Easing.out(Easing.quad),
      useNativeDriver: true,
    });
    anim.start();
    return () => anim.stop();
  }, [appear, reduceMotion]);

  // 尺寸变化 / 偏好位置越界时回收到可视区内；旧坐标若落在底栏区域自动迁移回安全区并持久化。
  // 预览态只读，绝不回写全局偏好。
  useEffect(() => {
    if (preview || !prefs.enabled || width <= 0 || height <= 0) return;
    const legacy = isLegacyPosition(prefs.position, minTop);
    const raw = legacy
      ? defaultOverlayPosition(width, height, spriteW, spriteHeight, insets.top, insets.bottom, TAB_BAR_HEIGHT)
      : prefs.position;
    const clamped = clampPetPosition({
      x: raw.x,
      y: raw.y,
      width,
      height,
      petW: spriteW,
      petH: spriteHeight,
      insetsTop: insets.top,
      insetsBottom: insets.bottom,
      bottomBar: TAB_BAR_HEIGHT,
    });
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
    insets.top,
    insets.bottom,
    prefs.position,
    setPosition,
    spriteW,
    spriteHeight,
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

  // 气泡入场：淡入 + 微微上浮；减少动效时直接显现。
  useEffect(() => {
    if (lineVisible && Boolean(prefs.line)) {
      if (reduceMotion) {
        bubbleAnim.setValue(1);
      } else {
        Animated.timing(bubbleAnim, {
          toValue: 1,
          duration: motion.fast,
          easing: Easing.out(Easing.quad),
          useNativeDriver: true,
        }).start();
      }
    } else {
      bubbleAnim.setValue(0);
    }
  }, [lineVisible, prefs.line, bubbleAnim, reduceMotion]);

  // 系统悬浮窗被 × 关闭：原生事件回写 prefs.systemOverlay=false 并停止同步；
  // 进程死亡 / 事件丢失时，App 回到前台消费关闭标志位兜底。
  useEffect(() => {
    const unsubscribe = addPetOverlayClosedListener(() => {
      setSystemOverlay(false);
    });
    const onActive = () => {
      void consumeOverlayClosedFlag().then((closed) => {
        if (closed) setSystemOverlay(false);
      });
    };
    const sub = AppState.addEventListener('change', (state) => {
      if (state === 'active') onActive();
    });
    return () => {
      unsubscribe();
      sub.remove();
    };
  }, [setSystemOverlay]);

  // 世界状态 / 亲密度联动：读真实接口，失败本地降级（保留当前状态与台词）。
  const refreshWorld = useCallback(async () => {
    if (preview || !currentId) return;
    try {
      const [now, status] = await Promise.all([getNow(currentId), getStatus(currentId)]);
      const hint = {
        mood: now?.mood?.value ?? null,
        energy: now?.energy ?? null,
        action: now?.action?.text ?? null,
        place: now?.place?.name ?? null,
      };
      const state = selectStateFromWorld(hint);
      const tier = affinityTier(status?.intimacy?.stage, status?.intimacy?.days_together);
      setState(state);
      say(pickLine(state, Date.now(), tier));
    } catch {
      /* 接口不可用：本地兜底，不弹错误层 */
    }
  }, [preview, currentId, setState, say]);

  useEffect(() => {
    void refreshWorld();
  }, [refreshWorld]);

  useEffect(() => {
    const sub = AppState.addEventListener('change', (state) => {
      if (state === 'active') void refreshWorld();
    });
    return () => sub.remove();
  }, [refreshWorld]);

  // 卸载清理定时器。
  useEffect(
    () => () => {
      if (lineTimer.current) clearTimeout(lineTimer.current);
      if (petTimer.current) clearTimeout(petTimer.current);
      if (longTimer.current) clearTimeout(longTimer.current);
    },
    [],
  );

  const shownState: PetState = petting ? 'happy' : resolveSpriteState(charKey, prefs.state);
  const speaking = lineVisible && Boolean(prefs.line);

  // 系统桌面悬浮窗同步：仅开启且桌宠在运行时更新；关闭时停止。
  useEffect(() => {
    if (Platform.OS !== 'android') return;
    if (!prefs.systemOverlay) {
      void stopSystemOverlay();
      return;
    }
    if (!prefs.enabled) return;
    void updateSystemOverlay({ character: charKey, state: shownState, text: prefs.line });
  }, [prefs.systemOverlay, prefs.enabled, charKey, shownState, prefs.line]);

  const onGrant = useCallback(
    (_: GestureResponderEvent, g: PanResponderGestureState) => {
      const d = dragRef.current;
      d.dragging = true;
      d.moved = false;
      d.longFired = false;
      d.baseX = position.x;
      d.baseY = position.y;
      d.curX = position.x;
      d.curY = position.y;
      d.grantTs = Date.now();
      const half = spriteW / 2;
      setLook({
        x: Math.max(-1, Math.min(1, g.dx / half)),
        y: Math.max(-1, Math.min(1, g.dy / half)),
      });
      if (!reduceMotion) {
        Animated.timing(press, {
          toValue: 0.94,
          duration: motion.fast,
          useNativeDriver: true,
        }).start();
      }
      if (longTimer.current) clearTimeout(longTimer.current);
      longTimer.current = setTimeout(() => {
        if (!d.moved) {
          d.longFired = true;
          setMenuOpen(true);
        }
      }, LONG_PRESS_MS);
      void g;
    },
    [position.x, position.y, press, reduceMotion, spriteW],
  );

  const onMove = useCallback(
    (_: GestureResponderEvent, g: PanResponderGestureState) => {
      const d = dragRef.current;
      if (!d.dragging) return;
      if (Math.abs(g.dx) > TAP_MOVE_PX || Math.abs(g.dy) > TAP_MOVE_PX) {
        d.moved = true;
        if (longTimer.current) clearTimeout(longTimer.current);
      }
      if (!d.moved) return;
      const bounded = clampPetPosition({
        x: d.baseX + g.dx,
        y: d.baseY + g.dy,
        width,
        height,
        petW: spriteW,
        petH: spriteHeight,
        insetsTop: insets.top,
        insetsBottom: insets.bottom,
        bottomBar: TAB_BAR_HEIGHT,
      });
      d.curX = bounded.x;
      d.curY = bounded.y;
      const half = spriteW / 2;
      setLook({
        x: Math.max(-1, Math.min(1, g.dx / half)),
        y: Math.max(-1, Math.min(1, g.dy / half)),
      });
      setLocalPosition(bounded);
    },
    [width, height, insets.top, insets.bottom, spriteW, spriteHeight],
  );

  const onRelease = useCallback(
    (_: GestureResponderEvent, g: PanResponderGestureState) => {
      const d = dragRef.current;
      d.dragging = false;
      setLook({ x: 0, y: 0 });
      Animated.spring(press, {
        toValue: 1,
        stiffness: 260,
        damping: 18,
        useNativeDriver: true,
      }).start();
      if (longTimer.current) clearTimeout(longTimer.current);

      if (d.moved) {
        // 松手吸附最近左右边缘；y 保持在安全区内（用拖动中的实时坐标，不用旧 state）。
        const curX = d.curX || position.x;
        const curY = d.curY || position.y;
        const targetX = curX < width / 2 ? 8 : Math.max(8, width - spriteW - 8);
        const snapped = clampPetPosition({
          x: targetX,
          y: curY,
          width,
          height,
          petW: spriteW,
          petH: spriteHeight,
          insetsTop: insets.top,
          insetsBottom: insets.bottom,
          bottomBar: TAB_BAR_HEIGHT,
        });
        setLocalPosition(snapped);
        if (!preview) setPosition(snapped);
        return;
      }
      if (d.longFired) return;

      const now = Date.now();
      if (isLongPress(now - d.grantTs)) {
        setMenuOpen(true);
        return;
      }
      if (!isTap(g.dx, g.dy)) return;

      // 双击：打开聊天；取消摸头回落。
      if (now - d.lastTapTs < DOUBLE_TAP_MS) {
        d.lastTapTs = 0;
        if (petTimer.current) clearTimeout(petTimer.current);
        setPetting(false);
        if (onOpenChat) {
          onOpenChat();
        } else if (currentId) {
          go(`/chat/${currentId}`, () => undefined);
        }
        return;
      }
      d.lastTapTs = now;

      // 单击摸头：happy 精灵 + 随机台词 + 轻触觉，短时回落待机。
      void lightHaptic();
      setPetting(true);
      say(pickLine('happy', now, 1));
      if (petTimer.current) clearTimeout(petTimer.current);
      petTimer.current = setTimeout(() => setPetting(false), PETTING_MS);
    },
    [position.x, position.y, width, height, insets.top, insets.bottom, spriteW, spriteHeight, preview, setPosition, onOpenChat, currentId, go, say, press],
  );

  const responder = PanResponder.create({
    onStartShouldSetPanResponder: () => true,
    onMoveShouldSetPanResponder: (_, g) => Math.abs(g.dx) > 2 || Math.abs(g.dy) > 2,
    onPanResponderGrant: onGrant,
    onPanResponderMove: onMove,
    onPanResponderRelease: onRelease,
    onPanResponderTerminate: onRelease,
  });

  if (!prefs.enabled) return null;
  // 面板打开期间全局实例避让，只保留面板内预览，避免同屏双实例。
  if (!preview && panelOpen) return null;

  // 收起态：小立绘，轻点展开（无方形 tile）。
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
        >
          <View>
            <View style={[styles.miniShadow, { backgroundColor: theme.shadow }]} />
            <LayeredCharacter
              charKey={charKey}
              state="idle"
              reduceMotion={reduceMotion}
              preview={preview}
              width={46}
            />
          </View>
        </Pressable>
      </View>
    );
  }

  const appearY = appear.interpolate({ inputRange: [0, 1], outputRange: [motion.enterOffsetY, 0] });
  const bubbleY = bubbleAnim.interpolate({ inputRange: [0, 1], outputRange: [6, 0] });
  // 气泡偏向屏幕中心一侧，避免贴边被裁切。
  const bubbleAlignRight = position.x > width / 2;

  return (
    <View style={[styles.overlay, preview && styles.previewOverlay]} pointerEvents="box-none">
      <Animated.View
        style={[
          styles.petBox,
          preview ? styles.previewPetBox : { left: position.x, top: position.y },
          { width: spriteW, height: spriteHeight, opacity: appear, transform: [{ scale: press }, { translateY: appearY }] },
        ]}
        {...(preview ? {} : responder.panHandlers)}
        accessibilityRole="button"
        accessibilityLabel={`桌宠${name ? `（${name}）` : ''}，当前${PET_STATE_LABEL[shownState]}，轻点摸头，双击聊天，长按菜单`}
      >
        {lineVisible && prefs.line ? (
          <Animated.View
            style={[
              styles.speechWrap,
              { bottom: spriteHeight - 28 },
              preview
                ? {
                    width: PET_BUBBLE_MAX_WIDTH,
                    left: -(PET_BUBBLE_MAX_WIDTH - spriteW) / 2,
                    alignItems: 'center',
                  }
                : bubbleAlignRight
                  ? { right: 0, alignItems: 'flex-end' }
                  : { left: 0, alignItems: 'flex-start' },
              { opacity: bubbleAnim, transform: [{ translateY: bubbleY }] },
            ]}
          >
            <View style={[styles.speech, { backgroundColor: theme.surface, borderColor: theme.line }, shadow('list')]}>
              <Text style={[type.meta, { color: theme.text }]} numberOfLines={3}>
                {prefs.line}
              </Text>
            </View>
            <View
              style={[
                styles.speechTail,
                preview
                  ? { marginLeft: 0, marginRight: 0 }
                  : bubbleAlignRight
                    ? { marginRight: space.lg }
                    : { marginLeft: space.lg },
                { backgroundColor: theme.surface },
              ]}
            />
          </Animated.View>
        ) : null}

        {/* 纸感光晕衬底 + 柔和椭圆落影（无环境圆点粒子） */}
        <View style={[styles.halo, { backgroundColor: theme.surface2 }]} />
        <View style={[styles.shadow, { backgroundColor: theme.shadow }]} />

        {petting ? <PettingBurst theme={theme} /> : null}

        <LayeredCharacter
          charKey={charKey}
          state={shownState}
          speaking={speaking}
          petting={petting}
          lookX={look.x}
          lookY={look.y}
          reduceMotion={reduceMotion}
          preview={preview}
          width={spriteW}
        />
      </Animated.View>

      {!preview ? (
        <Modal visible={menuOpen} animationType="fade" transparent onRequestClose={() => setMenuOpen(false)}>
          <View style={[styles.menuBackdrop, { backgroundColor: theme.overlay }]}>
            <View style={[styles.menuCard, { backgroundColor: theme.surface, borderColor: theme.line }]}>
              <Text style={[type.body, { color: theme.text, fontWeight: '600' }]}>桌宠</Text>

              <Text style={[type.meta, styles.menuSection, { color: theme.text3 }]}>状态</Text>
              <View style={styles.menuRow}>
                {PET_STATE_ORDER.map((st) => {
                  const active = shownState === st;
                  return (
                    <Pressable
                      key={st}
                      onPress={() => {
                        setState(st);
                        setMenuOpen(false);
                      }}
                      accessibilityRole="button"
                      accessibilityState={{ selected: active }}
                      style={[
                        styles.menuChip,
                        { borderColor: theme.line },
                        active && { borderColor: theme.accent, backgroundColor: theme.accentSoft },
                      ]}
                    >
                      <Text style={[type.meta, { color: active ? theme.accent : theme.text2 }]}>
                        {PET_STATE_LABEL[st]}
                      </Text>
                    </Pressable>
                  );
                })}
              </View>

              <Text style={[type.meta, styles.menuSection, { color: theme.text3 }]}>外观</Text>
              <View style={styles.menuRow}>
                {CHARACTERS.map((c) => {
                  const active = charKey === c.key;
                  return (
                    <Pressable
                      key={c.key}
                      onPress={() => setCharOverride(c.key)}
                      accessibilityRole="button"
                      accessibilityState={{ selected: active }}
                      style={[
                        styles.menuChip,
                        { borderColor: theme.line },
                        active && { borderColor: theme.accent, backgroundColor: theme.accentSoft },
                      ]}
                    >
                      <Text style={[type.meta, { color: active ? theme.accent : theme.text2 }]}>
                        {c.label}
                      </Text>
                    </Pressable>
                  );
                })}
              </View>

              <View style={styles.menuActions}>
                <Pressable
                  onPress={() => go('/settings', () => undefined)}
                  accessibilityRole="button"
                  style={styles.menuAction}
                >
                  <Text style={[type.meta, { color: theme.text2 }]}>设置</Text>
                </Pressable>
                <Pressable
                  onPress={() => {
                    setMenuOpen(false);
                    dismiss();
                  }}
                  accessibilityRole="button"
                  style={styles.menuAction}
                >
                  <Text style={[type.meta, { color: theme.danger }]}>隐藏桌宠</Text>
                </Pressable>
              </View>
            </View>
          </View>
        </Modal>
      ) : null}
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
    paddingTop: 40,
  },
  petBox: { position: 'absolute', alignItems: 'flex-end' },
  previewPetBox: { position: 'relative' },
  halo: {
    position: 'absolute',
    bottom: 2,
    alignSelf: 'center',
    width: '92%',
    height: '22%',
    borderRadius: radius.pill,
    opacity: 0.8,
  },
  shadow: { position: 'absolute', bottom: 5, left: '26%', width: '48%', height: 10, borderRadius: radius.pill, opacity: 0.7 },
  speechWrap: { position: 'absolute' },
  speech: {
    maxWidth: PET_BUBBLE_MAX_WIDTH,
    borderRadius: radius.bubble,
    borderWidth: hairline.width,
    paddingHorizontal: space.sm,
    paddingVertical: space.xs,
  },
  speechTail: {
    width: 10,
    height: 10,
    marginTop: -5,
    borderRadius: 2,
    transform: [{ rotate: '45deg' }],
    overflow: 'hidden',
  },
  miniWrap: { position: 'absolute' },
  previewMini: { position: 'relative' },
  miniShadow: {
    position: 'absolute',
    bottom: 2,
    alignSelf: 'center',
    width: 34,
    height: 8,
    borderRadius: radius.pill,
  },
  menuBackdrop: { flex: 1, alignItems: 'center', justifyContent: 'center', padding: space.xl },
  menuCard: {
    width: '100%',
    maxWidth: 320,
    borderRadius: radius.card,
    borderWidth: hairline.width,
    padding: space.lg,
    gap: space.md,
  },
  menuSection: { marginTop: space.xs },
  menuRow: { flexDirection: 'row', flexWrap: 'wrap', gap: space.sm },
  menuChip: {
    minHeight: touch.min,
    paddingHorizontal: space.md,
    borderRadius: radius.button,
    borderWidth: hairline.width,
    alignItems: 'center',
    justifyContent: 'center',
  },
  menuActions: { flexDirection: 'row', justifyContent: 'flex-end', gap: space.md, marginTop: space.xs },
  menuAction: { minHeight: touch.min, paddingHorizontal: space.md, alignItems: 'center', justifyContent: 'center' },
});

export default PetOverlay;
