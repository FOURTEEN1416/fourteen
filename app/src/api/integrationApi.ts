/**
 * 跨端票据（App BFF）。
 *
 * 指南 §3.4 / §9.3：
 *  - POST /api/app/v1/integration/tickets ← { problem_id?, src_session?, ttl_sec?=600 }
 *    → { ticket, launch_uri, expires_at }（一次性、绑定 user_id、TTL 600s）
 *
 * 兑换 / 结果回写 / SSE 由后端并行窗口实现；App 侧目前只签发 ticket。
 */

import { request } from './client';

const V1 = '/api/app/v1';

export interface IntegrationTicket {
  ticket: string;
  launch_uri: string;
  expires_at?: string;
}

export interface CreateTicketPayload {
  problem_id?: string;
  src_session?: string;
  ttl_sec?: number;
}

/** 签发一次性跨端票据；`launch_uri` 由后端拼好（scheme/host/query 与 ticket 绑定）。 */
export function createIntegrationTicket(payload: CreateTicketPayload): Promise<IntegrationTicket> {
  return request<IntegrationTicket>(`${V1}/integration/tickets`, {
    method: 'POST',
    body: payload,
  });
}
