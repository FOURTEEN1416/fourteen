/**
 * 长按气泡菜单：复制 / 朗读 / 引用 / 撤回（仅自己的）/ 删除本地。
 * 撤回只对自己发出、且服务端消息 ID 已绑定、未撤回的消息开放。
 * 朗读仅对角色文本 / 语音消息开放，合成与播放由壳层处理。
 */

import React from 'react';

import type { ChatMessage } from './model';
import { bodyText, isRecalled } from './model';
import { ActionSheet, type SheetAction } from './ActionSheet';

interface MessageActionsProps {
  message: ChatMessage | null;
  /** 撤回接口只对单聊开放；多人会话隐藏撤回项 */
  allowRecall?: boolean;
  onClose: () => void;
  onCopy: (msg: ChatMessage) => void;
  onQuote: (msg: ChatMessage) => void;
  onRecall: (msg: ChatMessage) => void;
  onDeleteLocal: (msg: ChatMessage) => void;
  /** 朗读角色消息（TTS 合成后本地播放） */
  onRead?: (msg: ChatMessage) => void;
  /** 收藏 / 取消收藏单条 */
  onFavorite?: (msg: ChatMessage) => void;
  /** 转发单条到其他会话 */
  onForward?: (msg: ChatMessage) => void;
  /** 进入多选态 */
  onMultiSelect?: (msg: ChatMessage) => void;
}

/** 复制文本：优先 Web clipboard；原生无 clipboard 依赖时静默兜底，不打断对话。 */
export async function copyText(text: string): Promise<boolean> {
  if (!text) return false;
  try {
    const nav = globalThis as { navigator?: { clipboard?: { writeText: (t: string) => Promise<void> } } };
    if (nav.navigator?.clipboard?.writeText) {
      await nav.navigator.clipboard.writeText(text);
      return true;
    }
  } catch {
    /* 忽略：落到返回 false */
  }
  return false;
}

export function MessageActions({
  message,
  allowRecall = false,
  onClose,
  onCopy,
  onQuote,
  onRecall,
  onDeleteLocal,
  onRead,
  onFavorite,
  onForward,
  onMultiSelect,
}: MessageActionsProps) {
  if (!message) return null;

  const mine = message.sender === 'user';
  const recalled = isRecalled(message);
  const canRecall = allowRecall && mine && !recalled && Boolean(message.messageId);
  const hasBody = bodyText(message).length > 0;
  // 朗读：对方消息、未撤回、有正文或带语音
  const canRead = !mine && !recalled && (hasBody || message.voice != null);

  const actions: SheetAction[] = [];

  if (hasBody) {
    actions.push({ label: '复制', onPress: () => onCopy(message) });
  }
  if (canRead && onRead) {
    actions.push({ label: '朗读', onPress: () => onRead(message) });
  }
  if (!recalled) {
    actions.push({ label: '引用', onPress: () => onQuote(message) });
  }
  if (!recalled && onFavorite) {
    actions.push({ label: '收藏', onPress: () => onFavorite(message) });
  }
  if (!recalled && onForward) {
    actions.push({ label: '转发', onPress: () => onForward(message) });
  }
  if (onMultiSelect) {
    actions.push({ label: '多选', onPress: () => onMultiSelect(message) });
  }
  if (canRecall) {
    actions.push({ label: '撤回', danger: true, onPress: () => onRecall(message) });
  }
  actions.push({ label: '删除本地', danger: true, onPress: () => onDeleteLocal(message) });

  return <ActionSheet visible={message != null} actions={actions} onClose={onClose} />;
}
