/**
 * 账号数据导出纯逻辑（1.8.0）：清单 + 全量聊天记录的分页聚合、Markdown / JSON 文本生成。
 *
 * 本模块不触网、不写日志；聊天正文只进入生成的文件内容，不落 console / 远端日志。
 */

import type { ExportChatItem, ExportChatPage, ExportManifest } from '../api/accountApi';

/** 会话键 → 该会话聚合后的消息列表。 */
export interface AccountExportSessions {
  [sessionKey: string]: ExportChatItem[];
}

/** 账号导出整体数据（清单 + 各会话消息）。 */
export interface AccountExportData {
  manifest: ExportManifest;
  sessions: AccountExportSessions;
}

/** 防死循环兜底：单个会话最多拉取的页数。 */
const MAX_PAGES = 200;

/**
 * 分页聚合：按 cursor 循环拉完一个会话的全部消息，按 message_id 去重。
 *
 * @param fetchPage 分页拉取函数（真实实现为 accountApi.getExportChats），注入便于纯函数测试。
 * @param sessionKey 会话键。
 * @param opts.maxPages 页数上限（默认 {@link MAX_PAGES}）。
 */
export async function collectAllChatPages(
  fetchPage: (sessionKey: string, cursor: number | null) => Promise<ExportChatPage>,
  sessionKey: string,
  opts: { maxPages?: number } = {},
): Promise<ExportChatItem[]> {
  const maxPages = opts.maxPages ?? MAX_PAGES;
  const out: ExportChatItem[] = [];
  const seen = new Set<string>();
  let cursor: number | null = null;
  for (let page = 0; page < maxPages; page += 1) {
    const res = await fetchPage(sessionKey, cursor);
    for (const item of res.messages ?? []) {
      if (!item.message_id || seen.has(item.message_id)) continue;
      seen.add(item.message_id);
      out.push(item);
    }
    const next = res.next_cursor ?? null;
    if (!next) break;
    cursor = next;
  }
  return out;
}

function formatStamp(at: number | string | null): string {
  if (at === null || at === undefined || at === '') return '';
  const ts = typeof at === 'number' ? (at < 1e12 ? at * 1000 : at) : Date.parse(String(at));
  if (Number.isNaN(ts)) return '';
  const date = new Date(ts);
  const pad = (n: number) => (n < 10 ? `0${n}` : String(n));
  return `${date.getFullYear()}/${pad(date.getMonth() + 1)}/${pad(date.getDate())} ${pad(date.getHours())}:${pad(date.getMinutes())}`;
}

function roleLabel(role: string): string {
  return role === 'user' ? '我' : '她';
}

/** 生成 Markdown 导出台账：清单 + 各会话按时间排列的消息。 */
export function buildAccountExportMarkdown(data: AccountExportData): string {
  const lines: string[] = [];
  lines.push('# 我的账号数据导出', '');
  lines.push(`导出时间：${data.manifest.generated_at ?? ''}`, '');
  lines.push('## 导出清单');
  for (const section of data.manifest.sections ?? []) {
    lines.push(`- ${section.name}：${section.count} 条`);
  }
  lines.push('');
  Object.entries(data.sessions).forEach(([sessionKey, messages], idx) => {
    lines.push(`## 会话 ${idx + 1}${sessionKey ? `（${sessionKey}）` : ''}`);
    for (const item of messages ?? []) {
      const stamp = formatStamp(item.created_at);
      lines.push(`**${roleLabel(item.role)}**${stamp ? `（${stamp}）` : ''}：${item.content}`);
    }
    lines.push('');
  });
  return lines.join('\n');
}

/** 生成 JSON 导出文本：清单 + 各会话消息原结构。 */
export function buildAccountExportJson(data: AccountExportData): string {
  const payload = {
    generated_at: data.manifest.generated_at,
    sections: data.manifest.sections,
    sessions: Object.entries(data.sessions).map(([session_key, messages]) => ({
      session_key,
      messages,
    })),
  };
  return JSON.stringify(payload, null, 2);
}

/** 导出文件名：带本地时间戳，避免多次分享互相覆盖。 */
export function accountExportFileName(format: 'md' | 'json'): string {
  const d = new Date();
  const pad = (n: number) => (n < 10 ? `0${n}` : String(n));
  const stamp = `${d.getFullYear()}${pad(d.getMonth() + 1)}${pad(d.getDate())}-${pad(d.getHours())}${pad(d.getMinutes())}`;
  return `account-export-${stamp}.${format}`;
}
