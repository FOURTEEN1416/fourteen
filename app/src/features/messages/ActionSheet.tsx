/**
 * 轻量底部操作表（messages 内部使用，不引第三方组件库）。
 * 用于长按气泡后的简短动作选择；遮罩点击即关闭。
 */

import React from 'react';
import { Modal, Pressable, StyleSheet, Text, View } from 'react-native';

import { useTheme } from '../../theme/ThemeProvider';
import { radius, space } from '../../theme/tokens';
import { useSheetBottomPad } from '../../lib/useSheetInset';
import { light as hapticLight } from '../../lib/haptics';

export interface SheetAction {
  label: string;
  onPress: () => void;
  danger?: boolean;
}

export function ActionSheet({
  visible,
  title,
  actions,
  onClose,
}: {
  visible: boolean;
  title?: string;
  actions: SheetAction[];
  onClose: () => void;
}) {
  const { theme, type } = useTheme();
  const bottomPad = useSheetBottomPad();
  return (
    <Modal transparent visible={visible} animationType="slide" onRequestClose={onClose}>
      <Pressable style={[styles.backdrop, { backgroundColor: theme.overlay }]} onPress={onClose}>
        <View
          style={[
            styles.sheet,
            { backgroundColor: theme.surface, borderTopColor: theme.hair, paddingBottom: bottomPad },
          ]}
        >
          {title ? (
            <Text
              style={[type.meta, { color: theme.textDim, paddingVertical: space.sm, textAlign: 'center' }]}
              numberOfLines={1}
            >
              {title}
            </Text>
          ) : null}
          {actions.map((action) => (
            <Pressable
              key={action.label}
              onPress={() => {
                void hapticLight();
                onClose();
                action.onPress();
              }}
              style={[styles.action, { borderTopColor: theme.hair }]}
              hitSlop={4}
              accessibilityRole="button"
              accessibilityLabel={action.label}
              accessibilityState={{ disabled: false }}
            >
              <Text
                style={[
                  type.body,
                  { color: action.danger ? theme.danger : theme.text, textAlign: 'center' },
                ]}
              >
                {action.label}
              </Text>
            </Pressable>
          ))}
        </View>
      </Pressable>
    </Modal>
  );
}

const styles = StyleSheet.create({
  backdrop: { flex: 1, justifyContent: 'flex-end' },
  sheet: {
    borderTopWidth: 0.5,
    borderTopLeftRadius: radius.lg,
    borderTopRightRadius: radius.lg,
    paddingHorizontal: space.md,
  },
  action: { paddingVertical: space.md, borderTopWidth: 0.5 },
});
