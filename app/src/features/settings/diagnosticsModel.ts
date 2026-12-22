/**
 * 运行状态（原「诊断日志」）：把后端日志翻译成普通用户能看懂的提醒。
 *
 * 纯函数、无 React 依赖，便于单测：
 * - 默认界面只读 `headline` / `issueGroups`（全部为人话，不含 URL、session、
 *   msg_id、工具名、缓存 TTL 等内部细节）；
 * - 原始日志只进 `developerEntries` / `developerText`，默认折叠在「开发者详情」。
 */

import type { LogEntry } from '../../api/diagApi';

export type DiagnosticsTone = 'ok' | 'notice' | 'action';

export interface DiagnosticsIssue {
  /** 聚合键（同键合并） */
  key: string;
  /** 人话标题 */
  title: string;
  /** 人话说明 */
  detail: string;
  /** 简洁类别（如「记忆与回忆」「聊天回复」） */
  category: string;
  tone: 'notice' | 'action';
  /** 同类出现次数 */
  count: number;
  /** 最近一次出现时间（友好格式；拿不到为空串） */
  latestTime: string;
  /** 给用户的建议 */
  suggestion: string;
  /** 是否提供「重试」建议按钮 */
  retryable: boolean;
}

export interface DiagnosticsSummary {
  tone: DiagnosticsTone;
  /** 一切正常 / 有 N 条提醒 / 需要处理 */
  headline: string;
  /** 用户可见提醒组（按最近出现时间倒序） */
  issues: DiagnosticsIssue[];
  /** 用户可见提醒的总出现次数（同类合并后仍累加） */
  occurrenceCount: number;
  /** 原始日志（最新在前，仅开发者详情用） */
  developerEntries: LogEntry[];
  /** 复制诊断信息用的纯文本（含原始日志，仅反馈排障用） */
  developerText: string;
}

