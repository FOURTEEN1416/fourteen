/**
 * 多人会话路由薄包装：转调统一 ChatShell（kind='multi'）。
 *
 * 1.8.0 起在壳外挂群信息入口（顶栏右侧）：点击打开 GroupInfoScreen 覆盖层。
 * 成员 @ 解析与高亮由 ChatShell 消息链 + MessageBubble mentions 行承担：
 * 流事件 ev.mentions → 视图模型 msg.mentions → 气泡下方「@名字」陶土色标签。
 */

import React, { useState } from 'react';
import { Pressable, StyleSheet, View } from 'react-native';
import { Ionicons } from '@expo/vector-icons';

import ChatShell from './ChatShell';
import GroupInfoScreen from './GroupInfoScreen';
import { useTheme } from '../../theme/ThemeProvider';
import { space, touch } from '../../theme/tokens';

export default function GroupChat({
  room,
  title,
  onBack,
}: {
  room: string;
  title: string;
  onBack: () => void;
}) {
  const { theme } = useTheme();
  const [infoOpen, setInfoOpen] = useState(false);

  return (
    <View style={{ flex: 1 }}>
      <ChatShell kind="multi" targetId={room} title={title} onBack={onBack} />

      {!infoOpen ? (
        <Pressable
          style={styles.infoBtn}
          onPress={() => setInfoOpen(true)}
          accessibilityRole="button"
          accessibilityLabel="群信息"
          hitSlop={10}
        >
          <Ionicons name="information-circle-outline" size={22} color={theme.text} />
        </Pressable>
      ) : null}

      {infoOpen ? (
        <GroupInfoScreen roomId={room} title={title} onBack={() => setInfoOpen(false)} />
      ) : null}
    </View>
  );
}

const styles = StyleSheet.create({
  infoBtn: {
    position: 'absolute',
    top: space.md,
    right: space.sm,
    width: touch.min,
    height: touch.min,
    alignItems: 'center',
    justifyContent: 'center',
  },
});
