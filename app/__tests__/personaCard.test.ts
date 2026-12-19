/**
 * 1.8.0 人设卡（结构化卡面）接口封装 + 表单纯模型测试（P1-3）。
 * 页面编排见 features/cast/ProfileScreen.tsx、PersonaCardFields.tsx；
 * 后端 schema 依据 routes_characters.py:1057-1132、shisi/character/models.py:38-63。
 */

import { getPersonaCard, putPersonaCard } from '../src/api/characterApi';
import { request } from '../src/api/client';
import {
  emptyPersonaCardForm,
  isPersonaCardDirty,
  personaCardFormFromCard,
  personaCardSubmitFromForm,
} from '../src/features/cast/personaCardModel';

jest.mock('../src/api/client', () => ({ request: jest.fn() }));

const mockedRequest = jest.mocked(request);
beforeEach(() => mockedRequest.mockReset());

describe('人设卡接口封装', () => {
  it('GET /characters/{cid}/persona-card 路径正确', async () => {
    mockedRequest.mockResolvedValueOnce({ name: '小满' });
    await getPersonaCard('cid-1');
    expect(mockedRequest).toHaveBeenCalledWith('/api/app/v1/characters/cid-1/persona-card');
  });

  it('PUT 方法 + body 为 {card: {spec, spec_version, data}} 嵌套结构', async () => {
    mockedRequest.mockResolvedValueOnce({ status: 'updated', character_id: 'cid-1' });
    const card = {
      spec: 'chara_card_v2',
      spec_version: '2.0',
      data: {
        name: '小满',
        description: '慢热',
        personality: '体贴',
        scenario: '校园',
        first_mes: '在吗',
        mes_example: '早',
        creator_notes: '备注',
        tags: ['温柔'],
      },
    };
    await putPersonaCard('cid-1', card);
    expect(mockedRequest).toHaveBeenCalledWith('/api/app/v1/characters/cid-1/persona-card', {
      method: 'PUT',
      body: { card },
    });
  });
});

describe('人设卡模型：回包 → 表单', () => {
  it('null 回包得到空表单，缺字段不编造', () => {
    expect(personaCardFormFromCard(null)).toEqual(emptyPersonaCardForm());
    expect(personaCardFormFromCard({})).toEqual(emptyPersonaCardForm());
  });

  it('dict 性格折叠成文本；tags / 各文本字段映射', () => {
    const form = personaCardFormFromCard({
      name: '小满',
      description: '慢热',
      personality: { 性格: '体贴' },
      scenario: '校园',
      first_mes: '在吗',
      mes_example: '早',
      creator_notes: '备注',
      tags: ['温柔', '独立'],
      spec: 'chara_card_v2',
      spec_version: '2.0',
    });
    expect(form).toMatchObject({
      name: '小满',
      description: '慢热',
      personality: '体贴',
      scenario: '校园',
      first_mes: '在吗',
      mes_example: '早',
      creator_notes: '备注',
      tags: ['温柔', '独立'],
    });
  });
});

describe('人设卡模型：表单 → 提交体', () => {
  it('trim 文本、tags 去重；spec/spec_version 沿用回包，缺省 v2', () => {
    const form = personaCardFormFromCard({
      name: ' 小满 ',
      description: ' 慢热 ',
      personality: ' 体贴 ',
      tags: ['温柔', '', '温柔'],
    });
    const submit = personaCardSubmitFromForm(form, null);
    expect(submit.spec).toBe('chara_card_v2');
    expect(submit.spec_version).toBe('2.0');
    expect(submit.data).toMatchObject({
      name: '小满',
      description: '慢热',
      personality: '体贴',
      tags: ['温柔'],
    });
  });

  it('原始回包带 spec/spec_version 时原样沿用', () => {
    const submit = personaCardSubmitFromForm(emptyPersonaCardForm(), {
      spec: 'chara_card_v3',
      spec_version: '3.0',
    });
    expect(submit.spec).toBe('chara_card_v3');
    expect(submit.spec_version).toBe('3.0');
  });
});

describe('脏值检测', () => {
  it('未改不脏；改描述 / 标签后判脏', () => {
    const original = { name: '小满', description: '慢热', tags: ['温柔'] };
    const form = personaCardFormFromCard(original);
    expect(isPersonaCardDirty(form, original)).toBe(false);
    expect(isPersonaCardDirty({ ...form, description: '很黏人' }, original)).toBe(true);
    expect(isPersonaCardDirty({ ...form, tags: ['温柔', '独立'] }, original)).toBe(true);
  });
});
