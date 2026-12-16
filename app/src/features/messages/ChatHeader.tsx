/**
 * 统一会话顶栏：返回 / 标题 / 副标题 / 通话按钮。
 * 单聊与多人同高同排版；多人副标题为成员名，单聊副标题为在场状态。
 */

import React from 'react';
import { Pressable, StyleSheet, Text, View } from 'react-native';
import { Ionicons } from '@expo/vector-icons';

import { useTheme } from '../../theme/ThemeProvider';
import { cover, rowH, serifFamily, space, touch } from '../../theme/tokens';

interface ChatHeaderProps {
  title: string;
  subtitle?: string;
  showCall?: boolean;
  onBack: () => void;
  onOpenCall?: () => void;
}

export function ChatHeader({ title, subtitle, showCall, onBack, onOpenCall }: ChatHeaderProps) {
  const { theme, type } = useTheme();

  return (
    <View
      style={[
        styles.bar,
        {
          // 1.4.5 顶栏＝一条半透明纸带（压住纸纹、底发丝线），与内容和纸面柔和衔接；墨色夜间仍用实底
          backgroundColor: theme.name === 'ink' ? theme.bg : cover.barVellum,
          borderBottomColor: theme.line,
        },
      ]}
    >
      <Pressable
        onPress={onBack}
        hitSlop={12}
        accessibilityRole="button"
        accessibilityLabel="返回"
        style={styles.side}
      >
        <Ionicons name="chevron-back" size={26} color={theme.text} />
      </Pressable>

      <View style={styles.center}>
        <Text style={[type.nav, { color: theme.text, fontFamily: serifFamily, fontSize: 18, letterSpacing: 1 }]} numberOfLines={1}>
          {title}
        </Text>
        {subtitle ? (
          <Text style={[type.meta, { color: theme.text2, fontSize: 11, marginTop: 1 }]} numberOfLines={1}>
            {subtitle}
          </Text>
        ) : null}
      </View>

      <View style={styles.side}>
        {showCall && onOpenCall ? (
          <Pressable
            onPress={onOpenCall}
            hitSlop={12}
            accessibilityRole="button"
            accessibilityLabel="通话"
            style={styles.side}
          >
            <Ionicons name="call-outline" size={22} color={theme.text} />
          </Pressable>
        ) : null}
      </View>
    </View>
  );
}

const styles = StyleSheet.create({
  bar: {
    flexDirection: 'row',
    alignItems: 'center',
    minHeight: rowH.nav,
    paddingHorizontal: space.sm,
    borderBottomWidth: StyleSheet.hairlineWidth,
  },
  side: { width: touch.min, height: touch.min, alignItems: 'center', justifyContent: 'center' },
  center: { flex: 1, alignItems: 'center', justifyContent: 'center' },
});
