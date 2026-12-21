/**
 * 角色卡分享底部弹层（P2-9）。
 *
 * 能力：
 * - 系统分享角色卡文本 + 导出链接（Share.share）；
 * - 复制分享链接 / 角色卡文本；
 * - 操作反馈走 haptics 三档；失败不抛异常。
 *
 * 挂载：由资料页 / 角色列表主控接入；本组件不依赖导航栈。
 */

import React, { useCallback, useState } from 'react';
import { Modal, Pressable, StyleSheet, Text, View } from 'react-native';

import {
  buildSharePayload,
  copyText,
  shareCharacterCard,
  type ShareCharacter,
} from '../../lib/shareCard';
import { success, warn } from '../../lib/haptics';
import { useTheme } from '../../theme/ThemeProvider';
import { radius, space } from '../../theme/tokens';
import { useSheetBottomPad } from '../../lib/useSheetInset';

export interface ShareSheetProps {
  visible: boolean;
  character: ShareCharacter | null;
  onClose: () => void;
}

export function ShareSheet({ visible, character, onClose }: ShareSheetProps) {
  const { theme, type } = useTheme();
  const [feedback, setFeedback] = useState('');
  const bottomPad = useSheetBottomPad();

  const handleShare = useCallback(async () => {
    if (!character) return;
    const outcome = await shareCharacterCard(character);
    if (outcome.error) {
      void warn();
      setFeedback('分享没调起来，再试一次');
      return;
    }
    if (outcome.shared) void success();
    onClose();
  }, [character, onClose]);

  const handleCopyLink = useCallback(async () => {
    if (!character) return;
    const { url } = buildSharePayload(character);
    const ok = await copyText(url);
    if (ok) {
      void success();
      setFeedback('链接已复制');
    } else {
      void warn();
      setFeedback('复制失败');
    }
  }, [character]);

  const handleCopyText = useCallback(async () => {
    if (!character) return;
    const { message } = buildSharePayload(character);
    const ok = await copyText(message);
    if (ok) {
      void success();
      setFeedback('角色卡文本已复制');
    } else {
      void warn();
      setFeedback('复制失败');
    }
  }, [character]);

  if (!character) return null;

  return (
    <Modal transparent visible={visible} animationType="slide" onRequestClose={onClose}>
      <Pressable style={[styles.backdrop, { backgroundColor: theme.overlay }]} onPress={onClose}>
        <View style={[styles.sheet, { backgroundColor: theme.surface, borderTopColor: theme.hair, paddingBottom: bottomPad }]}>
          <Text
            style={[type.meta, { color: theme.textDim, paddingVertical: space.sm, textAlign: 'center' }]}
            numberOfLines={1}
          >
            {`分享 ${character.name}`}
          </Text>

          <Pressable
            onPress={handleShare}
            hitSlop={4}
            accessibilityRole="button"
            accessibilityLabel="系统分享角色卡"
            style={[styles.action, { borderTopColor: theme.hair }]}
          >
            <Text style={[type.body, { color: theme.accent, textAlign: 'center' }]}>
              分享角色卡（文本 + 链接）
            </Text>
          </Pressable>

          <Pressable
            onPress={handleCopyLink}
            hitSlop={4}
            accessibilityRole="button"
            accessibilityLabel="复制分享链接"
            style={[styles.action, { borderTopColor: theme.hair }]}
          >
            <Text style={[type.body, { color: theme.text, textAlign: 'center' }]}>复制链接</Text>
          </Pressable>

          <Pressable
            onPress={handleCopyText}
            hitSlop={4}
            accessibilityRole="button"
            accessibilityLabel="复制角色卡文本"
            style={[styles.action, { borderTopColor: theme.hair }]}
          >
            <Text style={[type.body, { color: theme.text, textAlign: 'center' }]}>复制角色卡文本</Text>
          </Pressable>

          {feedback ? (
            <Text
              style={[type.meta, styles.feedback, { color: theme.textDim }]}
              numberOfLines={1}
            >
              {feedback}
            </Text>
          ) : null}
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
  feedback: { paddingTop: space.sm, textAlign: 'center' },
});
