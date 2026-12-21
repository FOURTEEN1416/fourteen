/**
 * 多选态工具条（1.8.0）：进入多选后贴在顶栏下方，显示已选数量与批量动作。
 * 动作：转发 / 删除 / 收藏 / 退出多选；批量逐条结果反馈由壳层聚合后 toast。
 */

import React from 'react';
import { Pressable, StyleSheet, Text, View } from 'react-native';
import { Ionicons } from '@expo/vector-icons';

import { useTheme } from '../../theme/ThemeProvider';
import { radius, space, touch } from '../../theme/tokens';
import { light as hapticLight } from '../../lib/haptics';

interface SelectionBarProps {
  count: number;
  onForward: () => void;
  onDelete: () => void;
  onFavorite: () => void;
  onCancel: () => void;
}

export function SelectionBar({ count, onForward, onDelete, onFavorite, onCancel }: SelectionBarProps) {
  const { theme, type } = useTheme();

  return (
    <View style={[styles.bar, { backgroundColor: theme.surfaceRaised, borderBottomColor: theme.hair }]}>
      <Pressable
        onPress={() => {
          void hapticLight();
          onCancel();
        }}
        hitSlop={8}
        accessibilityRole="button"
        accessibilityLabel="退出多选"
      >
        <Ionicons name="close" size={22} color={theme.text} />
      </Pressable>

      <Text style={[type.body, { color: theme.text, fontWeight: '600' }]}>已选 {count} 条</Text>

      <View style={styles.actions}>
        <Pressable
          onPress={() => {
            void hapticLight();
            onForward();
          }}
          hitSlop={8}
          accessibilityRole="button"
          accessibilityLabel="批量转发"
          style={styles.action}
        >
          <Ionicons name="send-outline" size={20} color={theme.brand} />
          <Text style={[type.meta, { color: theme.brand }]}>转发</Text>
        </Pressable>

        <Pressable
          onPress={() => {
            void hapticLight();
            onFavorite();
          }}
          hitSlop={8}
          accessibilityRole="button"
          accessibilityLabel="批量收藏"
          style={styles.action}
        >
          <Ionicons name="star-outline" size={20} color={theme.her} />
          <Text style={[type.meta, { color: theme.her }]}>收藏</Text>
        </Pressable>

        <Pressable
          onPress={() => {
            void hapticLight();
            onDelete();
          }}
          hitSlop={8}
          accessibilityRole="button"
          accessibilityLabel="批量删除"
          style={styles.action}
        >
          <Ionicons name="trash-outline" size={20} color={theme.danger} />
          <Text style={[type.meta, { color: theme.danger }]}>删除</Text>
        </Pressable>
      </View>
    </View>
  );
}

const styles = StyleSheet.create({
  bar: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: space.md,
    paddingHorizontal: space.lg,
    height: touch.min,
    borderBottomWidth: StyleSheet.hairlineWidth,
  },
  actions: { flexDirection: 'row', alignItems: 'center', gap: space.lg, marginLeft: 'auto' },
  action: { flexDirection: 'row', alignItems: 'center', gap: space.xs },
});
