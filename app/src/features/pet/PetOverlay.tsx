/**
 * App 内桌宠悬浮层（全局可复用）。
 *
 * 视觉：透明底 Q 版全身立绘精灵（无方形头像 tile / 无边框卡片 / 无图标徽章），
 * 站立待机呼吸 + 轻微摇摆 + 椭圆落影；头顶气泡短句自动消失。
 *
 * 交互：
 *  - 拖动带阻尼 / 限位，松手吸附左右边缘；保留安全区（minTop=insets.top+52）、
 *    首帧 0 尺寸不落盘、旧位置迁移、预览态不写全局；
 *  - 轻点摸头：happy 精灵 + 随机台词 + 轻触觉，短时回落；
 *  - 双击打开聊天；长按呼出小菜单（状态 / 外观 / 设置 / 隐藏）；
 *  - 收起态为小立绘（44dp），轻点展开；reduce-motion 关闭呼吸 / 摇摆。
 *
 * 世界联动：优先读真实接口（world now / me status）拿心情、精力、亲密度档位，
 * 映射精灵状态与台词；失败本地降级，不阻塞、不弹错误层。
 */

import React, { useCallback, useEffect, useRef, useState } from 'react';
import {
  Animated,
  AppState,
  Easing,
  Image,
  Modal,
  PanResponder,
  Platform,
  Pressable,
  StyleSheet,
  Text,
  View,
  useWindowDimensions,
  type GestureResponderEvent,
  type ImageSourcePropType,
  type PanResponderGestureState,
} from 'react-native';
import { useSafeAreaInsets } from 'react-native-safe-area-context';

import { getNow, getStatus } from '../../api/appApi';
import { light as lightHaptic } from '../../lib/haptics';
import { useAppNavigate } from '../../navigation/appNavigate';
import { useApp } from '../../store/appStore';
import { hairline, radius, space, touch } from '../../theme/tokens';
import { useTheme } from '../../theme/ThemeProvider';

