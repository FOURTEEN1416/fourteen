/**
 * 统一消息气泡（单聊 / 多人共用）。
 *
 * - 自己 / 对方两态；multi 时对方气泡额外显示名字 + 头像，单聊不显示；
 * - 支持 replySnippet（气泡内引用块）、recalled（墓碑）、status（pending / streaming /
 *   failed）、tail（同组末条带小尾巴）；
 * - 同一条消息的多个气泡归属同一行，不重复渲染时间戳与头像。
 */

import React from 'react';
import { Image, Pressable, StyleSheet, Text, View } from 'react-native';
import { Ionicons } from '@expo/vector-icons';

import type { ChatMessage } from './model';
import { bodyText, isRecalled } from './model';
import { ME_AVATAR } from '../../lib/meAvatar';
import { PortraitAvatar } from './PortraitAvatar';
import { useTheme } from '../../theme/ThemeProvider';
import { radius, space } from '../../theme/tokens';

interface MessageBubbleProps {
  kind: 'direct' | 'multi';
  msg: ChatMessage;
  showAvatar: boolean;
  showName: boolean;
  /** 同组最后一条（控制尾巴与间距） */
  tail: boolean;
  onLongPress: (msg: ChatMessage) => void;
  onRetry: (msg: ChatMessage) => void;
}

export function MessageBubble({
  kind,
  msg,
  showAvatar,
  showName,
  tail,
  onLongPress,
  onRetry,
}: MessageBubbleProps) {
  const { theme, type } = useTheme();
  const mine = msg.sender === 'user';

  // ── 墓碑：不显示原始正文，重启后走服务端 recalled_at 仍在 ──
  if (isRecalled(msg)) {
    return (
      <View style={styles.tombRow}>
        <Text style={[type.meta, { color: theme.text3, fontSize: 12 }]}>
          {msg.recalledBy === 'user' || mine ? '你撤回了一条消息' : '她撤回了一条消息'}
        </Text>
      </View>
    );
  }

  if (msg.sender === 'system') {
    return (
      <View style={styles.systemRow}>
        <Text style={[type.meta, { color: theme.text3, textAlign: 'center' }]} numberOfLines={2}>
          {bodyText(msg)}
        </Text>
      </View>
    );
  }

  const bubbles = msg.bubbles.length > 0 ? msg.bubbles : ['…'];
  const lastIndex = bubbles.length - 1;

  return (
    <View
      style={[
        styles.row,
        { justifyContent: mine ? 'flex-end' : 'flex-start', marginTop: tail ? 10 : 3 },
      ]}
    >
      {!mine ? (
        <View style={styles.avatarCol}>
          {showAvatar ? (
            <PortraitAvatar cid={msg.characterId} name={msg.name} size={40} />
          ) : null}
        </View>
      ) : null}

      <View style={[styles.bubbleCol, { alignItems: mine ? 'flex-end' : 'flex-start' }]}>
        {kind === 'multi' && !mine && showName ? (
          <Text style={[type.meta, styles.name, { color: theme.text3, fontSize: 11.5 }]} numberOfLines={1}>
            {msg.name}
          </Text>
        ) : null}

        {msg.replySnippet && (msg.replySnippet.text || msg.replySnippet.sender) ? (
          <View style={[styles.quote, { borderColor: theme.line, backgroundColor: theme.surface2 }]}>
            <View style={[styles.quoteBar, { backgroundColor: theme.her }]} />
            <View style={styles.quoteBody}>
              <Text style={[type.meta, { color: theme.her, fontSize: 11.5 }]} numberOfLines={1}>
                {msg.replySnippet.sender}
              </Text>
              <Text style={[type.meta, { color: theme.text2, fontSize: 12 }]} numberOfLines={1}>
                {msg.replySnippet.text}
              </Text>
            </View>
          </View>
        ) : null}

        {bubbles.map((part, i) => {
          const streaming = msg.streaming && i === lastIndex;
          return (
            <Pressable
              key={`${msg.key}-b-${i}`}
              onLongPress={() => onLongPress(msg)}
              delayLongPress={280}
              hitSlop={8}
              accessibilityRole="button"
              accessibilityLabel={part || '消息'}
              style={styles.bubblePress}
            >
              <View
                style={[
                  styles.bubble,
                  mine
                    ? { backgroundColor: theme.bubbleMe, borderColor: theme.bubbleMeBorder }
                    : { backgroundColor: theme.bubbleThem, borderColor: theme.bubbleThemBorder },
                  i === lastIndex ? null : styles.bubbleNotTail,
                ]}
              >
                <Text
                  style={[
                    type.chat,
                    { color: mine ? theme.bubbleMeText : theme.bubbleThemText, flexShrink: 1, minWidth: 0 },
                  ]}
                >
                  {part}
                  {streaming ? <Text style={{ opacity: 0.7 }}> ▍</Text> : null}
                </Text>
                {i === lastIndex ? (
                  <>
                    {/* 1.4.5 尾巴描边层：与气泡描边同色，接缝连续 */}
                    <View
                      style={[
                        styles.tail,
                        styles.tailOuter,
                        mine ? styles.tailOuterMine : styles.tailOuterThem,
                        mine
                          ? { borderLeftColor: theme.bubbleMeBorder }
                          : { borderRightColor: theme.bubbleThemBorder },
                      ]}
                    />
                    {/* 尾巴填充层：与气泡半透纸面的等效实色，盖住气泡边线，无断线 */}
                    <View
                      style={[
                        styles.tail,
                        mine ? styles.tailMine : styles.tailThem,
                        mine
                          ? { borderLeftColor: theme.bubbleMeSolid }
                          : { borderRightColor: theme.bubbleThemSolid },
                      ]}
                    />
                  </>
                ) : null}
              </View>
            </Pressable>
          );
        })}

        {msg.mentions.length > 0 ? (
          <View style={styles.mentionRow}>
            {msg.mentions.map((mention) => (
              <Text key={mention} style={[type.meta, { color: theme.her, fontWeight: '700' }]}>
                @{mention}
              </Text>
            ))}
          </View>
        ) : null}

        {msg.status === 'failed' ? (
          <View style={[styles.metaRow, { alignSelf: mine ? 'flex-end' : 'flex-start' }]}>
            <Pressable
              onPress={() => onRetry(msg)}
              hitSlop={8}
              accessibilityRole="button"
              accessibilityLabel="重发"
              style={styles.metaAction}
            >
              <Ionicons name="refresh" size={13} color={theme.danger} />
              <Text style={[type.meta, { color: theme.danger, fontSize: 11 }]}>重发</Text>
            </Pressable>
          </View>
        ) : null}
      </View>

      {mine ? (
        <View style={styles.avatarCol}>
          {showAvatar ? <Image source={ME_AVATAR} style={styles.meAvatar} /> : null}
        </View>
      ) : null}
    </View>
  );
}

