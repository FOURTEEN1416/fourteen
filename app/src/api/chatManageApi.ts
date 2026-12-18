/**
 * 聊天记录管理 + 全局搜索 + 通话记录 BFF 调用封装（1.8.0）。
 *
 * 本文件只承载 1.8.0 新增端点；既有类型仍在 shared/contracts，既有调用仍在 appApi.ts。
 * 路径前缀沿用既有 BFF：`/api/app/v1`。所有鉴权 / 401 刷新 / 错误信封由 client.request 统一处理。
 *
 * 端点契约（后端并行实现，见 docs/app/2026-12-18-APP功能差距审计-1.7.0后.md P0-2 / P0-5 / P1-12）：
 *  - GET    /chat/{cid}/messages/search?q=&limit=&cursor=
 *  - POST   /chat/{cid}/messages/{mid}/forward  {target_kind,target_id}
 *  - POST   /chat/{cid}/messages/batch           {action,ids,target_kind?,target_id?}
 *  - POST   /chat/{cid}/messages/{mid}/favorite ; DELETE /favorites/{mid} ; GET /favorites
 *  - POST   /chat/{cid}/messages/{mid}/delete   {hidden:true}
 *  - GET    /chat/{cid}/export?format=json|md
 *  - DELETE /chat/{cid}/messages                 {deleted:n}
 *  - GET    /search?q=&scopes=messages,characters,knowledge,moments&limit=
 *  - GET    /calls ; GET /calls/{id} ; DELETE /calls/{id} ; POST /calls/{id}/redial
 */

import { request, getBaseUrl, authHeaders } from './client';

const V1 = '/api/app/v1';

// ── 类型 ──────────────────────────────────────────────────────────────

export type MessageRole = 'user' | 'character' | 'system';
export type TargetKind = 'chat' | 'group';
export type BatchAction = 'forward' | 'delete' | 'favorite' | 'unfavorite';

export interface ThreadSearchHit {
  message_id: string;
  role: MessageRole;
  snippet: string;
  ts: number;
}

export interface ThreadSearchResult {
  items: ThreadSearchHit[];
  next_cursor: string | null;
}

export interface ForwardResult {
  message_id: string;
  session_id: string;
}

export interface BatchItemResult {
  id: string;
  ok: boolean;
  error?: string;
}

export interface BatchResult {
  results: BatchItemResult[];
  ok_count: number;
  fail_count: number;
}

export interface FavoriteItem {
  message_id: string;
  role: MessageRole;
  /** 消息正文片段（BFF 字段名 text） */
  text: string;
  ts: number;
  /** 原线程角色 id（跳回原线程用，BFF 字段名 character_id） */
  character_id?: string;
  favorited_at?: number;
}

export interface FavoriteListResult {
  items: FavoriteItem[];
  next_cursor: string | null;
}

export type CallKind = 'voice' | 'video';
/** 后端落库方向为 `out` / `in`；兼容旧枚举 outgoing/incoming。 */
export type CallDirection = 'incoming' | 'outgoing' | 'in' | 'out';
export type CallResult = 'completed' | 'missed' | 'failed' | 'rejected';

export interface CallRecord {
  id: string;
  character_id: string;
  name: string;
  kind: CallKind;
  direction: CallDirection;
  /** 秒级时间戳 */
  started_at: number;
  duration_ms: number;
  result: CallResult;
}

export interface CallListResult {
  items: CallRecord[];
  next_cursor: string | null;
}

export interface GlobalSearchHit {
  id: string;
  title: string;
  snippet: string;
  /** 点击后跳转的 App 内路径，如 /chat/{cid} */
  path: string;
}

export interface GlobalSearchGroup {
  scope: string;
  items: GlobalSearchHit[];
}

export interface ThreadExportResult {
  format: 'json' | 'md';
  filename: string;
  content: string;
}

/** 解析 Content-Disposition 里的 filename；缺省回退 chat-{cid}.md。 */
function parseFilename(header: string | null, cid: string, format: 'json' | 'md'): string {
  if (header) {
    const match = /filename="?([^";]+)"?/.exec(header);
    if (match?.[1]) return match[1];
  }
  return `chat-${cid}.${format}`;
}

