/**
 * 造人对话气泡：引路人左侧徽标头像，我右侧头像；每条消息都带头像，连续消息也不隐藏。
 * 时间戳弱化显示；typing 态显示三点与「引路人正在想…」；failed 态给可重试入口。
 */

import React from 'react';
import { Image, Pressable, StyleSheet, Text, View } from 'react-native';
import { Ionicons } from '@expo/vector-icons';

import { useTheme } from '../../theme/ThemeProvider';
import { radius, space } from '../../theme/tokens';
import { ME_AVATAR } from '../../lib/meAvatar';
import { GUIDE_NAME, GuideBadge } from './GuideBadge';

export type BubbleSide = 'guide' | 'user' | 'system';

interface ChatBubbleProps {
  side: BubbleSide;
  text: string;
  ts: number;
  showName?: boolean;
  status?: 'typing' | 'failed';
  onRetry?: () => void;
}

function formatTime(ts: number): string {
  const d = new Date(ts);
  const hh = String(d.getHours()).padStart(2, '0');
  const mm = String(d.getMinutes()).padStart(2, '0');
  return `${hh}:${mm}`;
}

export function ChatBubble({ side, text, ts, showName, status, onRetry }: ChatBubbleProps) {
  const { theme, type } = useTheme();

  if (side === 'system') {
    return (
      <View style={styles.systemRow}>
        <Text style={[type.meta, { color: theme.text3, textAlign: 'center' }]} numberOfLines={3}>
          {text}
        </Text>
        {status === 'failed' && onRetry ? (
          <Pressable
            onPress={onRetry}
            hitSlop={8}
            accessibilityRole="button"
            accessibilityLabel="重试"
            style={styles.retry}
          >
            <Ionicons name="refresh" size={13} color={theme.danger} />
            <Text style={[type.meta, { color: theme.danger, fontSize: 11 }]}>再试一次</Text>
          </Pressable>
        ) : null}
      </View>
    );
  }

  const guide = side === 'guide';
  const bubbleStyle = guide
    ? { backgroundColor: theme.bubbleThem, borderColor: theme.bubbleThemBorder }
    : { backgroundColor: theme.bubbleMe, borderColor: theme.bubbleMeBorder };
  const textStyle = guide ? theme.bubbleThemText : theme.bubbleMeText;

  return (
    <View
      style={[
        styles.row,
        { justifyContent: guide ? 'flex-start' : 'flex-end' },
      ]}
    >
      {guide ? <GuideBadge size={40} /> : null}

      <View style={[styles.col, { alignItems: guide ? 'flex-start' : 'flex-end' }]}>
        {guide && showName ? (
          <Text style={[type.meta, styles.name, { color: theme.text3 }]} numberOfLines={1}>
            {GUIDE_NAME}
          </Text>
        ) : null}

        <View style={[styles.bubble, bubbleStyle]}>
          {status === 'typing' ? (
            <View style={styles.typingRow}>
              <View style={[styles.dot, { backgroundColor: theme.text3 }]} />
              <View style={[styles.dot, { backgroundColor: theme.text3 }]} />
              <View style={[styles.dot, { backgroundColor: theme.text3 }]} />
              <Text style={[type.meta, { color: textStyle, marginLeft: space.sm }]}>引路人正在想…</Text>
            </View>
          ) : (
            <Text style={[type.chat, { color: textStyle }]}>{text}</Text>
          )}
        </View>

        <Text style={[type.meta, styles.time, { color: theme.text3 }]}>{formatTime(ts)}</Text>
      </View>

      {!guide ? <Image source={ME_AVATAR} style={styles.meAvatar} /> : null}
    </View>
  );
}

const styles = StyleSheet.create({
  row: { flexDirection: 'row', alignItems: 'flex-start', gap: space.sm, paddingHorizontal: space.md },
  col: { maxWidth: '72%', minWidth: 0, gap: 3 },
  name: { marginBottom: 3, marginLeft: 2, fontSize: 11.5 },
  bubble: {
    maxWidth: '100%',
    borderRadius: radius.bubble,
    borderWidth: StyleSheet.hairlineWidth,
    paddingHorizontal: space.md,
    paddingVertical: space.sm + 2,
  },
  time: { fontSize: 11, opacity: 0.8 },
  meAvatar: { width: 40, height: 40, borderRadius: radius.avatar },
  typingRow: { flexDirection: 'row', alignItems: 'center', paddingVertical: 2 },
  dot: { width: 5, height: 5, borderRadius: 3, marginRight: 3 },
  systemRow: { alignItems: 'center', paddingHorizontal: space.xxl, paddingVertical: space.sm, gap: space.sm },
  retry: { flexDirection: 'row', alignItems: 'center', gap: space.xs, minHeight: 44, minWidth: 44, justifyContent: 'center' },
});
