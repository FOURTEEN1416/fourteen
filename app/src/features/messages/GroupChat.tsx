/**
 * 多人会话路由薄包装：转调统一 ChatShell（kind='multi'）。
 * 不再保留独立列表 / 气泡 / 输入区实现，这里只保留路由层兼容签名（room / title / onBack）。
 */

import React from 'react';

import ChatShell from './ChatShell';

export default function GroupChat({
  room,
  title,
  onBack,
}: {
  room: string;
  title: string;
  onBack: () => void;
}) {
  return <ChatShell kind="multi" targetId={room} title={title} onBack={onBack} />;
}