// ── 线程内消息搜索 ──────────────────────────────────────────────────────

export function searchThreadMessages(
  cid: string,
  query: string,
  limit = 20,
  cursor?: string | null,
): Promise<ThreadSearchResult> {
  return request<ThreadSearchResult>(`${V1}/chat/${encodeURIComponent(cid)}/messages/search`, {
    query: { q: query, limit, cursor: cursor || undefined },
  });
}

// ── 转发 ──────────────────────────────────────────────────────────────

export function forwardMessage(
  cid: string,
  messageId: string,
  targetKind: TargetKind,
  targetId: string,
): Promise<ForwardResult> {
  return request<ForwardResult>(
    `${V1}/chat/${encodeURIComponent(cid)}/messages/${encodeURIComponent(messageId)}/forward`,
    { method: 'POST', body: { target_kind: targetKind, target_id: targetId } },
  );
}

// ── 批量操作 ─────────────────────────────────────────────────────────────

export function batchMessages(
  cid: string,
  action: BatchAction,
  ids: string[],
  target?: { targetKind: TargetKind; targetId: string },
): Promise<BatchResult> {
  return request<BatchResult>(`${V1}/chat/${encodeURIComponent(cid)}/messages/batch`, {
    method: 'POST',
    body: {
      action,
      ids,
      ...(target ? { target_kind: target.targetKind, target_id: target.targetId } : {}),
    },
  });
}

// ── 收藏 ────────────────────────────────────────────────────────────────

export function favoriteMessage(cid: string, messageId: string): Promise<{ message_id: string }> {
  return request<{ message_id: string }>(
    `${V1}/chat/${encodeURIComponent(cid)}/messages/${encodeURIComponent(messageId)}/favorite`,
    { method: 'POST', body: {} },
  );
}

export function unfavoriteMessage(messageId: string): Promise<{ message_id: string }> {
  return request<{ message_id: string }>(`${V1}/favorites/${encodeURIComponent(messageId)}`, {
    method: 'DELETE',
  });
}

export function listFavorites(cursor?: string | null, limit = 30): Promise<FavoriteListResult> {
  return request<FavoriteListResult>(`${V1}/favorites`, {
    query: { limit, cursor: cursor || undefined },
  });
}

// ── 单条隐藏 / 清空记录 / 导出 ──────────────────────────────────────────

export function deleteMessage(cid: string, messageId: string): Promise<{ hidden: boolean }> {
  return request<{ hidden: boolean }>(
    `${V1}/chat/${encodeURIComponent(cid)}/messages/${encodeURIComponent(messageId)}/delete`,
    { method: 'POST', body: {} },
  );
}

export function clearThreadMessages(cid: string): Promise<{ deleted: number }> {
  return request<{ deleted: number }>(`${V1}/chat/${encodeURIComponent(cid)}/messages`, {
    method: 'DELETE',
  });
}

export async function exportThread(cid: string, format: 'json' | 'md'): Promise<ThreadExportResult> {
  // BFF 导出为流式文本（非 JSON 信封），走原始 fetch 取正文与文件名。
  const url = `${getBaseUrl()}${V1}/chat/${encodeURIComponent(cid)}/export?format=${format}`;
  const res = await fetch(url, { headers: { ...authHeaders() } });
  const content = await res.text();
  if (!res.ok) throw new Error(`导出失败（${res.status}）`);
  return {
    format,
    filename: parseFilename(res.headers.get('Content-Disposition'), cid, format),
    content,
  };
}

// ── 全局搜索 ────────────────────────────────────────────────────────────

export function globalSearch(
  query: string,
  scopes: string[] = ['messages', 'characters', 'knowledge', 'moments'],
  limit = 20,
): Promise<{ groups: GlobalSearchGroup[] }> {
  return request<{ groups: GlobalSearchGroup[] }>(`${V1}/search`, {
    query: { q: query, scopes: scopes.join(','), limit },
  });
}

