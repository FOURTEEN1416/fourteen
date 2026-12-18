/**
 * 通知中心（1.8.0，P1-7 / P2-3）：公告 / 通知流 / 未读汇总 / 已读回执 / 免打扰偏好。
 *
 * 端点契约（BFF 前缀 `/api/app/v1`，与后端 routes_notice_v18 对齐）：
 * - GET  /notices                    → {items:[…], unread_count}
 * - POST /notices/{id}/read          → {status, id}
 * - GET  /notifications?cursor=&limit= → {items:[…], next_cursor}
 * - GET  /notifications/unread       → {total, by_kind}
 * - POST /notifications/read         {ids:[]} → {marked}
 * - GET  /notifications/prefs        → {prefs:{dnd_enabled,dnd_start,dnd_end,badge_enabled}}
 * - PUT  /notifications/prefs
 *
 * 类型在本文件自定义，不动 shared/contracts.ts 与 appApi.ts。
 */

import { request } from './client';

const V1 = '/api/app/v1';

// ── 类型 ──────────────────────────────────────────────

export interface NoticeItem {
  id: number | string;
  title: string;
  body: string;
  /** 公告原始正文字段（后端 to_dict 用 content_md；封装层归一到 body）。 */
  content_md?: string;
  read: boolean;
  link?: string;
  link_label?: string;
  created_at?: number | string | null;
  [key: string]: unknown;
}

export interface NoticeList {
  items: NoticeItem[];
  unread_count: number;
}

export interface AppNotification {
  id: string;
  kind: string;
  title: string;
  body: string;
  read: boolean;
  created_at: number | string;
  ref_id?: string;
  [key: string]: unknown;
}

export interface NotificationPage {
  items: AppNotification[];
  next_cursor: number | null;
}

export interface UnreadSummary {
  total?: number;
  by_kind?: Record<string, number>;
}

export interface NotifPrefs {
  dnd_enabled: boolean;
  dnd_start: string;
  dnd_end: string;
  badge_enabled: boolean;
}

export interface PrefsResponse {
  prefs: NotifPrefs;
}

// ── 公告 ───────────────────────────────────────────────

export const listNotices = async (): Promise<NoticeList> => {
  const res = await request<NoticeList>(`${V1}/notices`);
  res.items = (res.items ?? []).map((n) => ({ ...n, body: n.body || n.content_md || '' }));
  return res;
};

export const markNoticeRead = (id: number | string) =>
  request<{ status: string; id: number | string }>(
    `${V1}/notices/${encodeURIComponent(String(id))}/read`,
    { method: 'POST' },
  );

// ── 通知流 ──────────────────────────────────────────────

export const listNotifications = (cursor?: number | null, limit = 30) =>
  request<NotificationPage>(`${V1}/notifications`, {
    query: { cursor: cursor ?? undefined, limit },
  });

export const getUnreadSummary = () => request<UnreadSummary>(`${V1}/notifications/unread`);

export const markNotificationsRead = (ids: string[]) =>
  request<{ marked: number }>(`${V1}/notifications/read`, {
    method: 'POST',
    body: { ids },
  });

// ── 偏好（免打扰 / 角标）─────────────────────────────────

export const getNotifPrefs = () => request<PrefsResponse>(`${V1}/notifications/prefs`);

export const putNotifPrefs = (patch: Partial<NotifPrefs>) =>
  request<PrefsResponse>(`${V1}/notifications/prefs`, { method: 'PUT', body: patch });

/**
 * 未读汇总：优先 total；缺失时回落 by_kind 各分类计数，夹紧到非负。
 */
export function unreadTotal(res: UnreadSummary): number {
  if (typeof res.total === 'number' && res.total >= 0) return res.total;
  const byKind = res.by_kind ?? {};
  return Math.max(
    0,
    Object.values(byKind).reduce((sum, n) => sum + (Number(n) || 0), 0),
  );
}
