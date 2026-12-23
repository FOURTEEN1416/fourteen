/**
 * 统一消息列表（FlatList 虚拟化）。
 *
 * 优化口径：`initialNumToRender` / `maxToRenderPerBatch` / `windowSize` 控制首屏与
 * 滑动时的渲染窗口，`removeClippedSubviews` 回收离屏视图；1000 条会话只渲染可视区
 * 附近的行。贴底跟随、上滑过不强制拉回；上拉到顶补更早历史；离开底部出现回到底部浮标。
 */

import React, { forwardRef, useCallback, useEffect, useImperativeHandle, useRef, useState } from 'react';
import {
  FlatList,
  NativeScrollEvent,
  NativeSyntheticEvent,
  Pressable,
  StyleSheet,
  Text,
  View,
} from 'react-native';
import { Ionicons } from '@expo/vector-icons';

import type { ChatMessage } from './model';
import { MessageBubble } from './MessageBubble';
import { useTheme } from '../../theme/ThemeProvider';
import { cover, radius, space } from '../../theme/tokens';

export type ListRow =
  | { kind: 'divider'; key: string; label: string }
  | {
      kind: 'msg';
      key: string;
      msg: ChatMessage;
      showAvatar: boolean;
      showName: boolean;
      inGroup: boolean;
    };

/** 暴露给壳层的命令式能力：滚动定位到指定消息并高亮。 */
export interface MessageListHandle {
  scrollToMessage: (messageId: string) => boolean;
}

const NEAR_TOP = 60;
const BOTTOM_TOLERANCE = 48;

interface MessageListProps {
  kind: 'direct' | 'multi';
  rows: ListRow[];
  typing: boolean;
  /** 工具执行极轻状态文案（如「正在查天气…」）；优先于默认打字文案 */
  toolLabel?: string | null;
  hasMore: boolean;
  prepending: boolean;
  onPrepend: () => void;
  onLongPress: (msg: ChatMessage) => void;
  onRetry: (msg: ChatMessage) => void;
  footer?: React.ReactNode;
  /** 命中高亮的消息服务端 ID（定位后由壳层置位，2s 后清除）。 */
  highlightId?: string | null;
  /** 多选态：是否处于批量选择模式。 */
  selectMode?: boolean;
  /** 已选消息 id（messageId 优先，回落 key）。 */
  selectedIds?: string[];
  /** 多选态点按气泡切换选中。 */
  onToggleSelect?: (id: string) => void;
}