/** 正常技术日志：无论级别都不进用户默认界面。 */
const NOISE_PATTERNS: RegExp[] = [
  /LLM\s*缓存已启用/i,
  /LLM\s*cache\b.*(?:enabled|backend|ttl)/i,
  /HTTP\s+Request:/i,
  /Tool\s+registered:/i,
  /\[wx\]\[step=/i,
  /^\s*(?:GET|POST|PUT|DELETE|PATCH)\s+https?:\/\//i,
  // 服务启动 / 健康探针的技术告警：不影响用户使用，默认不展示。
  /Production environment detected with default CORS/i,
  /set API_CORS_ORIGINS/i,
  /部分组件健康检查未通过/i,
  /Health check dict has False values/i,
];

/** 记忆整理失败：已知、可自愈、不打扰用户。 */
const MEMORY_EXTRACT_RE = /(?:fact\s+extraction|事实抽取|事实提取|记忆整理)/i;

const FAILURE_HINT_RE = /(?:fail(?:ed|ure)?|exception|traceback|error|失败|异常|报错|错误)/i;

const ERROR_LEVEL_RE = /(?:error|critical|fatal|crit)/i;
const WARN_LEVEL_RE = /warn/i;
const QUIET_LEVEL_RE = /^(?:info|debug|trace|notice)$/i;

function msgOf(entry: LogEntry): string {
  return String(entry?.msg ?? '');
}

function levelOf(entry: LogEntry): string {
  return String(entry?.level ?? '').trim().toLowerCase();
}

export function isNoiseLog(entry: LogEntry): boolean {
  const msg = msgOf(entry);
  if (!msg) return true;
  return NOISE_PATTERNS.some((re) => re.test(msg));
}

/** 只保留「可能值得提醒」的日志：warn/error 级别，或正文带失败语义词。 */
export function isCandidateLog(entry: LogEntry): boolean {
  if (isNoiseLog(entry)) return false;
  const level = levelOf(entry);
  const msg = msgOf(entry);
  if (QUIET_LEVEL_RE.test(level)) return false;
  if (ERROR_LEVEL_RE.test(level) || WARN_LEVEL_RE.test(level)) return true;
  return FAILURE_HINT_RE.test(msg);
}

/** 日志时间转成用户能看懂的时间；不是时间就返回空串（避免把正文当时间露出）。 */
export function friendlyLogTime(raw: string): string {
  const text = String(raw ?? '').trim();
  if (!text) return '';
  // 只认时间戳（2026-12-21 22:15:25 / 22:15:25 / 纯毫秒），
  // 不把旧接口误塞进 time 的正文当时间。
  const date = text.match(/^(\d{4})-(\d{2})-(\d{2})[ T](\d{2}:\d{2})(?::\d{2})?/);
  if (date && date[2] && date[3] && date[4]) {
    return `${date[2]}-${date[3]} ${date[4]}`;
  }
  const clock = text.match(/^(\d{2}:\d{2})(?::\d{2})?(?:[.,]\d+)?$/);
  if (clock && clock[1]) return clock[1];
  if (/^\d{10,13}$/.test(text)) {
    const ms = text.length === 10 ? Number(text) * 1000 : Number(text);
    const d = new Date(ms);
    if (!Number.isNaN(d.getTime())) {
      const mm = String(d.getMonth() + 1).padStart(2, '0');
      const dd = String(d.getDate()).padStart(2, '0');
      const hh = String(d.getHours()).padStart(2, '0');
      const mi = String(d.getMinutes()).padStart(2, '0');
      return `${mm}-${dd} ${hh}:${mi}`;
    }
  }
  return '';
}

function categoryFromSource(source: string): string | null {
  if (/proactive|主动/.test(source)) return '主动消息';
  if (/voice|tts|asr|语音/.test(source)) return '语音';
  if (/memory|fact|记忆|事实/.test(source)) return '记忆与回忆';
  if (/knowledge|知识/.test(source)) return '知识库';
  if (/world|storyline|世界/.test(source)) return '她的生活';
  if (/wechat|ilink|微信|\bwx\b/.test(source)) return '私信消息';
  if (/llm|provider|model|模型/.test(source)) return '聊天回复';
  if (/sqlite|database|\bdb\b|数据库/.test(source)) return '数据存储';
  return null;
}

/** 把技术 module / 消息归到简洁类别，不在默认界面暴露模块名。 */
export function categoryOf(entry: LogEntry): string {
  const module = String(entry?.module ?? '').toLowerCase();
  const byModule = categoryFromSource(module);
  if (byModule) return byModule;
  const body = msgOf(entry).toLowerCase();
  return categoryFromSource(body) ?? '后台服务';
}

function isErrorLevel(entry: LogEntry): boolean {
  return ERROR_LEVEL_RE.test(levelOf(entry));
}

interface Accumulator {
  issue: Omit<DiagnosticsIssue, 'count' | 'latestTime'>;
  count: number;
  latestIndex: number;
  latestTime: string;
}

function addIssue(
  map: Map<string, Accumulator>,
  index: number,
  entry: LogEntry,
  issue: Omit<DiagnosticsIssue, 'count' | 'latestTime'>,
): void {
  const time = friendlyLogTime(entry.time);
  const existing = map.get(issue.key);
  if (existing) {
    existing.count += 1;
    existing.latestIndex = Math.max(existing.latestIndex, index);
    if (time) existing.latestTime = time;
    return;
  }
  map.set(issue.key, {
    issue,
    count: 1,
    latestIndex: index,
    latestTime: time,
  });
}

function isMemoryExtractionFailure(entry: LogEntry): boolean {
  // 已经过 isCandidateLog 过滤（warn/error 或失败语义词）；事实抽取/记忆整理
  // 的告警都归为「可自愈的记忆整理失败」，不要求正文必须出现 failed。
  return MEMORY_EXTRACT_RE.test(msgOf(entry));
}

function classifyIssue(entry: LogEntry): Omit<DiagnosticsIssue, 'count' | 'latestTime'> | null {
  if (!isCandidateLog(entry)) return null;

  if (isMemoryExtractionFailure(entry)) {
    return {
      key: 'memory-extract',
      title: '记忆整理偶尔没成功',
      detail: '她会稍后自动重试，不影响正常聊天。',
      category: '记忆与回忆',
      tone: 'notice',
      suggestion: '无需操作，稍后会自动重试。',
      retryable: false,
    };
  }

  const error = isErrorLevel(entry);
  const tone: 'notice' | 'action' = error ? 'action' : 'notice';
  const category = categoryOf(entry);
  return {
    key: `unknown:${tone}:${category}`,
    title: '后台出现一条异常',
    detail: error
      ? '这条异常可能影响使用，建议先重试；如果反复出现，可以复制信息反馈给我们。'
      : '后台出现了一条提醒，通常不影响正常聊天；可以先刷新看看。',
    category,
    tone,
    suggestion: error ? '先重试一次，仍出现就复制信息反馈。' : '一般不影响使用，可稍后再看。',
    retryable: error,
  };
}

/** 复制诊断信息：人话摘要 + 开发者原始日志（仅反馈排障用）。 */
export function buildDeveloperText(
  entries: LogEntry[],
  issues: DiagnosticsIssue[],
  headline: string,
  checkedAt: string,
): string {
  const lines: string[] = [
    '《唯一的你》运行状态诊断信息',
    `检查时间：${checkedAt || '未知'}`,
    `概况：${headline}`,
  ];
  if (issues.length > 0) {
    lines.push('', '【提醒】');
    for (const issue of issues) {
      lines.push(
        `- ${issue.title}（${issue.category}，出现 ${issue.count} 次，最近 ${issue.latestTime || '未知'}）`,
      );
    }
  }
  lines.push('', `【开发者日志】共 ${entries.length} 条（最新在前）`);
  for (const entry of entries) {
    const level = String(entry.level || 'info').toUpperCase();
    const time = friendlyLogTime(entry.time) || String(entry.time || '').trim() || '-';
    const module = entry.module ? ` [${entry.module}]` : '';
    lines.push(`${time} ${level}${module} ${msgOf(entry)}`);
  }
  return lines.join('\n');
}

/**
 * 日志 → 用户可读概况。
 * 默认界面只应消费 headline / issues / occurrenceCount；developer* 仅在
 * 「开发者详情」展开或用户点「复制诊断信息」时使用。
 */
export function analyzeDiagnostics(logs: LogEntry[], checkedAt = ''): DiagnosticsSummary {
  const source = Array.isArray(logs) ? logs : [];
  const map = new Map<string, Accumulator>();
  source.forEach((entry, index) => {
    const issue = classifyIssue(entry);
    if (issue) addIssue(map, index, entry, issue);
  });

  const issues = [...map.values()]
    .sort((a, b) => b.latestIndex - a.latestIndex)
    .map<DiagnosticsIssue>((acc) => ({
      ...acc.issue,
      count: acc.count,
      latestTime: acc.latestTime,
    }));

  const occurrenceCount = issues.reduce((sum, issue) => sum + issue.count, 0);
  const hasAction = issues.some((issue) => issue.tone === 'action');
  const tone: DiagnosticsTone = hasAction ? 'action' : issues.length > 0 ? 'notice' : 'ok';
  const headline = hasAction
    ? '需要处理'
    : issues.length > 0
      ? `有 ${occurrenceCount} 条提醒`
      : '一切正常';

  const developerEntries = source
    .map((entry, index) => ({ entry, index }))
    .reverse()
    .map(({ entry }) => entry);
  const developerText = buildDeveloperText(developerEntries, issues, headline, checkedAt);

  return {
    tone,
    headline,
    issues,
    occurrenceCount,
    developerEntries,
    developerText,
  };
}