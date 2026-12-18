/**
 * 角色创建入口（/character/new）。
 *
 * 1.7.0 起为「引路人对话式造人」：对话只负责采集，收尾走 previewCharacter →
 * 可编辑设定卡 → createCharacter 落库。页面编排见 InterviewChat。
 */

import React from 'react';

import InterviewChat from './InterviewChat';

export default function CharacterScreen() {
  return <InterviewChat />;
}
