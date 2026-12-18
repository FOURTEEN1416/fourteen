/**
 * 人设表单纯模型（1.8.0）：表单状态、脏值检测、列表增删、音色绑定标记、导出禁用条件。
 * 不引 React / RN，便于单测直接调用。
 *
 * 导线口径（以 BFF 真实响应为准）：
 * - personality 是字典；表单折叠成文本，写回时按创建链路口径写 `{ 性格: 文本 }`。
 * - 示例对话导线键为 `example_dialogs`；表单内键为 `exampleDialogues`。
 */

import type {
  PersonaPatchBody,
  PersonaPayload,
  VoiceBinding,
} from '../../api/characterApi';

/** 人设表单状态（受控表单的本地副本）。 */
export interface PersonaFormState {
  description: string;
  personality: string;
  system_prompt: string;
  anchors: string[];
  exampleDialogues: string[];
}

/** 列表字段键名（表单内口径）。 */
export type PersonaListKey = 'anchors' | 'exampleDialogues';

export function emptyPersonaForm(): PersonaFormState {
  return {
    description: '',
    personality: '',
    system_prompt: '',
    anchors: [],
    exampleDialogues: [],
  };
}

/** 字典 → 表单文本：优先「性格」键；否则 `键: 值` 顿号拼接；数组 / 标量直接转文本。 */
export function personalityDictToText(p: unknown): string {
  if (p == null) return '';
  if (typeof p === 'string') return p.trim();
  if (Array.isArray(p)) return p.map(String).join('、');
  if (typeof p === 'object') {
    const entries = Object.entries(p as Record<string, unknown>);
    if (entries.length === 0) return '';
    const preferred = entries.find(([k]) => k === '性格');
    if (preferred) return String(preferred[1] ?? '');
    return entries
      .map(([k, v]) => (typeof v === 'number' ? k : `${k}: ${String(v ?? '')}`))
      .join('、');
  }
  return String(p);
}

/** 表单文本 → 字典（空文本不落键，避免覆盖原值）。 */
export function textToPersonalityDict(text: string): Record<string, string> {
  const trimmed = text.trim();
  return trimmed ? { 性格: trimmed } : {};
}

/** 服务端人设 → 表单状态；缺字段留空，不编造。 */
export function personaFormFromPersona(
  persona: Partial<PersonaPayload> | null | undefined,
): PersonaFormState {
  const base = emptyPersonaForm();
  if (!persona) return base;
  return {
    description: String(persona.description ?? ''),
    personality: personalityDictToText(persona.personality),
    system_prompt: String(persona.system_prompt ?? ''),
    anchors: Array.isArray(persona.anchors) ? persona.anchors.map(String) : [],
    exampleDialogues: Array.isArray(persona.example_dialogs)
      ? persona.example_dialogs.map(String)
      : [],
  };
}

/** 列表清洗：trim、去空、去重，保持顺序。 */
export function cleanList(items: string[]): string[] {
  const seen = new Set<string>();
  const out: string[] = [];
  for (const raw of items) {
    const text = String(raw ?? '').trim();
    if (!text || seen.has(text)) continue;
    seen.add(text);
    out.push(text);
  }
  return out;
}

/** 表单 → 提交载荷（提交前统一清洗，不把空字符串 / 重复项发给后端）。 */
export function personaPayloadFromForm(form: PersonaFormState): PersonaPatchBody {
  return {
    description: form.description.trim(),
    personality: textToPersonalityDict(form.personality),
    system_prompt: form.system_prompt.trim(),
    anchors: cleanList(form.anchors),
    example_dialogs: cleanList(form.exampleDialogues),
  };
}

/** 脏值检测：与回读的原始人设逐项比对（性格按折叠文本比）。 */
export function isPersonaDirty(form: PersonaFormState, original: PersonaPayload): boolean {
  const payload = personaPayloadFromForm(form);
  return (
    payload.description !== String(original.description ?? '') ||
    personalityDictToText(original.personality) !== form.personality.trim() ||
    payload.system_prompt !== String(original.system_prompt ?? '') ||
    (payload.anchors ?? []).join('|') !== (original.anchors ?? []).join('|') ||
    (payload.example_dialogs ?? []).join('|') !== (original.example_dialogs ?? []).join('|')
  );
}

