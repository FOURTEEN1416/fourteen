/**
 * 群聊管理 BFF 调用封装（1.8.0 P0-4）。
 *
 * 契约（与后端并行实现同一套端点）：
 * - GET    /groups/{room_id}            群资料：群名 / 成员 / 群主 / 人数 / 创建时间
 * - GET    /groups/{room_id}/members    成员列表
 * - PATCH  /groups/{room_id}            改名（body: { name }）
 * - DELETE /groups/{room_id}/members/me 退群
 *
 * 页面只调这里的函数，不在 feature 里拼 URL 字符串。
 */

import { authHeaders, getBaseUrl, request } from './client';

const V1 = '/api/app/v1';

/** 群聊导出结果（与单聊 /chat/{cid}/export 同形）。 */
export interface GroupExportResult {
  format: 'json' | 'md';
  filename: string;
  content: string;
}

/** 群成员（群资料 / 成员列表同形） */
export interface GroupMemberInfo {
  character_id: string;
  name: string;
  avatar?: string;
}

/** 群资料（GET /groups/{room_id}） */
export interface GroupInfo {
  id: string;
  name: string;
  members: GroupMemberInfo[];
  owner: string;
  created_at: number;
  member_count: number;
}

/** 拉群资料；后端未就位时由调用方回退 bootstrap 成员数据。 */
export const getGroup = (roomId: string) =>
  request<GroupInfo>(`${V1}/groups/${encodeURIComponent(roomId)}`);

/** 拉成员列表（与群资料解耦，资料接口缺失时单独可用）。 */
export const getGroupMembers = (roomId: string) =>
  request<{ members: GroupMemberInfo[] }>(
    `${V1}/groups/${encodeURIComponent(roomId)}/members`,
  );

/** 改群名；返回更新后的群资料。 */
export const renameGroup = (roomId: string, name: string) =>
  request<GroupInfo>(`${V1}/groups/${encodeURIComponent(roomId)}`, {
    method: 'PATCH',
    body: { name },
  });

/** 退群（移除自己）；成功后不再收该群消息。 */
export const leaveGroup = (roomId: string) =>
  request<{ left: boolean }>(
    `${V1}/groups/${encodeURIComponent(roomId)}/members/me`,
    { method: 'DELETE' },
  );

/** 解析 Content-Disposition 文件名；缺省回退 group-{roomId}.{format}。 */
function parseFilename(header: string | null, roomId: string, format: 'json' | 'md'): string {
  if (header) {
    const match = /filename="?([^";]+)"?/.exec(header);
    if (match?.[1]) return match[1];
  }
  return `group-${roomId}.${format}`;
}

/** 按群导出聊天记录（与单聊导出同形：流式文本 + Content-Disposition 文件名）。 */
export async function exportGroup(
  roomId: string,
  format: 'json' | 'md',
): Promise<GroupExportResult> {
  const url = `${getBaseUrl()}${V1}/groups/${encodeURIComponent(roomId)}/export?format=${format}`;
  const res = await fetch(url, { headers: { ...authHeaders() } });
  const content = await res.text();
  if (!res.ok) throw new Error(`导出失败（${res.status}）`);
  return {
    format,
    filename: parseFilename(res.headers.get('Content-Disposition'), roomId, format),
    content,
  };
}

/**
 * 退群门槛（纯函数）：未确认 / 处理中一律拦截，确认且空闲才放行。
 * 二次确认由弹层承担，这里只做状态判定。
 */
export function canLeaveGroup(opts: { confirmed: boolean; leaving: boolean }): boolean {
  return opts.confirmed && !opts.leaving;
}
