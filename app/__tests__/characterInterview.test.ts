/**
 * 引路人对话访谈模型单测：草稿合并、两种草稿互转、轮次/历史装配。
 * 页面编排见 features/character/InterviewChat.tsx。
 */

import {
  characterDraftFromInterview,
  EMPTY_INTERVIEW_DRAFT,
  historyFromMessages,
  interviewDraftFromClone,
  mergeInterviewDraft,
  turnsFromMessages,
  type InterviewMessage,
} from '../src/features/character/interviewModel';

const msg = (role: InterviewMessage['role'], text: string): InterviewMessage => ({
  id: `${role}-${text}`,
  role,
  text,
  ts: 1,
});

describe('轮次装配', () => {
  it('保留 guide / user 完整历史（含首条 guide），system 不发给服务端', () => {
    const messages = [msg('guide', '聊一聊你心中的角色'), msg('user', '恋人'), msg('system', '出错了')];
    const turns = turnsFromMessages(messages);
    expect(turns).toEqual([
      { role: 'guide', text: '聊一聊你心中的角色' },
      { role: 'user', text: '恋人' },
    ]);
  });

  it('历史映射：guide 对映 her，user 保持 user', () => {
    const messages = [msg('guide', '开场'), msg('user', '她说短句')];
    expect(historyFromMessages(messages)).toEqual([
      { role: 'her', text: '开场' },
      { role: 'user', text: '她说短句' },
    ]);
  });
});

describe('草稿互转', () => {
  it('访谈草稿 → 落库 CharacterDraft：口头禅对应 anchors，描述兜底性格', () => {
    const draft = characterDraftFromInterview({
      ...EMPTY_INTERVIEW_DRAFT,
      name: '阿晚',
      relationship: '恋人',
      personality: '慢热体贴',
      speaking_style: '句子短',
      catchphrases: ['别熬夜'],
      boundaries: ['不聊工作'],
    });
    expect(draft).toMatchObject({
      name: '阿晚',
      relationship: '恋人',
      personality: '慢热体贴',
      description: '慢热体贴',
      speaking_style: '句子短',
      anchors: ['别熬夜'],
      source: 'ai-chat',
    });
  });

  it('复刻 CharacterDraft → 访谈草稿：anchors 归入 catchphrases', () => {
    const interview = interviewDraftFromClone({
      name: '她',
      description: '从记录复刻',
      relationship: '',
      personality: '',
      speaking_style: '平均每句 12 字',
      anchors: ['晚安'],
      example_dialogues: ['早点睡'],
      source: 'wechat-clone',
      avatar_url: '',
    });
    expect(interview.catchphrases).toEqual(['晚安']);
    expect(interview.speaking_style).toBe('平均每句 12 字');
  });

  it('合并草稿：文本字段覆盖，列表去重合并', () => {
    const merged = mergeInterviewDraft(
      { ...EMPTY_INTERVIEW_DRAFT, name: '阿晚', catchphrases: ['晚安'] },
      { personality: '体贴', catchphrases: ['晚安', '别熬夜'] },
    );
    expect(merged.name).toBe('阿晚');
    expect(merged.personality).toBe('体贴');
    expect(merged.catchphrases).toEqual(['晚安', '别熬夜']);
  });
});
