/**
 * 聊天记录管理 + 全局搜索 BFF 调用封装（1.8.0）。
 *
 * 本文件只承载 1.8.0 新增端点；既有类型仍在 shared/contracts，既有调用仍在 appApi.ts。
 * 路径前缀沿用既有 BFF：`/api/app/v1`。所有鉴权 / 401 刷新 / 错误信封由 client.request 统一处理。
 *
 * 端点契约（后端并行实现，见 docs/app/2026-12-18-APP功能差距审计-1.7.0后.md P0-2 / P0-5 / P1-12）：
 *  - GET    /chat/{cid}/messages/search?q=&limit=&cursor=
 *  - POST   /chat/{cid}/messages/{mid}/forward  {target_kind,target_id}
 *  - POST   /chat/{cid}/messages/batch           {action,ids,target_kind?,target_id?}
 *  - POST   /chat/{cid}/messages/{mid}/favorite ; DELETE /favorites/{mid} ; GET /favorites
 *  - DELETE /chat/{cid}/messages/{mid}         （单条隐藏，写 app_v18_message_hidden）
 *  - GET    /chat/{cid}/export?format=json|md
 *  - DELETE /chat/{cid}/messages                 {deleted:n}
 *  - GET    /search?q=&scopes=messages,characters,knowledge,moments&limit=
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
  // 后端路由：DELETE /chat/{cid}/messages/{mid}（用户侧隐藏，写 app_v18_message_hidden）
  return request<{ hidden: boolean }>(
    `${V1}/chat/${encodeURIComponent(cid)}/messages/${encodeURIComponent(messageId)}`,
    { method: 'DELETE' },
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
