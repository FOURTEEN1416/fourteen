/**
 * 1.8.0 人设 / 音色 / 资产表单模型单测（P0-3 / P1-1 / P1-9）。
 * 页面编排见 features/cast/ProfileScreen.tsx、PersonaFields.tsx、VoicePicker.tsx、AssetsScreen.tsx。
 */

import {
  addListItem,
  boundVoiceId,
  canSubmitCorpus,
  cleanList,
  conversationsToBody,
  exportDisabled,
  isPersonaDirty,
  isVoiceBound,
  pairConversations,
  personaFormFromPersona,
  personaPayloadFromForm,
  personalityDictToText,
  removeListItem,
  textToPersonalityDict,
  updateListItem,
  type PairableMessage,
  type PersonaFormState,
} from '../src/features/cast/personaModel';

const basePersona = {
  name: '测试小满',
  description: '她是个慢热的女生',
  personality: { 性格: '体贴、独立' },
  system_prompt: '',
  anchors: ['别熬夜', '早点睡'],
  example_dialogs: ['今天过得怎么样'],
  speaking_style: {},
};

describe('人设表单：回读与脏值检测', () => {
  it('服务端人设 → 表单状态；缺字段留空不编造', () => {
    const form = personaFormFromPersona(null);
    expect(form).toEqual({
      description: '',
      personality: '',
      system_prompt: '',
      anchors: [],
      exampleDialogues: [],
    });

    const hydrated = personaFormFromPersona(basePersona);
    expect(hydrated.personality).toBe('体贴、独立');
    expect(hydrated.anchors).toEqual(['别熬夜', '早点睡']);
    expect(hydrated.exampleDialogues).toEqual(['今天过得怎么样']);
  });

  it('未改动时不脏；改动性格后判脏', () => {
    const form = personaFormFromPersona(basePersona);
    expect(isPersonaDirty(form, basePersona)).toBe(false);

    const dirtyForm: PersonaFormState = { ...form, personality: '更黏人' };
    expect(isPersonaDirty(dirtyForm, basePersona)).toBe(true);
  });
});

describe('性格字典 ↔ 表单文本', () => {
  it('字典折叠：优先「性格」键；权重键拼 `键: 值`；字符串直通', () => {
    expect(personalityDictToText({ 性格: '温柔' })).toBe('温柔');
    expect(personalityDictToText({ 温柔: 0.8, 慢热: 0.6 })).toBe('温柔、慢热');
    expect(personalityDictToText('直接给的字符串')).toBe('直接给的字符串');
    expect(personalityDictToText(null)).toBe('');
  });

  it('文本写回字典：空文本不落键', () => {
    expect(textToPersonalityDict('体贴')).toEqual({ 性格: '体贴' });
    expect(textToPersonalityDict('   ')).toEqual({});
  });
});

describe('人设表单：提交载荷清洗', () => {
  it('trim 文本、去空项、锚点 / 示例对话去重；性格落字典', () => {
    const form: PersonaFormState = {
      description: '  一句话描述  ',
      personality: '  体贴  ',
      system_prompt: '  补充设定  ',
      anchors: ['别熬夜', '', '别熬夜', '  早点睡  '],
      exampleDialogues: ['', '今天过得怎么样', '今天过得怎么样'],
    };
    const payload = personaPayloadFromForm(form);
    expect(payload).toEqual({
      description: '一句话描述',
      personality: { 性格: '体贴' },
      system_prompt: '补充设定',
      anchors: ['别熬夜', '早点睡'],
      example_dialogs: ['今天过得怎么样'],
    });
  });

  it('cleanList：保序、去空、去重', () => {
    expect(cleanList(['a', '', 'a', ' b ', 'c'])).toEqual(['a', 'b', 'c']);
  });
});

describe('锚点 / 示例对话增删', () => {
  it('追加一条空列表项；改文本；按索引删除', () => {
    let form: PersonaFormState = personaFormFromPersona(basePersona);

    form = addListItem(form, 'anchors');
    expect(form.anchors).toHaveLength(3);
    expect(form.anchors[2]).toBe('');

    form = updateListItem(form, 'anchors', 2, '多喝热水');
    expect(form.anchors).toEqual(['别熬夜', '早点睡', '多喝热水']);

    form = removeListItem(form, 'anchors', 0);
    expect(form.anchors).toEqual(['早点睡', '多喝热水']);
  });

  it('示例对话列表同样支持增删', () => {
    let form: PersonaFormState = personaFormFromPersona(basePersona);
    form = addListItem(form, 'exampleDialogues');
    form = updateListItem(form, 'exampleDialogues', 1, '记得吃饭');
    expect(form.exampleDialogues).toEqual(['今天过得怎么样', '记得吃饭']);
    form = removeListItem(form, 'exampleDialogues', 1);
    expect(form.exampleDialogues).toEqual(['今天过得怎么样']);
  });
});