export const MessageList = forwardRef<MessageListHandle, MessageListProps>(function MessageList(
  {
    kind,
    rows,
    typing,
    toolLabel = null,
    hasMore,
    prepending,
    onPrepend,
    onLongPress,
    onRetry,
    footer,
    highlightId = null,
    selectMode = false,
    selectedIds = [],
    onToggleSelect,
  },
  ref,
) {
  const { theme, type } = useTheme();
  const listRef = useRef<FlatList<ListRow> | null>(null);
  const atBottomRef = useRef(true);
  const programmaticRef = useRef(false);
  // 首次进入 / 历史加载完之前，用户还没主动上滑过：这期间一律贴底，
  // 避免首帧布局回传的 offset=0 把 atBottom 判成 false，停在最旧一条。
  const userDraggedRef = useRef(false);
  const anchorRef = useRef<{ height: number; offset: number } | null>(null);
  const [showFloat, setShowFloat] = useState(false);

  // 稳定的多选回调：行内只传消息 id，避免每条气泡每次渲染都拿到新闭包击穿 memo。
  const handleToggleSelect = useCallback(
    (id: string) => onToggleSelect?.(id),
    [onToggleSelect],
  );

  const scrollToEnd = (animated: boolean) => {
    programmaticRef.current = true;
    userDraggedRef.current = false;
    listRef.current?.scrollToEnd({ animated });
    atBottomRef.current = true;
    setShowFloat(false);
    requestAnimationFrame(() => {
      programmaticRef.current = false;
    });
  };

  /** 定位到当前已加载消息里的目标；未命中返回 false（由壳层提示用户）。 */
  const scrollToMessage = (messageId: string): boolean => {
    const idx = rows.findIndex((r) => r.kind === 'msg' && r.msg.messageId === messageId);
    if (idx < 0) return false;
    programmaticRef.current = true;
    userDraggedRef.current = true;
    listRef.current?.scrollToIndex({ index: idx, animated: true, viewPosition: 0.3 });
    requestAnimationFrame(() => {
      programmaticRef.current = false;
    });
    return true;
  };

  useImperativeHandle(ref, () => ({ scrollToMessage }), [rows]);

  // 新消息 / 底部提示变化时，若原本就在底部则继续贴底；上滑过不强制拉回。
  // 首帧 FlatList 往往还没量完内容高度，scrollToEnd 会变空操作，所以补两次延迟重试。
  useEffect(() => {
    if (!(atBottomRef.current || !userDraggedRef.current)) return;
    scrollToEnd(false);
    const t1 = setTimeout(() => {
      if (!userDraggedRef.current) scrollToEnd(false);
    }, 80);
    const t2 = setTimeout(() => {
      if (!userDraggedRef.current) scrollToEnd(false);
    }, 300);
    return () => {
      clearTimeout(t1);
      clearTimeout(t2);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [rows, typing]);

  const handleScroll = (e: NativeSyntheticEvent<NativeScrollEvent>) => {
    if (programmaticRef.current) return;
    const { contentOffset, contentSize, layoutMeasurement } = e.nativeEvent;
    const bottom = contentSize.height - contentOffset.y - layoutMeasurement.height;
    const atBottom = bottom < BOTTOM_TOLERANCE;
    if (!userDraggedRef.current) {
      // 还在初始贴底阶段：忽略布局过程回传的中间态
      atBottomRef.current = true;
      setShowFloat(false);
      return;
    }
    atBottomRef.current = atBottom;
    setShowFloat(!atBottom);

    if (contentOffset.y < NEAR_TOP && hasMore && !prepending) {
      anchorRef.current = { height: contentSize.height, offset: contentOffset.y };
      onPrepend();
    }
  };

  const handleScrollBeginDrag = () => {
    userDraggedRef.current = true;
  };

  const handleContentSizeChange = (_w: number, h: number) => {
    const anchor = anchorRef.current;
    if (anchor) {
      programmaticRef.current = true;
      listRef.current?.scrollToOffset({
        offset: Math.max(0, h - anchor.height + anchor.offset),
        animated: false,
      });
      anchorRef.current = null;
      requestAnimationFrame(() => {
        programmaticRef.current = false;
      });
      return;
    }
    if (atBottomRef.current || !userDraggedRef.current) {
      programmaticRef.current = true;
      atBottomRef.current = true;
      setShowFloat(false);
      // 直接拿内容高度滚到末尾（比 scrollToEnd 更早生效），下一帧再补一次。
      listRef.current?.scrollToOffset({ offset: Math.max(0, h), animated: false });
      requestAnimationFrame(() => {
        if (atBottomRef.current && !userDraggedRef.current) {
          listRef.current?.scrollToEnd({ animated: false });
        }
        programmaticRef.current = false;
      });
    }
  };

  const renderItem = useCallback(
    ({ item }: { item: ListRow }) => {
      if (item.kind === 'divider') {
        return (
          <View style={styles.divider}>
            {/* 1.4.5 时间戳从「裸字浮在皱纸上」改一枚纸签：小圆角纸色底，和纸面有过渡 */}
            <View
              style={[
                styles.timeChip,
                { backgroundColor: cover.timeChip },
              ]}
            >
              <Text style={[type.meta, { color: theme.text3, fontSize: 12.5 }]}>{item.label}</Text>
            </View>
          </View>
        );
      }
      const highlighted = highlightId != null && item.msg.messageId === highlightId;
      const rowId = item.msg.messageId ?? item.msg.key;
      const selected = selectMode && selectedIds.includes(rowId);
      return (
        <View style={highlighted ? [styles.highlightRow, { backgroundColor: theme.accentSoft, borderColor: theme.accent }] : undefined}>
          <MessageBubble
            kind={kind}
            msg={item.msg}
            showAvatar={item.showAvatar}
            showName={item.showName}
            tail={!item.inGroup}
            selected={selected}
            onToggleSelect={handleToggleSelect}
            onLongPress={onLongPress}
            onRetry={onRetry}
          />
        </View>
      );
    },
    [kind, highlightId, selectMode, selectedIds, handleToggleSelect, onLongPress, onRetry, theme, type],
  );

  return (
    <View style={styles.container}>
      <FlatList
        ref={listRef}
        data={rows}
        keyExtractor={(r) => r.key}
        renderItem={renderItem}
        onScroll={handleScroll}
        onScrollBeginDrag={handleScrollBeginDrag}
        onContentSizeChange={handleContentSizeChange}
        scrollEventThrottle={16}
        keyboardShouldPersistTaps="handled"
        showsVerticalScrollIndicator={false}
        contentContainerStyle={styles.listContent}
        initialNumToRender={12}
        maxToRenderPerBatch={10}
        windowSize={8}
        removeClippedSubviews
        ListHeaderComponent={prepending ? <PrependHint label="早些时候的对话…" /> : undefined}
        ListFooterComponent={
          <>
            {typing || toolLabel ? (
              <TypingRow
                label={
                  toolLabel ?? (kind === 'multi' ? '有人正在想怎么接话' : '她正在输入')
                }
              />
            ) : null}
            {footer}
          </>
        }
      />

      {showFloat ? (
        <Pressable
          onPress={() => scrollToEnd(true)}
          hitSlop={8}
          accessibilityRole="button"
          accessibilityLabel="回到最新消息"
          style={[
            styles.float,
            {
              backgroundColor: cover.vellumLift,
              borderColor: theme.line,
            },
          ]}
        >
          <Ionicons name="arrow-down" size={16} color={theme.brand} />
        </Pressable>
      ) : null}
    </View>
  );
});

function PrependHint({ label }: { label: string }) {
  const { theme, type } = useTheme();
  return (
    <View style={styles.prepend}>
      <Text style={[type.meta, { color: theme.text3, marginLeft: space.sm }]}>{label}</Text>
    </View>
  );
}

function TypingRow({ label }: { label: string }) {
  const { theme, type } = useTheme();
  return (
    <View style={styles.typingRow}>
      <View style={styles.typingDots}>
        <View style={[styles.dot, { backgroundColor: theme.text3 }]} />
        <View style={[styles.dot, { backgroundColor: theme.text3 }]} />
        <View style={[styles.dot, { backgroundColor: theme.text3 }]} />
      </View>
      <Text style={[type.meta, { color: theme.text2, marginLeft: space.sm }]}>{label}…</Text>
    </View>
  );
}

const styles = StyleSheet.create({
  container: { flex: 1 },
  listContent: { paddingHorizontal: space.md, paddingTop: space.sm, paddingBottom: space.md },
  highlightRow: {
    borderRadius: radius.bubble,
    borderWidth: StyleSheet.hairlineWidth,
    padding: space.xs,
    marginBottom: space.xs,
  },
  divider: { alignItems: 'center', marginVertical: space.md },
  timeChip: { paddingHorizontal: 9, paddingVertical: 2, borderRadius: 3 },
  prepend: { flexDirection: 'row', alignItems: 'center', justifyContent: 'center', paddingVertical: space.sm },
  typingRow: { flexDirection: 'row', alignItems: 'center', paddingHorizontal: space.xl, paddingVertical: space.sm },
  typingDots: { flexDirection: 'row', gap: 4 },
  dot: { width: 5, height: 5, borderRadius: 3 },
  float: {
    position: 'absolute',
    bottom: 14,
    right: space.lg,
    width: 44,
    height: 44,
    borderRadius: 22,
    alignItems: 'center',
    justifyContent: 'center',
    borderWidth: StyleSheet.hairlineWidth,
    elevation: 2,
  },
});
