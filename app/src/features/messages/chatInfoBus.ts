/**
 * 聊天页与「聊天信息」页之间的一次性意图通道（1.8.0）。
 *
 * 为什么需要：聊天信息是独立全屏栈页（微信式），而「查找聊天记录」与「清空了记录」
 * 的效果要落在聊天页上（打开线程内搜索条 / 重新拉历史）。用路由参数传会有「返回后
 * 参数还在、再进来又触发一次」的问题，所以用一次性的意图集合：信息页写下意图，
 * 聊天页在 focus 时消费并清空。
 */

export type ThreadIntent = 'search' | 'reload';

const pending = new Map<string, Set<ThreadIntent>>();

export function requestThreadIntent(threadId: string, intent: ThreadIntent): void {
  if (!threadId) return;
  const set = pending.get(threadId) ?? new Set<ThreadIntent>();
  set.add(intent);
  pending.set(threadId, set);
}

/** 取出并清空该线程的意图。 */
export function consumeThreadIntents(threadId: string): ThreadIntent[] {
  if (!threadId) return [];
  const set = pending.get(threadId);
  if (!set || set.size === 0) return [];
  pending.delete(threadId);
  return Array.from(set);
}