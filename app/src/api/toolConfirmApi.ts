/**
 * 敏感工具确认 / 客户端工具回执的 BFF 调用封装。
 *
 * 链路：SSE `tool_confirm` 事件 → 确认卡 → 本模块 resolve 回传 → 服务端归属校验
 * （按 user_id 隔离、TTL、一次性消费、幂等）→ 允许则真实执行原工具并回灌角色续写。
 * 页面只调这里，不在 feature 里拼 URL。
 */

import { request } from './client';
import type {
  AgentConfirmInfo,
  AgentContinuationResponse,
  AgentFile,
  AgentClientCall,
  SourceRef,
} from '../shared/contracts';

const V1 = '/api/app/v1';

/** 确认 / 回执续写响应（与服务端 outcome_response 对齐）。 */
export interface ToolConfirmContinuation extends AgentContinuationResponse {
  sources?: SourceRef[];
  files?: AgentFile[];
  client_call?: AgentClientCall;
  confirm?: AgentConfirmInfo;
}

/** 用户在确认卡上选择「允许」/「拒绝」；重复 resolve 服务端返回 409，不二次执行。 */
export const resolveToolConfirm = (confirmId: string, approved: boolean) =>
  request<ToolConfirmContinuation>(
    `${V1}/chat/tool-confirms/${encodeURIComponent(confirmId)}/resolve`,
    { method: 'POST', body: { approved } },
  );

/** 主动取消待确认挂起：服务端不执行任何副作用。 */
export const cancelToolConfirm = (confirmId: string) =>
  request<{ id: string; status: string }>(
    `${V1}/chat/tool-confirms/${encodeURIComponent(confirmId)}/cancel`,
    { method: 'POST' },
  );

/** 刷新 / 换设备后拉取当前账号仍等待确认的挂起列表。 */
export const listToolConfirms = (sessionId?: string) =>
  request<{ items: AgentConfirmInfo[] }>(`${V1}/chat/tool-confirms`, {
    query: sessionId ? { session_id: sessionId } : undefined,
  });

/** 回传客户端工具执行结果；响应可能继续 needs_client / needs_confirm / ok / denied / expired。 */
export const submitClientToolResult = (
  id: string,
  ok: boolean,
  result: unknown,
  error?: string | null,
) =>
  request<ToolConfirmContinuation>(`${V1}/agent/client-result`, {
    method: 'POST',
    body: { id, ok, result, error: error ?? null },
  });
