/**
 * 角色预览卡：描述生成 / 聊天记录复刻 / 角色卡导入三条路共用。
 * 无脸信息卡视觉：名字 / 关系 / 语气状态 / 三句示例对话，纸感编辑风。
 */

import React from 'react';

import { InfoCard } from '../../components/InfoCard';

export interface PreviewCardProps {
  name: string;
  relationship: string;
  status?: string;
  prompts?: string[];
}

export default function PreviewCard({ name, relationship, status, prompts }: PreviewCardProps) {
  return (
    <InfoCard
      name={name.trim() || '未命名'}
      relationship={relationship.trim() || '唯一的你'}
      status={status?.trim() || '安静地在你身边'}
      prompts={(prompts ?? []).slice(0, 3)}
      size="hero"
      ratio="2:3"
    />
  );
}