import { usePetStore } from './petStore';
import {
  DOUBLE_TAP_MS,
  LONG_PRESS_MS,
  PET_SIZE,
  PET_SPRITE_RATIO,
  PET_STATE_LABEL,
  PET_STATE_ORDER,
  TAP_MOVE_PX,
  affinityTier,
  clampPosition,
  defaultPosition,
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
import {
  stopSystemOverlay,
  updateSystemOverlay,
} from './petOverlayNative';

interface PetOverlayProps {
  characterId?: string;
  name?: string;
  /** 双击主体时回调（打开聊天）；不传则只做摸头互动 */
  onOpenChat?: () => void;
  /** 预览模式：不挂手势、不写全局偏好（世界页面板内自用） */
  preview?: boolean;
}

const SPRITES: Record<PetCharacter, Record<PetState, ImageSourcePropType>> = {
  shisi: {
    idle: require('../../../assets/pets/shisi/idle.png'),
    happy: require('../../../assets/pets/shisi/happy.png'),
    sleep: require('../../../assets/pets/shisi/sleep.png'),
    read: require('../../../assets/pets/shisi/read.png'),
    listen: require('../../../assets/pets/shisi/listen.png'),
  },
  alan: {
    idle: require('../../../assets/pets/alan/idle.png'),
    happy: require('../../../assets/pets/alan/happy.png'),
    sleep: require('../../../assets/pets/alan/sleep.png'),
    read: require('../../../assets/pets/alan/read.png'),
    listen: require('../../../assets/pets/alan/listen.png'),
  },
  xiaoman: {
    idle: require('../../../assets/pets/xiaoman/idle.png'),
    happy: require('../../../assets/pets/xiaoman/happy.png'),
    sleep: require('../../../assets/pets/xiaoman/sleep.png'),
    read: require('../../../assets/pets/xiaoman/read.png'),
    listen: require('../../../assets/pets/xiaoman/listen.png'),
  },
  generic: {
    idle: require('../../../assets/pets/generic/idle.png'),
    happy: require('../../../assets/pets/generic/happy.png'),
    sleep: require('../../../assets/pets/generic/sleep.png'),
    read: require('../../../assets/pets/generic/read.png'),
    listen: require('../../../assets/pets/generic/listen.png'),
  },
};

const CHARACTERS: Array<{ key: PetCharacter; label: string }> = [
  { key: 'shisi', label: '十四' },
  { key: 'alan', label: '阿岚' },
  { key: 'xiaoman', label: '小满' },
  { key: 'generic', label: '挽夏' },
];

const LINE_VISIBLE_MS = 4500;
const PETTING_MS = 1600;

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

  const { width, height } = useWindowDimensions();
  const insets = useSafeAreaInsets();
  const minTop = insets.top + 52;

  const fallbackId = characterId ?? boot?.active_character_id ?? boot?.characters?.[0]?.id ?? null;
  const fallbackName = name ?? boot?.characters.find((c) => c.id === fallbackId)?.name ?? null;
  const currentId = fallbackId ?? '';
  const resolvedChar = resolveCharacterKey(fallbackId, fallbackName);
  const [charOverride, setCharOverride] = useState<PetCharacter | null>(null);
  const charKey = charOverride ?? resolvedChar;

  const [position, setLocalPosition] = useState<PetPosition>(() =>
    defaultPosition(width, height, insets.top, insets.bottom, PET_SIZE),
  );
  const [lineVisible, setLineVisible] = useState(false);
  const [menuOpen, setMenuOpen] = useState(false);
  const [petting, setPetting] = useState(false);

  const breathe = useRef(new Animated.Value(1)).current;
  const sway = useRef(new Animated.Value(0)).current;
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

  // 首次挂载拉取持久化偏好；之后由 store 动作同步。
  useEffect(() => {
    void hydrate();
  }, [hydrate]);

  // 尺寸变化 / 偏好位置越界时回收到可视区内；旧位置迁移到默认落点。
  // 预览态只读，绝不回写全局偏好。
  useEffect(() => {
    if (preview || !prefs.enabled || width <= 0 || height <= 0) return;
    const legacy = isLegacyPosition(prefs.position, minTop);
    const raw = legacy
      ? defaultPosition(width, height, insets.top, insets.bottom, PET_SIZE)
      : prefs.position;
    const clamped = clampPosition(raw.x, raw.y, PET_SIZE, width, height - insets.bottom, minTop);
    setLocalPosition(clamped);
    if (clamped.x !== prefs.position.x || clamped.y !== prefs.position.y) {
      setPosition(clamped);
    }
  }, [preview, prefs.enabled, width, height, minTop, insets.bottom, prefs.position, setPosition]);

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

  // 呼吸 / 摇摆循环；reduce-motion 或预览态静态显示。
  useEffect(() => {
    if (reduceMotion || preview) {
      breathe.setValue(1);
      sway.setValue(0);
      return;
    }
    const breatheLoop = Animated.loop(
      Animated.sequence([
        Animated.timing(breathe, { toValue: 1.04, duration: 900, useNativeDriver: true, easing: Easing.inOut(Easing.ease) }),
        Animated.timing(breathe, { toValue: 1, duration: 900, useNativeDriver: true, easing: Easing.inOut(Easing.ease) }),
      ]),
    );
    const swayLoop = Animated.loop(
      Animated.sequence([
        Animated.timing(sway, { toValue: 1.5, duration: 1100, useNativeDriver: true }),
        Animated.timing(sway, { toValue: -1.5, duration: 1100, useNativeDriver: true }),
      ]),
    );
    breatheLoop.start();
    swayLoop.start();
    return () => {
      breatheLoop.stop();
      swayLoop.stop();
    };
  }, [reduceMotion, preview, breathe, sway]);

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
  const source = SPRITES[charKey][shownState];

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
      if (longTimer.current) clearTimeout(longTimer.current);
      longTimer.current = setTimeout(() => {
        if (!d.moved) {
          d.longFired = true;
          setMenuOpen(true);
        }
      }, LONG_PRESS_MS);
      void g;
    },
    [position.x, position.y],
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
      const bounded = clampPosition(d.baseX + g.dx, d.baseY + g.dy, PET_SIZE, width, height - insets.bottom, minTop);
      d.curX = bounded.x;
      d.curY = bounded.y;
      setLocalPosition(bounded);
    },
    [width, height, insets.bottom, minTop],
  );

  const onRelease = useCallback(
    (_: GestureResponderEvent, g: PanResponderGestureState) => {
      const d = dragRef.current;
      d.dragging = false;
      if (longTimer.current) clearTimeout(longTimer.current);

      if (d.moved) {
        // 松手吸附最近左右边缘；y 保持在安全区内（用拖动中的实时坐标，不用旧 state）。
        const curX = d.curX || position.x;
        const curY = d.curY || position.y;
        const targetX = curX < width / 2 ? 8 : Math.max(8, width - PET_SIZE - 12);
        const snapped = clampPosition(targetX, curY, PET_SIZE, width, height - insets.bottom, minTop);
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
    [position.x, position.y, width, height, insets.bottom, minTop, preview, setPosition, onOpenChat, currentId, go, say],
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
          <Image source={SPRITES[charKey].idle} style={styles.miniSprite} resizeMode="contain" />
        </Pressable>
      </View>
    );
  }

  const spriteHeight = PET_SIZE * PET_SPRITE_RATIO;

  return (
    <View style={[styles.overlay, preview && styles.previewOverlay]} pointerEvents="box-none">
      <Animated.View
        style={[
          styles.petBox,
          preview ? styles.previewPetBox : { left: position.x, top: position.y },
          { height: spriteHeight, transform: [{ scaleY: breathe }, { rotate: `${sway}deg` }] },
        ]}
        {...(preview ? {} : responder.panHandlers)}
        accessibilityRole="button"
        accessibilityLabel={`桌宠${name ? `（${name}）` : ''}，当前${PET_STATE_LABEL[shownState]}，轻点摸头，双击聊天，长按菜单`}
      >
        {lineVisible && prefs.line ? (
          <View style={[styles.speech, { backgroundColor: theme.surface, borderColor: theme.line }]}>
            <Text style={[type.meta, { color: theme.text }]} numberOfLines={3}>
              {prefs.line}
            </Text>
          </View>
        ) : null}

        {/* 柔和椭圆落影 */}
        <View style={[styles.shadow, { backgroundColor: theme.shadow }]} />

        <Image source={source} style={styles.sprite} resizeMode="contain" />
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
  },
  petBox: { position: 'absolute', width: PET_SIZE, alignItems: 'flex-end' },
  previewPetBox: { position: 'relative' },
  sprite: { width: '100%', height: '100%' },
  shadow: { position: 'absolute', bottom: 4, width: '72%', height: 14, borderRadius: radius.pill },
  speech: {
    position: 'absolute',
    bottom: '100%',
    left: 0,
    maxWidth: 180,
    borderRadius: radius.bubble,
    borderWidth: hairline.width,
    paddingHorizontal: space.sm,
    paddingVertical: space.xs,
    marginBottom: 6,
  },
  miniWrap: { position: 'absolute' },
  previewMini: { position: 'relative' },
  miniSprite: { width: 46, height: 46 },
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
  menuActions: { flexDirection: 'row', justifyContent: 'flex-end', gap: space.md },
  menuAction: { minHeight: touch.min, paddingHorizontal: space.md, alignItems: 'center', justifyContent: 'center' },
});

export default PetOverlay;
