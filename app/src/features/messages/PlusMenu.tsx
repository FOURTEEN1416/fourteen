/**
 * 消息页顶栏「+」下拉菜单（messages 内部使用，不引第三方组件库）。
 *
 * 锚定右上角、从右上展开；浅色纸感圆角浮层，轻阴影 + 发丝边；点空白处或返回关闭。
 * 遮罩保持透明，不压深色底；菜单项配置见 plusMenuConfig.ts（纯函数，可单测）。
 */

import React, { useEffect, useRef } from 'react';
import {
  Animated,
  Easing,
  Modal,
  Pressable,
  StyleSheet,
  Text,
  View,
} from 'react-native';
import { Ionicons } from '@expo/vector-icons';

import { useApp } from '../../store/appStore';
import { useTheme } from '../../theme/ThemeProvider';
import { motion, radius, shadow, space } from '../../theme/tokens';
import { useSystemReduceMotion } from '../../lib/a11y';
import type { PlusMenuItem } from './plusMenuConfig';

export interface PlusMenuProps {
  /** 菜单是否可见。 */
  visible: boolean;
  /** 菜单项（由 buildPlusMenuItems 组装）。 */
  items: PlusMenuItem[];
  /** 点遮罩 / 返回 / 关闭。 */
  onClose: () => void;
  /** 选中某项：父级先关菜单再导航。 */
  onSelect: (item: PlusMenuItem) => void;
}

const ENTER_OFFSET = 10;

export function PlusMenu({ visible, items, onClose, onSelect }: PlusMenuProps) {
  const { theme, type } = useTheme();
  const reduceMotion = useApp((s) => s.settings.reduce_motion) || useSystemReduceMotion();
  const fade = useRef(new Animated.Value(0)).current;
  const slide = useRef(new Animated.Value(ENTER_OFFSET)).current;

  useEffect(() => {
    if (!visible) return;
    if (reduceMotion) {
      fade.setValue(1);
      slide.setValue(0);
      return;
    }
    fade.setValue(0);
    slide.setValue(ENTER_OFFSET);
    Animated.parallel([
      Animated.timing(fade, {
        toValue: 1,
        duration: motion.fast,
        easing: Easing.out(Easing.cubic),
        useNativeDriver: true,
      }),
      Animated.timing(slide, {
        toValue: 0,
        duration: motion.base,
        easing: Easing.out(Easing.cubic),
        useNativeDriver: true,
      }),
    ]).start();
  }, [visible, reduceMotion, fade, slide]);

  return (
    <Modal transparent visible={visible} animationType="none" onRequestClose={onClose}>
      <Pressable style={styles.backdrop} onPress={onClose} accessibilityRole="button" accessibilityLabel="关闭菜单">
        <View style={styles.anchor}>
          <Animated.View
            style={[
              styles.menu,
              {
                backgroundColor: theme.surfaceRaised,
                borderColor: theme.line,
                ...shadow('card'),
                opacity: fade,
                transform: [{ translateY: slide }],
              },
            ]}
          >
            {items.map((item, index) => (
              <Pressable
                key={item.key}
                accessibilityRole="button"
                accessibilityLabel={item.label}
                onPress={() => onSelect(item)}
                style={({ pressed }) => [
                  styles.row,
                  index > 0 ? { borderTopWidth: StyleSheet.hairlineWidth, borderTopColor: theme.line } : null,
                  pressed ? { backgroundColor: theme.surface2 } : null,
                ]}
              >
                <Ionicons name={item.icon} size={22} color={theme.text2} />
                <Text style={[type.body, { color: theme.text }]}>{item.label}</Text>
              </Pressable>
            ))}
          </Animated.View>
        </View>
      </Pressable>
    </Modal>
  );
}

const styles = StyleSheet.create({
  backdrop: { flex: 1, justifyContent: 'flex-start' },
  anchor: {
    flexDirection: 'row',
    justifyContent: 'flex-end',
    paddingTop: space.sm,
    paddingRight: space.sm,
  },
  menu: {
    minWidth: 168,
    borderRadius: radius.card,
    borderWidth: StyleSheet.hairlineWidth,
    paddingVertical: space.xs,
    overflow: 'hidden',
  },
  row: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: space.md,
    paddingHorizontal: space.lg,
    paddingVertical: space.md,
  },
});