describe('音色绑定状态标记', () => {
  it('boundVoiceId：无绑定 / 空串 / 后端缺省一律 null', () => {
    expect(boundVoiceId(null)).toBeNull();
    expect(boundVoiceId(undefined)).toBeNull();
    expect(boundVoiceId({ voice_id: null })).toBeNull();
    expect(boundVoiceId({ voice_id: '' })).toBeNull();
    expect(boundVoiceId({ voice_id: 'voice-1' })).toBe('voice-1');
  });

  it('isVoiceBound：仅当前绑定音色命中标记', () => {
    const binding = { voice_id: 'voice-1', voice_name: '温柔女声' };
    expect(isVoiceBound(binding, 'voice-1')).toBe(true);
    expect(isVoiceBound(binding, 'voice-2')).toBe(false);
    expect(isVoiceBound(null, 'voice-1')).toBe(false);
  });
});

describe('导出按钮禁用条件', () => {
  it('仅导出进行中禁用；空闲态保持可点', () => {
    expect(exportDisabled(true)).toBe(true);
    expect(exportDisabled(false)).toBe(false);
  });
});

describe('克隆 / 数据集语料配对', () => {
  const msg = (
    senderKind: string,
    text: string,
    ts: number,
    recalledAt?: number,
  ): PairableMessage => ({ senderKind, text, ts, recalledAt });

  it('相邻配对：用户一句配她的下一句回复', () => {
    const messages: PairableMessage[] = [
      msg('user', '在吗', 1),
      msg('character', '在呀', 2),
      msg('user', '吃了吗', 3),
      msg('character', '吃过啦', 4),
    ];
    expect(pairConversations(messages)).toEqual([
      { user: '在吗', reply: '在呀', timestamp: '1' },
      { user: '吃了吗', reply: '吃过啦', timestamp: '3' },
    ]);
  });

  it('连续多条用户消息：只保留最后一条，前面缺回复的丢弃', () => {
    const messages: PairableMessage[] = [
      msg('user', '第一条', 1),
      msg('user', '第二条', 2),
      msg('character', '回第二条', 3),
    ];
    expect(pairConversations(messages)).toEqual([
      { user: '第二条', reply: '回第二条', timestamp: '2' },
    ]);
  });

  it('没有对应用户消息的她的回复：丢弃', () => {
    const messages: PairableMessage[] = [
      msg('character', '主动搭话', 1),
      msg('user', '你好', 2),
      msg('character', '你好呀', 3),
    ];
    expect(pairConversations(messages)).toEqual([
      { user: '你好', reply: '你好呀', timestamp: '2' },
    ]);
  });

  it('撤回 / 空文本 / 系统消息：跳过', () => {
    const messages: PairableMessage[] = [
      msg('system', '系统事件', 1),
      msg('user', '', 2),
      msg('user', '撤回了', 3, 10),
      msg('user', '在吗', 4),
      msg('character', '在呀', 5),
    ];
    expect(pairConversations(messages)).toEqual([
      { user: '在吗', reply: '在呀', timestamp: '4' },
    ]);
  });

  it('按时间升序配对；乱序输入也能正确成轮', () => {
    const messages: PairableMessage[] = [
      msg('character', '在呀', 2),
      msg('user', '在吗', 1),
    ];
    expect(pairConversations(messages)).toEqual([
      { user: '在吗', reply: '在呀', timestamp: '1' },
    ]);
  });

  it('上限截断：只保留最近 maxTurns 轮', () => {
    const messages: PairableMessage[] = [];
    for (let i = 1; i <= 10; i += 1) {
      messages.push(msg('user', `问${i}`, i * 2 - 1));
      messages.push(msg('character', `答${i}`, i * 2));
    }
    const pairs = pairConversations(messages, 4);
    expect(pairs).toHaveLength(4);
    expect(pairs[0].user).toBe('问7');
    expect(pairs[3].reply).toBe('答10');
  });

  it('canSubmitCorpus：空 / 半句语料禁用，完整一轮可提交', () => {
    expect(canSubmitCorpus([])).toBe(false);
    expect(canSubmitCorpus([{ user: '', reply: '没头没尾', timestamp: '1' }])).toBe(false);
    expect(canSubmitCorpus([{ user: '在吗', reply: '在呀', timestamp: '1' }])).toBe(true);
  });

  it('conversationsToBody：对齐后端 {user, reply, timestamp} 口径', () => {
    const body = conversationsToBody([
      { user: '在吗', reply: '在呀', timestamp: '1' },
      { user: '吃了吗', reply: '吃过啦', timestamp: '3' },
    ]);
    expect(body).toEqual([
      { user: '在吗', reply: '在呀', timestamp: '1' },
      { user: '吃了吗', reply: '吃过啦', timestamp: '3' },
    ]);
  });
});
