/**
 * 线程级动作（1.8.0 · 聊天信息页与聊天页共用）。
 *
 * 「导出聊天记录」「清空聊天记录」在微信式信息架构里属于「聊天信息」页的职责；
 * 聊天页本身不再放这两个入口。为避免两处各写一份，这里统一收口：
 * - 导出：调 BFF 导出接口拿正文 → 写缓存文件 → 系统分享；
 * - 清空：只调清空接口（BFF 明确不动记忆事实/情景），返回删掉的条数。
 */

import { File, Paths } from 'expo-file-system';
import { Share } from 'react-native';

import { clearThreadMessages, exportThread } from '../../api/chatManageApi';
import { exportGroup } from '../../api/groupApi';

export interface ExportOutcome {
  filename: string;
  bytes: number;
}

/** 导出并拉起系统分享；失败抛错，由调用方转成人话提示。 */
export async function exportThreadAndShare(cid: string, format: 'json' | 'md' = 'md'): Promise<ExportOutcome> {
  const res = await exportThread(cid, format);
  const fileName = res.filename || `chat-${cid}.${format}`;
  const file = new File(Paths.cache, fileName);
  await file.write(res.content);
  await Share.share({ title: fileName, message: '聊天记录导出', url: file.uri });
  return { filename: fileName, bytes: res.content.length };
}

/** 群聊导出并拉起系统分享；失败抛错，由调用方转成人话提示。 */
export async function exportGroupAndShare(
  roomId: string,
  format: 'json' | 'md' = 'md',
): Promise<ExportOutcome> {
  const res = await exportGroup(roomId, format);
  const fileName = res.filename || `group-${roomId}.${format}`;
  const file = new File(Paths.cache, fileName);
  await file.write(res.content);
  await Share.share({ title: fileName, message: '群聊记录导出', url: file.uri });
  return { filename: fileName, bytes: res.content.length };
}

/** 清空该线程聊天记录（不动记忆）；返回服务端删除条数。 */
export async function clearThreadMessagesOnly(cid: string): Promise<number> {
  const res = await clearThreadMessages(cid);
  return Number(res?.deleted ?? 0) || 0;
}