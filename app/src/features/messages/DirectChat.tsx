/**
 * 单聊路由薄包装：转调统一 ChatShell（kind='direct'）。
 * 独立实现已并入 ChatShell，这里只保留路由层兼容签名
 * （cid / title / onBack / onOpenInfo / onOpenCall / onOpenVideoCall）。
 */

import React from 'react';

import ChatShell from './ChatShell';

export default function DirectChat({
  cid,
  title,
  onBack,
  onOpenInfo,
  onOpenCall,
  onOpenVideoCall,
}: {
  cid: string;
  title: string;
  onBack: () => void;
  /** 顶栏唯一的「⋯」→ 该角色的聊天信息页 */
  onOpenInfo?: () => void;
  onOpenCall?: () => void;
  onOpenVideoCall?: () => void;
}) {
  return (
    <ChatShell
      kind="direct"
      targetId={cid}
      title={title}
      onBack={onBack}
      onOpenInfo={onOpenInfo}
      onOpenCall={onOpenCall}
      onOpenVideoCall={onOpenVideoCall}
    />
  );
}