// ── 通话记录 ────────────────────────────────────────────────────────────

export function listCalls(limit = 30, cursor?: string | null): Promise<CallListResult> {
  return request<CallListResult>(`${V1}/calls`, { query: { limit, cursor: cursor || undefined } });
}

export function getCall(callId: string): Promise<CallRecord> {
  return request<CallRecord>(`${V1}/calls/${encodeURIComponent(callId)}`);
}

export function deleteCall(callId: string): Promise<{ deleted: boolean }> {
  return request<{ deleted: boolean }>(`${V1}/calls/${encodeURIComponent(callId)}`, {
    method: 'DELETE',
  });
}

export function redialCall(callId: string): Promise<{ call_id: string; character_id: string; kind: string; mode: string }> {
  return request<{ call_id: string; character_id: string; kind: string; mode: string }>(
    `${V1}/calls/${encodeURIComponent(callId)}/redial`,
    { method: 'POST', body: {} },
  );
}

// ── 纯函数（可单测，不触网） ────────────────────────────────────────────

/**
 * 聚合批量操作结果：以逐条结果为准重算成功 / 失败计数（服务端计数作兜底，前端本地复核）。
 */
export function aggregateBatch(results: BatchItemResult[]): BatchResult {
  const ok = results.filter((r) => r.ok).length;
  return {
    results,
    ok_count: ok,
    fail_count: results.length - ok,
  };
}

/** 通话时长格式化：不足 1 小时 mm:ss，满 1 小时 h:mm:ss；空 / 负按 00:00。 */
export function formatCallDuration(durationMs: number): string {
  if (!Number.isFinite(durationMs) || durationMs <= 0) return '00:00';
  const totalSec = Math.floor(durationMs / 1000);
  const h = Math.floor(totalSec / 3600);
  const m = Math.floor((totalSec % 3600) / 60);
  const s = totalSec % 60;
  const pad = (n: number) => String(n).padStart(2, '0');
  return h > 0 ? `${h}:${pad(m)}:${pad(s)}` : `${pad(m)}:${pad(s)}`;
}

/** 通话列表时间：今天 HH:mm，昨天「昨天」，更早 MM-DD HH:mm。 */
export function formatCallTime(ts: number): string {
  if (!ts || ts <= 0) return '';
  const d = new Date(ts * 1000);
  if (Number.isNaN(d.getTime())) return '';
  const pad = (n: number) => String(n).padStart(2, '0');
  const clock = `${pad(d.getHours())}:${pad(d.getMinutes())}`;
  const now = new Date();
  if (d.toDateString() === now.toDateString()) return clock;
  const yesterday = new Date(now);
  yesterday.setDate(now.getDate() - 1);
  if (d.toDateString() === yesterday.toDateString()) return `昨天 ${clock}`;
  return `${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${clock}`;
}

/** 全局搜索分组渲染数据：丢弃空分组，保持服务端顺序。 */
export function groupGlobalSearch(groups: GlobalSearchGroup[]): GlobalSearchGroup[] {
  return groups.filter((g) => g.items && g.items.length > 0);
}

/**
 * 清空记录门槛：必须经二次确认（confirmed=true）才放行；记录数为 0 时不动作。
 */
export function shouldClearMessages(confirmed: boolean, messageCount: number): boolean {
  return confirmed && messageCount > 0;
}

/**
 * 防抖执行器：waitMs 内重复 run 只保留最后一次；cancel 取消待执行的回调。
 * 抽成工厂便于在测试里用 jest 假时钟推进。
 */
export function createDebouncer(waitMs: number): { run: (fn: () => void) => void; cancel: () => void } {
  let timer: ReturnType<typeof setTimeout> | null = null;
  return {
    run(fn: () => void) {
      if (timer) clearTimeout(timer);
      timer = setTimeout(() => {
        timer = null;
        fn();
      }, waitMs);
    },
    cancel() {
      if (timer) clearTimeout(timer);
      timer = null;
    },
  };
}
