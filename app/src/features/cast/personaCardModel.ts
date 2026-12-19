/**
 * 人设卡（结构化卡面）表单纯模型（1.8.0，P1-3）。
 *
 * 导线口径以 BFF 真实回包为准（routes_characters.py:1057-1072）：
 * - GET 回包是扁平结构；PUT 提交是 CharaCardV2 嵌套 `{ spec, spec_version, data }`。
 * - personality 后端可能是 str 或 dict；表单折叠成文本，写回时落字符串。
 * - 只映射 GET 实际返回的字段；GET 不返回的槽位（system_prompt 等）不写死提交。
 * 不引 React / RN，便于单测直接调用。
 */

import type { PersonaCardPayload, PersonaCardSubmit } from '../../api/characterApi';
import { cleanList, personalityDictToText } from './personaModel';

/** 人设卡表单状态（受控表单的本地副本）。 */
export interface PersonaCardForm {
  name: string;
  description: string;
  personality: string;
  scenario: string;
  first_mes: string;
  mes_example: string;
  creator_notes: string;
  tags: string[];
}

export function emptyPersonaCardForm(): PersonaCardForm {
  return {
    name: '',
    description: '',
    personality: '',
    scenario: '',
    first_mes: '',
    mes_example: '',
    creator_notes: '',
    tags: [],
  };
}

/** 服务端卡面 → 表单状态；缺字段留空，不编造。 */
export function personaCardFormFromCard(
  raw: PersonaCardPayload | null | undefined,
): PersonaCardForm {
  if (!raw) return emptyPersonaCardForm();
  return {
    name: String(raw.name ?? ''),
    description: String(raw.description ?? ''),
    personality: personalityDictToText(raw.personality),
    scenario: String(raw.scenario ?? ''),
    first_mes: String(raw.first_mes ?? ''),
    mes_example: String(raw.mes_example ?? ''),
    creator_notes: String(raw.creator_notes ?? ''),
    tags: Array.isArray(raw.tags) ? raw.tags.map(String) : [],
  };
}

/** 表单 → PUT 提交体（CharaCardV2 嵌套结构；spec / spec_version 沿用回包，缺省 v2）。 */
export function personaCardSubmitFromForm(
  form: PersonaCardForm,
  original: PersonaCardPayload | null | undefined,
): PersonaCardSubmit {
  return {
    spec: String(original?.spec ?? 'chara_card_v2'),
    spec_version: String(original?.spec_version ?? '2.0'),
    data: {
      name: form.name.trim(),
      description: form.description.trim(),
      personality: form.personality.trim(),
      scenario: form.scenario.trim(),
      first_mes: form.first_mes.trim(),
      mes_example: form.mes_example.trim(),
      creator_notes: form.creator_notes.trim(),
      tags: cleanList(form.tags),
    },
  };
}

/** 标签列表键名（表单内口径，当前只有 tags）。 */
export type PersonaCardListKey = 'tags';

/** 追加一条空列表项。 */
export function addListItem(form: PersonaCardForm, key: PersonaCardListKey): PersonaCardForm {
  return { ...form, [key]: [...form[key], ''] };
}

/** 改某一条列表项的文本。 */
export function updateListItem(
  form: PersonaCardForm,
  key: PersonaCardListKey,
  index: number,
  text: string,
): PersonaCardForm {
  const next = [...form[key]];
  next[index] = text;
  return { ...form, [key]: next };
}

/** 删除某一条列表项。 */
export function removeListItem(
  form: PersonaCardForm,
  key: PersonaCardListKey,
  index: number,
): PersonaCardForm {
  return { ...form, [key]: form[key].filter((_, i) => i !== index) };
}

/** 脏值检测：与回读的原始卡面逐项比对（性格按折叠文本比）。 */
export function isPersonaCardDirty(
  form: PersonaCardForm,
  original: PersonaCardPayload | null | undefined,
): boolean {
  const orig = personaCardFormFromCard(original);
  return (
    form.name.trim() !== orig.name ||
    form.description.trim() !== orig.description ||
    form.personality.trim() !== orig.personality ||
    form.scenario.trim() !== orig.scenario ||
    form.first_mes.trim() !== orig.first_mes ||
    form.mes_example.trim() !== orig.mes_example ||
    form.creator_notes.trim() !== orig.creator_notes ||
    cleanList(form.tags).join('|') !== orig.tags.join('|')
  );
}
