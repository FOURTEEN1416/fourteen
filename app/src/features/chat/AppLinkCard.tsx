/**
 * 聊天内通用深链卡片 + 过场叠层（W4）。
 *
 * - `AppLinkCard`：渲染解析后的 `<scheme:payload|文案>` 卡片；点按交回 `onPress`
 *   （由消息层调 `openAppLink` 分支执行深链）。
 * - `AppLinkTransition`：200–300ms 过场叠层；`reduce_motion` 开启时静态展示，
 *   超时自动撤，不依赖手动关闭。WebView 兜底默认关闭，本组件不内置 WebView。
 */

import React, { useEffect, useRef } from 'react';
import { Animated, Pressable, StyleSheet, Text, View } from 'react-native';
import { Ionicons } from '@expo/vector-icons';

import { useApp } from '../../store/appStore';
import { useTheme } from '../../theme/ThemeProvider';
import { radius, space } from '../../theme/tokens';

/**
 * 聊天内通用深链卡片解析（纯函数，可脱离 RN 单测）。
 *
 * 通用形式：`<scheme:payload|文案>`；scheme 原样交给 `openAppLink` 分支拼 URI，
 * 不绑定任何具体外部应用的数据。
 */
export interface AppLinkCardPayload {
  scheme: string;
  payload: string;
  label: string;
}

const CARD_RE = /<([a-z][a-z0-9_]*):([^|>]+)\|([^>]+)>/i;

/** 从一段气泡文本里解析深链卡片；整段匹配才识别，普通句子不猜测。 */
export function parseAppLinkCard(text: string): AppLinkCardPayload | null {
  if (!text) return null;
  const trimmed = text.trim();
  const match = trimmed.match(CARD_RE);
  if (!match) return null;
  const [, scheme, payload, label] = match;
  return {
    scheme: scheme.toLowerCase(),
    payload: payload.trim(),
    label: label.trim(),
  };
}

/** 过场叠层停留时长（指南 §4.1 / W4：200–300ms）。 */
const TRANSITION_MS = 260;

export function AppLinkCard({ payload, onPress }: { payload: AppLinkCardPayload; onPress: () => void }) {
  const { theme, type } = useTheme();
  return (
    <Pressable
      onPress={onPress}
      accessibilityRole="button"
      accessibilityLabel={payload.label}
      style={[styles.card, { backgroundColor: theme.surface, borderColor: theme.line }]}
    >
      <View style={[styles.icon, { backgroundColor: theme.accentSoft }]}>
        <Ionicons name="link-outline" size={18} color={theme.accent} />
      </View>
      <View style={styles.body}>
        <Text style={[type.body, styles.label, { color: theme.text }]} numberOfLines={1}>
          {payload.label}
        </Text>
        <Text style={[type.meta, styles.sub, { color: theme.text3 }]} numberOfLines={1}>
          {payload.scheme}://…
        </Text>
      </View>
      <Ionicons name="chevron-forward" size={18} color={theme.text3} />
    </Pressable>
  );
}

export function AppLinkTransition({ visible, onDone }: { visible: boolean; onDone: () => void }) {
  const { theme } = useTheme();
  const reduceMotion = useApp((s) => s.settings.reduce_motion);
  const fade = useRef(new Animated.Value(0)).current;
  const doneRef = useRef(false);

  useEffect(() => {
    if (!visible) return;
    doneRef.current = false;

    const finish = () => {
      if (doneRef.current) return;
      doneRef.current = true;
      onDone();
    };

    if (reduceMotion) {
      // 静态展示：不做淡入淡出，超时自动撤。
      const t = setTimeout(finish, TRANSITION_MS);
      return () => clearTimeout(t);
    }

    Animated.timing(fade, { toValue: 1, duration: 120, useNativeDriver: true }).start();
    const t = setTimeout(() => {
      Animated.timing(fade, { toValue: 0, duration: 100, useNativeDriver: true }).start(finish);
    }, TRANSITION_MS - 100);
    return () => clearTimeout(t);
  }, [visible, reduceMotion, fade, onDone]);

  if (!visible) return null;

  return (
    <Animated.View style={[styles.transition, { opacity: fade }]} pointerEvents="none">
      <View style={[styles.transitionInner, { backgroundColor: theme.accent }]}>
        <Ionicons name="grid-outline" size={24} color={theme.onAccent} />
        <Text style={[styles.transitionText, { color: theme.onAccent }]}>正在打开…</Text>
      </View>
    </Animated.View>
  );
}

const styles = StyleSheet.create({
  card: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: space.md,
    padding: space.md,
    borderRadius: radius.card,
    borderWidth: StyleSheet.hairlineWidth,
    minWidth: 200,
  },
  icon: {
    width: 36,
    height: 36,
    borderRadius: radius.sm,
    alignItems: 'center',
    justifyContent: 'center',
  },
  body: { flex: 1, minWidth: 0, gap: 2 },
  label: { fontSize: 15, fontWeight: '600' },
  sub: { fontSize: 11.5 },

  transition: {
    ...StyleSheet.absoluteFill,
    alignItems: 'center',
    justifyContent: 'center',
    backgroundColor: 'rgba(0,0,0,0.25)',
  },
  transitionInner: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: space.sm,
    paddingHorizontal: space.lg,
    paddingVertical: space.md,
    borderRadius: radius.pill,
  },
  transitionText: { fontSize: 13.5, fontWeight: '600' },
});
