/**
 * 统一会话顶栏：返回 / 标题 / 副标题 / 右侧动作。
 *
 * 1.8.0 起单聊按微信的信息架构收口：右侧只有唯一的「⋯」→ 全屏「聊天信息」页
 * （通话、查找聊天记录、免打扰、置顶、提醒、背景、清空、导出、投诉都在那一页）。
 * 群聊右侧为横排可选动作（搜索 / 群信息 / 更多），谁传谁渲染。
 */

import React from 'react';
import { Pressable, StyleSheet, Text, View } from 'react-native';
import { Ionicons } from '@expo/vector-icons';

import { useTheme } from '../../theme/ThemeProvider';
import { cover, rowH, serifFamily, space, touch } from '../../theme/tokens';

interface ChatHeaderProps {
  title: string;
  subtitle?: string;
  onBack: () => void;
  /** 唯一「⋯」：进入该会话的聊天信息页 */
  onInfo?: () => void;
  /** 顶部搜索入口（线程内搜索） */
  onSearch?: () => void;
  /** 群信息入口（群聊顶栏横排按钮） */
  onGroupInfo?: () => void;
  /** 更多菜单 */
  onMore?: () => void;
  showCall?: boolean;
  onOpenCall?: () => void;
}

export function ChatHeader({
  title,
  subtitle,
  onBack,
  onInfo,
  onSearch,
  onGroupInfo,
  onMore,
  showCall,
  onOpenCall,
}: ChatHeaderProps) {
  const { theme, type } = useTheme();

  return (
    <View
      style={[
        styles.bar,
        {
          // 1.4.5 顶栏＝一条半透明纸带（压住纸纹、底发丝线），与内容和纸面柔和衔接
          backgroundColor: cover.barVellum,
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
        <Text
          style={[
            type.nav,
            { color: theme.text, fontFamily: serifFamily, fontSize: 18, letterSpacing: 1 },
          ]}
          numberOfLines={1}
        >
          {title}
        </Text>
        {subtitle ? (
          <Text
            style={[type.meta, { color: theme.text2, fontSize: 11, marginTop: 1 }]}
            numberOfLines={1}
          >
            {subtitle}
          </Text>
        ) : null}
      </View>

      <View style={styles.rightActions}>
        {onSearch ? (
          <Pressable
            onPress={onSearch}
            hitSlop={12}
            accessibilityRole="button"
            accessibilityLabel="搜索聊天记录"
            style={styles.side}
          >
            <Ionicons name="search-outline" size={21} color={theme.text} />
          </Pressable>
        ) : null}
        {onInfo ? (
          <Pressable
            onPress={onInfo}
            hitSlop={12}
            accessibilityRole="button"
            accessibilityLabel="聊天信息"
            style={styles.side}
          >
            <Ionicons name="ellipsis-horizontal" size={20} color={theme.text} />
          </Pressable>
        ) : null}
        {onGroupInfo ? (
          <Pressable
            onPress={onGroupInfo}
            hitSlop={12}
            accessibilityRole="button"
            accessibilityLabel="群信息"
            style={styles.side}
          >
            <Ionicons name="information-circle-outline" size={22} color={theme.text} />
          </Pressable>
        ) : null}
        {onMore ? (
          <Pressable
            onPress={onMore}
            hitSlop={12}
            accessibilityRole="button"
            accessibilityLabel="更多"
            style={styles.side}
          >
            <Ionicons name="ellipsis-horizontal" size={20} color={theme.text} />
          </Pressable>
        ) : null}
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
  rightActions: { flexDirection: 'row', alignItems: 'center', justifyContent: 'flex-end' },
  center: { flex: 1, alignItems: 'center', justifyContent: 'center' },
});