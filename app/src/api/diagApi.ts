/**
 * 设置进阶（1.8.0，P1-10 / P2-6）：LLM BYOK / 语音供应商 / 日志摘要 / 反馈 / 版本与健康。
 *
 * 端点契约（BFF 前缀 `/api/app/v1`，与后端 routes_diag_v18 对齐）：
 * - GET  /settings/llm          → {default_provider, fallback_chain, providers:[…]}
 * - PUT  /settings/llm          {provider, api_key?, base_url?, model?} → {provider, saved}
 * - POST /settings/llm/test     {provider} → {provider, ok, latency_ms, error}
 * - GET  /settings/voice-provider → {voice:{enabled,current_engine,available_engines,health}}
 * - PUT  /settings/voice-provider {engine?, model?}
 * - GET  /settings/logs?lines=   → {items:[{time,level,module,msg}]}
 * - POST /support/feedback      {kind, content, contact?} → {receipt_id, status, created_at}
 * - GET  /version               → {version, build, server_time, health:{db,llm,voice}}
 *
 * 类型在本文件自定义，不动 shared/contracts.ts 与 appApi.ts。
 */

import { request } from './client';

const V1 = '/api/app/v1';

// ── 类型 ──────────────────────────────────────────────

export interface LlmProviderEntry {
  key: string;
  name: string;
  model: string;
  api_base: string;
  enabled: boolean;
  is_special: boolean;
  is_preset: boolean;
  has_key: boolean;
  /** 服务端恒回空串；掩码口径下明文永不落到本端。 */
  api_key: string;
}

export interface LlmSettings {
  default_provider: string;
  fallback_chain: string[];
  providers: LlmProviderEntry[];
}

export interface LlmTestResult {
  provider: string;
  ok: boolean;
  latency_ms: number;
  error: string;
}

export interface VoiceStatus {
  enabled: boolean;
  current_engine: string | null;
  available_engines: string[];
  health: Record<string, unknown> | null;
}

export interface VoiceProviderSettings {
  voice: VoiceStatus;
}

export interface LogEntry {
  time: string;
  level: string;
  module: string;
  msg: string;
}

export interface LogsResponse {
  items: LogEntry[];
}

export interface FeedbackResult {
  receipt_id: string;
  status: string;
  created_at: string;
}

export interface ServiceHealth {
  db: boolean;
  llm: boolean;
  voice: boolean;
}

export interface VersionInfo {
  version: string;
  build: string;
  server_time: number;
  health: ServiceHealth;
}

// ── LLM BYOK ───────────────────────────────────────────

export const getLlmSettings = () => request<LlmSettings>(`${V1}/settings/llm`);

export const putLlmSettings = (body: {
  provider: string;
  api_key?: string;
  base_url?: string;
  model?: string;
}) =>
  request<{ provider: LlmProviderEntry; saved: boolean }>(`${V1}/settings/llm`, {
    method: 'PUT',
    body,
  });

export const testLlm = (provider: string) =>
  request<LlmTestResult>(`${V1}/settings/llm/test`, {
    method: 'POST',
    body: { provider },
    timeoutMs: 30000,
  });

// ── 语音供应商 ──────────────────────────────────────────

export const getVoiceProvider = () => request<VoiceProviderSettings>(`${V1}/settings/voice-provider`);

export const putVoiceProvider = (body: { engine?: string; model?: string }) =>
  request<VoiceProviderSettings>(`${V1}/settings/voice-provider`, { method: 'PUT', body });

// ── 日志摘要 ───────────────────────────────────────────

export const getDiagnosticsLogs = (lines = 120) =>
  request<LogsResponse>(`${V1}/settings/logs`, { query: { lines } });

// ── 反馈 ────────────────────────────────────────────────

export const postFeedback = (body: { kind: string; content: string; contact?: string }) =>
  request<FeedbackResult>(`${V1}/support/feedback`, { method: 'POST', body, timeoutMs: 20000 });

// ── 版本 / 健康 ─────────────────────────────────────────

export const getVersion = () => request<VersionInfo>(`${V1}/version`);

/**
 * 界面回显的密钥：只取服务端给的掩码串（恒为空串）；未保存密钥时返回空串。
 * 明文 API key 永不在本端留存或回显——新输入只用于提交，不回显。
 */
export function maskedApiKey(entry: LlmProviderEntry): string {
  return entry.has_key ? entry.api_key ?? '' : '';
}