/** 追加一条空列表项（锚点 / 示例对话共用）。 */
export function addListItem(form: PersonaFormState, key: PersonaListKey): PersonaFormState {
  return { ...form, [key]: [...form[key], ''] };
}

/** 改某一条列表项的文本。 */
export function updateListItem(
  form: PersonaFormState,
  key: PersonaListKey,
  index: number,
  text: string,
): PersonaFormState {
  const next = [...form[key]];
  next[index] = text;
  return { ...form, [key]: next };
}

/** 删除某一条列表项。 */
export function removeListItem(
  form: PersonaFormState,
  key: PersonaListKey,
  index: number,
): PersonaFormState {
  return { ...form, [key]: form[key].filter((_, i) => i !== index) };
}

// ── 音色绑定标记 ────────────────────────────────────────

/** 当前绑定音色 id；无绑定 / 后端缺省 / `bound:false` 一律 null。 */
export function boundVoiceId(binding: VoiceBinding | null | undefined): string | null {
  if (!binding || binding.bound === false) return null;
  const id = binding.voice_id;
  return id === undefined || id === null || id === '' ? null : String(id);
}

/** 指定音色是否为当前绑定。 */
export function isVoiceBound(
  binding: VoiceBinding | null | undefined,
  voiceId: string,
): boolean {
  return boundVoiceId(binding) === voiceId;
}

// ── 导出按钮禁用条件 ───────────────────────────────────

/**
 * 导出按钮禁用：仅在导出进行中禁用；初始态与失败态保持可点，允许重试。
 * 成功导出后按钮同样恢复可用，允许再次导出。
 */
export function exportDisabled(exporting: boolean): boolean {
  return exporting;
}

// ── 克隆 / 数据集语料配对 ────────────────────────────────

/** 参与配对的消息（来自 thread 历史的裁剪视图）。 */
export interface PairableMessage {
  senderKind: string;
  text: string;
  ts: number;
  recalledAt?: number;
}

/** 配对完成的一轮对话：用户一句 + 她的回复一句。 */
export interface ConversationPair {
  user: string;
  reply: string;
  timestamp: string;
}

/**
 * 相邻配对：按时间升序遍历，用户消息挂起，遇到她的回复即配成一轮；
 * - 连续多条用户消息：只保留最后一条（前面缺回复的丢弃）；
 * - 没有对应用户消息的她的回复：丢弃；
 * - 撤回 / 空文本 / 系统消息：跳过；
 * - 超出上限只保留最近 maxTurns 轮。
 */
export function pairConversations(messages: PairableMessage[], maxTurns = 60): ConversationPair[] {
  const ordered = [...messages]
    .filter((m) => m.senderKind !== 'system' && !m.recalledAt && String(m.text ?? '').trim())
    .sort((a, b) => a.ts - b.ts);

  const pairs: ConversationPair[] = [];
  let pendingUser = '';
  let pendingTs = '';

  for (const msg of ordered) {
    const text = String(msg.text).trim();
    if (msg.senderKind === 'user') {
      pendingUser = text;
      pendingTs = String(msg.ts);
    } else if (pendingUser) {
      pairs.push({ user: pendingUser, reply: text, timestamp: pendingTs });
      pendingUser = '';
      pendingTs = '';
    }
  }

  return pairs.slice(-maxTurns);
}

/** 语料是否够提交：至少配成一轮且两句都非空。 */
export function canSubmitCorpus(pairs: ConversationPair[]): boolean {
  return pairs.some((p) => p.user.trim() && p.reply.trim());
}

/** 配对结果 → 克隆 / 数据集请求体（对齐后端 `{user, reply, timestamp}` 口径）。 */
export function conversationsToBody(
  pairs: ConversationPair[],
): Array<Record<string, unknown>> {
  return pairs.map((p) => ({ user: p.user, reply: p.reply, timestamp: p.timestamp }));
}