const styles = StyleSheet.create({
  row: { flexDirection: 'row', alignItems: 'flex-start', gap: 8, paddingHorizontal: 12 },
  avatarCol: { width: 40, height: 40 },
  meAvatar: { width: 40, height: 40, borderRadius: 4 },
  bubbleCol: { maxWidth: '72%', flexShrink: 1, minWidth: 0 },
  name: { marginBottom: 4, marginLeft: 2 },
  quote: {
    flexDirection: 'row',
    borderWidth: StyleSheet.hairlineWidth,
    borderRadius: radius.bubble,
    marginBottom: 5,
    overflow: 'hidden',
  },
  quoteBar: { width: 3, borderRadius: radius.pill },
  quoteBody: { flex: 1, paddingHorizontal: space.sm, paddingVertical: space.sm2, gap: 2 },
  bubblePress: { marginVertical: 2 },
  bubble: {
    paddingHorizontal: 12,
    paddingVertical: 9,
    borderRadius: 4,
    borderWidth: StyleSheet.hairlineWidth,
    maxWidth: '100%',
    flexShrink: 1,
  },
  bubbleNotTail: { borderWidth: StyleSheet.hairlineWidth },
  tail: {
    position: 'absolute',
    width: 0,
    height: 0,
    borderTopColor: 'transparent',
    borderBottomColor: 'transparent',
  },
  // 内层填充三角：高 8（4+4）/ 长 6，根部压进气泡 1px 盖住边线
  tailMine: { top: 13, borderTopWidth: 4, borderBottomWidth: 4, right: -5, borderLeftWidth: 6 },
  tailThem: { top: 13, borderTopWidth: 4, borderBottomWidth: 4, left: -5, borderRightWidth: 6 },
  // 外层描边三角：整体大 1px（高 10 / 长 8），与气泡描边连成一线
  tailOuter: { top: 12, borderTopWidth: 5, borderBottomWidth: 5 },
  tailOuterMine: { right: -7, borderLeftWidth: 8 },
  tailOuterThem: { left: -7, borderRightWidth: 8 },
  mentionRow: { flexDirection: 'row', flexWrap: 'wrap', gap: space.sm, marginTop: 5, marginLeft: 2 },
  metaRow: { flexDirection: 'row', alignItems: 'center', gap: 9, marginTop: 4, minHeight: 14 },
  metaAction: { flexDirection: 'row', alignItems: 'center', gap: 3, minHeight: 44, minWidth: 44, justifyContent: 'center' },
  tombRow: { alignItems: 'center', marginVertical: space.sm },
  systemRow: { paddingHorizontal: space.xxl, paddingVertical: 5 },
});
