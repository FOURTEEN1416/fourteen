/**
 * 「+」附加面板（messages 域）。
 *
 * 只放当前真实可用的项：通话 / 能力 / 分享；相册、拍摄等依赖未装库的能力不进面板。
 * 4 列网格、每格 72 高（图标 26 + 文字 12.5）；220ms 上滑入场，点遮罩关闭；
 * 「减少动效」开启时动画降为静态。
 */

import React, { useEffect, useRef } from 'react';
import {
  Animated,
  Easing,
  Modal,
  Pressable,
  Share,
  StyleSheet,
  Text,
  View,
} from 'react-native';
import { Ionicons } from '@expo/vector-icons';

import { useApp } from '../../store/appStore';
import { useTheme } from '../../theme/ThemeProvider';
import { motion, radius, space } from '../../theme/tokens';

export interface PlusPanelProps {
  /** 面板是否可见。 */
  visible: boolean;
  /** 点遮罩 / 关闭。 */
  onClose: () => void;
  /** 通话入口。 */
  onCall: () => void;
  /** 打开能力面板。 */
  onAction?: () => void;
  /** 提醒入口（本轮未在面板落格，预留）。 */
  onReminder?: () => void;
}

const CELL_HEIGHT = 72;
const SLIDE_OFFSET = 48;

export function PlusPanel({
  visible,
  onClose,
  onCall,
  onAction,
}: PlusPanelProps) {
  const { theme, type } = useTheme();
  const reduceMotion = useApp((s) => s.settings.reduce_motion);
  const slide = useRef(new Animated.Value(SLIDE_OFFSET)).current;

  useEffect(() => {
    if (!visible) return;
    if (reduceMotion) {
      slide.setValue(0);
      return;
    }
    slide.setValue(SLIDE_OFFSET);
    Animated.timing(slide, {
      toValue: 0,
      duration: motion.base,
      easing: Easing.out(Easing.cubic),
      useNativeDriver: true,
    }).start();
  }, [visible, reduceMotion, slide]);

  // 分享当前会话的一句话；系统分享面板取消 / 失败静默处理。
  const handleShare = async () => {
    onClose();
    try {
      await Share.share({ message: '来看看我和她的聊天。' });
    } catch {
      /* 用户取消或系统不可用，不打断对话 */
    }
  };

  const items: Array<{
    key: string;
    label: string;
    icon: keyof typeof Ionicons.glyphMap;
    onPress: () => void;
  }> = [
    { key: 'call', label: '通话', icon: 'call-outline', onPress: () => { onClose(); onCall(); } },
    ...(onAction
      ? [{ key: 'action', label: '能力', icon: 'sparkles-outline' as const, onPress: () => { onClose(); onAction(); } }]
      : []),
    { key: 'share', label: '分享', icon: 'share-outline', onPress: () => void handleShare() },
  ];

  return (
    <Modal transparent visible={visible} animationType="none" onRequestClose={onClose}>
      <Pressable
        style={[styles.backdrop, { backgroundColor: theme.overlay }]}
        onPress={onClose}
      >
        <Animated.View
          style={[
            styles.panel,
            { backgroundColor: theme.surface, borderTopColor: theme.line },
            { transform: [{ translateY: slide }] },
          ]}
        >
          <View style={styles.grid}>
            {items.map((item) => (
              <Pressable
                key={item.key}
                onPress={item.onPress}
                accessibilityRole="button"
                accessibilityLabel={item.label}
                style={({ pressed }) => [
                  styles.cell,
                  { opacity: pressed ? 0.6 : 1 },
                ]}
              >
                <Ionicons name={item.icon} size={26} color={theme.text} />
                <Text style={[type.meta, { color: theme.text2, marginTop: space.xs }]}>
                  {item.label}
                </Text>
              </Pressable>
            ))}
          </View>
        </Animated.View>
      </Pressable>
    </Modal>
  );
}

const styles = StyleSheet.create({
  backdrop: {
    flex: 1,
    justifyContent: 'flex-end',
  },
  panel: {
    borderTopWidth: 0.5,
    borderTopLeftRadius: radius.card,
    borderTopRightRadius: radius.card,
    paddingTop: space.md,
    paddingBottom: space.lg,
    paddingHorizontal: space.sm,
  },
  grid: {
    flexDirection: 'row',
    alignItems: 'center',
  },
  cell: {
    flex: 1,
    height: CELL_HEIGHT,
    alignItems: 'center',
    justifyContent: 'center',
    gap: space.xs,
  },
});
