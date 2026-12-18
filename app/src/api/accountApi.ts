/**
 * 账号自服务（1.8.0，P0-1）：改密 / 邀请码注册 / 协议同意与撤回 / 注销 / 数据导出 / 设备管理。
 *
 * 端点契约（BFF 前缀 `/api/app/v1`，与后端 routes_account_v18 / routes_identity 对齐）：
 * - POST   /account/password        {old_password, new_password}
 * - POST   /account/register         {login, password, invite_code?, display_name?}
 * - GET    /account/consent          → {agreed, agreement_version, agreed_at}
 * - DELETE /account/consent           撤回同意 → {status}
 * - DELETE /account                  {confirm_text} → 注销受理回执
 * - GET    /account/export            → {sections:[{key,name,count}], session_keys, generated_at}
 * - GET    /account/export/chat?session_key=&cursor=&limit=
 * - GET    /devices                   → {items:[{device_id,platform,last_seen,app_version}], current_device_id}
 * - DELETE /devices/{device_id}       → {deleted, server_time}
 *
 * 页面只调这里的函数，不拼 URL；类型在本文件自定义，不动 shared/contracts.ts。
 */

import { request } from './client';

const V1 = '/api/app/v1';

// ── 类型 ──────────────────────────────────────────────

export interface ConsentState {
  agreed: boolean;
  agreement_version: string;
  agreed_at: string | null;
}

export interface ExportSection {
  key: string;
  name: string;
  count: number;
}

export interface ExportManifest {
  sections: ExportSection[];
  session_keys: string[];
  generated_at: string | null;
}

export interface ExportChatItem {
  message_id: string;
  role: string;
  content: string;
  created_at: number | string | null;
  session_id?: string;
  character_id?: string;
  turn_id?: string;
}

export interface ExportChatPage {
  session_key: string;
  messages: ExportChatItem[];
  next_cursor: number | null;
}

export interface DeviceItem {
  device_id: string;
  platform: string;
  last_seen: number | string | null;
  app_version: string;
}

export interface DeviceList {
  items: DeviceItem[];
  current_device_id: string | null;
}

export interface RegisterResult {
  access_token?: string;
  refresh_token?: string;
  agreement_version?: string;
  needs_consent?: boolean;
  [key: string]: unknown;
}

// ── 改密 / 注册 ───────────────────────────────────────

export const changePassword = (body: { old_password: string; new_password: string }) =>
  request<{ detail: string }>(`${V1}/account/password`, { method: 'POST', body });

export const registerByInvite = (body: {
  login: string;
  password: string;
  invite_code?: string;
  display_name?: string;
}) => request<RegisterResult>(`${V1}/account/register`, { method: 'POST', body, auth: false });

// ── 协议同意 / 撤回 ────────────────────────────────────

export const getConsentState = () => request<ConsentState>(`${V1}/account/consent`);

export const withdrawConsent = () =>
  request<{ status: string }>(`${V1}/account/consent`, { method: 'DELETE' });

// ── 注销 ───────────────────────────────────────────────

export const deleteAccount = (confirmText: string) =>
  request<{ detail?: string; receipt?: Record<string, unknown>; [key: string]: unknown }>(
    `${V1}/account`,
    { method: 'DELETE', body: { confirm_text: confirmText }, timeoutMs: 20000 },
  );

// ── 数据导出 ───────────────────────────────────────────

export const getExportManifest = () => request<ExportManifest>(`${V1}/account/export`);

export const getExportChats = (sessionKey: string, cursor?: number | null, limit = 30) =>
  request<ExportChatPage>(`${V1}/account/export/chat`, {
    query: { session_key: sessionKey, cursor: cursor ?? undefined, limit },
  });

// ── 设备 ───────────────────────────────────────────────

export const listDevices = () => request<DeviceList>(`${V1}/devices`);

export const removeDevice = (deviceId: string) =>
  request<{ deleted: boolean; server_time: number }>(
    `${V1}/devices/${encodeURIComponent(deviceId)}`,
    { method: 'DELETE' },
  );

// ── 纯逻辑（供测试与屏内复用）────────────────────────────

/** 注销确认文案：必须逐字输入该词才放行。 */
export const CONFIRM_DELETE_TEXT = '注销';

/** 注销二次确认门槛：输入与确认文案一致才通过。 */
export function passDeleteGate(typed: string): boolean {
  return typed.trim() === CONFIRM_DELETE_TEXT;
}

/**
 * 导出聊天分页累积：后一批追加到已有条目之后；按 message_id 去重（重复下发不重复计入）。
 */
export function accumulateChats(prev: ExportChatItem[], next: ExportChatItem[]): ExportChatItem[] {
  const seen = new Set(prev.map((item) => item.message_id));
  const appended = next.filter((item) => {
    if (seen.has(item.message_id)) return false;
    seen.add(item.message_id);
    return true;
  });
  return [...prev, ...appended];
}
