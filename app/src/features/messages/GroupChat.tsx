/**
 * 多人会话路由薄包装：转调统一 ChatShell（kind='multi'）。
 *
 * 群信息入口通过 ChatShell 顶栏右侧横排按钮打开 GroupInfoScreen 覆盖层（不使用绝对定位叠层）。
 * 成员 @ 解析与高亮由 ChatShell 消息链 + MessageBubble mentions 行承担：
 * 流事件 ev.mentions → 视图模型 msg.mentions → 气泡下方「@名字」陶土色标签。
 */

import React, { useState } from 'react';
import { View } from 'react-native';

import ChatShell from './ChatShell';
import GroupInfoScreen from './GroupInfoScreen';

export default function GroupChat({
  room,
  title,
  onBack,
}: {
  room: string;
  title: string;
  onBack: () => void;
}) {
  const [infoOpen, setInfoOpen] = useState(false);

  return (
    <View style={{ flex: 1 }}>
      <ChatShell
        kind="multi"
        targetId={room}
        title={title}
        onBack={onBack}
        onGroupInfo={() => setInfoOpen(true)}
      />

      {infoOpen ? (
        <GroupInfoScreen roomId={room} title={title} onBack={() => setInfoOpen(false)} />
      ) : null}
    </View>
  );
}
