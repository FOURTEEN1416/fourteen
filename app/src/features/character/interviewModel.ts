/**
 * 引路人对话访谈的纯数据模型：草稿合并、对话轮次装配、两种草稿互转。
 * 不引 RN / 组件，便于单测；页面状态由 InterviewChat 持有。
 */

import type { CharacterDraft, InterviewDraft, InterviewTurn } from '../../shared/contracts';

/** 首屏引路人开场主文案 */
export const GUIDE_WELCOME = '聊一聊你心中的角色是什么样的';
/** 开场补充提示（主文案下一行） */
export const GUIDE_WELCOME_HINT = '名字、关系、她说话的样子，想到什么说什么';

/** 首屏快捷关系 chip */
export const RELATION_CHIPS = ['恋人', '老同学', '邻居', '同事'];

export const EMPTY_INTERVIEW_DRAFT: InterviewDraft = {
  name: '',
  relationship: '',
  description: '',
  personality: '',
  speaking_style: '',
  catchphrases: [],
  boundaries: [],
  world: '',
};

/** 对话消息：guide = 引路人，user = 我，system = 错误 / 提示（不进接口轮次） */
export interface InterviewMessage {
  id: string;
  role: 'guide' | 'user' | 'system';
  text: string;
  ts: number;
}

/** 合并草稿：base 为已有内容，patch 中有效字段覆盖；列表去重合并。 */
export function mergeInterviewDraft(base: InterviewDraft, patch: Partial<InterviewDraft>): InterviewDraft {
  const out: InterviewDraft = {
    name: patch.name ?? base.name,
    relationship: patch.relationship ?? base.relationship,
    description: patch.description ?? base.description,
    personality: patch.personality ?? base.personality,
    speaking_style: patch.speaking_style ?? base.speaking_style,
    world: patch.world ?? base.world,
    catchphrases: [...base.catchphrases],
    boundaries: [...base.boundaries],
  };
  for (const key of ['catchphrases', 'boundaries'] as const) {
    for (const item of patch[key] ?? []) {
      const text = String(item).trim();
      if (text && !out[key].includes(text)) out[key].push(text);
    }
  }
  return out;
}

/** 访谈草稿 → 落库用 CharacterDraft（对话只负责采集，字段映射在此收口）。 */
export function characterDraftFromInterview(draft: InterviewDraft): CharacterDraft {
  return {
    name: draft.name.trim(),
    description: draft.description.trim() || draft.personality.trim(),
    relationship: draft.relationship.trim(),
    personality: draft.personality.trim(),
    speaking_style: draft.speaking_style.trim(),
    anchors: draft.catchphrases.map((c) => c.trim()).filter(Boolean),
    example_dialogues: [],
    source: 'ai-chat',
    avatar_url: '',
  };
}

/** 聊天记录复刻返回的 CharacterDraft → 访谈草稿（口头禅对应 anchors）。 */
export function interviewDraftFromClone(draft: CharacterDraft): InterviewDraft {
  return {
    name: draft.name?.trim() ?? '',
    relationship: draft.relationship?.trim() ?? '',
    description: draft.description?.trim() ?? '',
    personality: draft.personality?.trim() ?? '',
    speaking_style: draft.speaking_style?.trim() ?? '',
    catchphrases: (draft.anchors ?? []).map((c) => String(c).trim()).filter(Boolean),
    boundaries: [],
    world: '',
  };
}

/** 消息列表 → 接口轮次；system 消息不发给服务端。保留完整历史（含首条 guide）。 */
export function turnsFromMessages(messages: InterviewMessage[]): InterviewTurn[] {
  return messages
    .filter((m) => m.role === 'guide' || m.role === 'user')
    .map((m) => ({ role: m.role as 'guide' | 'user', text: m.text }));
}

/** 供 previewCharacter 使用的历史格式：guide 对映 her，user 保持 user。 */
export function historyFromMessages(messages: InterviewMessage[]): Array<{ role: 'user' | 'her'; text: string }> {
  return turnsFromMessages(messages).map((t) => ({ role: t.role === 'guide' ? 'her' : 'user', text: t.text }));
}

/** 一句话现状：用于折叠态 LiveCard 与预览卡占位。 */
export function draftOneLiner(draft: InterviewDraft): string {
  return draft.description.trim() || draft.personality.trim() || draft.speaking_style.trim() || '';
}
