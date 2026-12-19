/**
 * 洞察 / 知识角色 / 记忆清空门槛 纯模型测试（1.8.0）。
 *
 * 覆盖：趋势数据归一化（脏值丢弃、区间钳制、同日平均、排序）、
 * 知识角色清单去空去重、记忆按角色清空的确认门槛与文案区分。
 */

import {
  adaptAchievements,
  adaptDiary,
  adaptEmotionTrend,
  adaptPsychSnapshot,
  memoryClearGate,
  memoryForwardKind,
  normalizeTrend,
  resolveKnowledgeCharacters,
  toEpochSeconds,
} from '../src/features/me/insightModel';

describe('情绪趋势归一化', () => {
  it('丢掉缺 day / 非数值的脏点', () => {
    const out = normalizeTrend([
      { day: '2026-12-17', value: 20 },
      { day: '', value: 30 },
      { day: '2026-12-18', value: NaN },
      { day: '2026-12-19' },
    ]);
    expect(out.map((p) => p.day)).toEqual(['2026-12-17']);
  });

  it('数值钳制到 -100..100，同日多点取平均并按天排序', () => {
    const out = normalizeTrend([
      { day: '2026-12-18', value: 150, energy: 80 },
      { day: '2026-12-17', value: -40 },
      { day: '2026-12-18', value: -20, energy: 60 },
      { day: '2026-12-19', value: -200 },
    ]);
    expect(out.map((p) => p.day)).toEqual(['2026-12-17', '2026-12-18', '2026-12-19']);
    // 150 钳到 100，与 -20 平均 → 40
    expect(out[1].value).toBe(40);
    // energy 平均 (80+60)/2 = 70
    expect(out[1].energy).toBe(70);
    // -200 钳到 -100
    expect(out[2].value).toBe(-100);
    // -40 原样保留
    expect(out[0].value).toBe(-40);
  });

  it('label 缺省回退 day', () => {
    const out = normalizeTrend([{ day: '2026-12-18', value: 10 }]);
    expect(out[0].label).toBe('2026-12-18');
  });
});

describe('知识角色清单', () => {
  it('去空 id、按 id 去重，名字回退 id', () => {
    const out = resolveKnowledgeCharacters([
      { id: 'c1', name: '阿橙' },
      { id: '', name: '空' },
      { id: 'c1', name: '重复' },
      { id: 'c2', name: '  ' },
    ]);
    expect(out).toEqual([
      { id: 'c1', name: '阿橙' },
      { id: 'c2', name: 'c2' },
    ]);
  });
});

describe('记忆清空门槛', () => {
  it('未选角色：全清空文案，二次确认前 allowed=false', () => {
    const gate = memoryClearGate({ confirmed: false });
    expect(gate.scope).toBe('all');
    expect(gate.requireSecondConfirm).toBe(true);
    expect(gate.allowed).toBe(false);
    expect(gate.message).toContain('全部删掉');
  });

  it('选定角色：只清该角色，文案与全清空明确区分', () => {
    const gate = memoryClearGate({ characterId: 'c1', characterName: '阿橙', confirmed: false });
    expect(gate.scope).toBe('character');
    expect(gate.title).toBe('清空与阿橙有关的记忆');
    expect(gate.message).toContain('其他角色的内容不受影响');
    expect(gate.message).not.toContain('全部删掉');
    expect(gate.allowed).toBe(false);
  });

  it('二次确认后 allowed=true', () => {
    const gate = memoryClearGate({ characterId: 'c1', confirmed: true });
    expect(gate.allowed).toBe(true);
  });
});

// ── 后端响应适配（2026-12-19 复审 P0 修复）──────────────────────────

describe('后端洞察响应适配（items 信封 → App 视图模型）', () => {
  it('情绪趋势：items.date→day、score(0..1)→value(0..100)、days 透传', () => {
    const out = adaptEmotionTrend({
      days: 7,
      items: [
        { date: '2026-12-17', score: 0.3, label: '平静' },
        { date: '2026-12-18', score: 0.9, label: '开心' },
        { date: '2026-12-19', score: null, label: '缺分值' },
      ],
    });
    expect(out.days).toBe(7);
    expect(out.trend.map((p) => p.day)).toEqual(['2026-12-17', '2026-12-18']);
    expect(out.trend[0]).toMatchObject({ day: '2026-12-17', label: '平静', value: 30 });
    expect(out.trend[1]).toMatchObject({ day: '2026-12-18', label: '开心', value: 90 });
  });

  it('情绪趋势：空响应/缺 items → 空趋势不崩', () => {
    expect(adaptEmotionTrend(null)).toEqual({ trend: [], days: 0 });
    expect(adaptEmotionTrend({})).toEqual({ trend: [], days: 0 });
  });

  it('成就：achievement_id→id、name→title、target→threshold，ISO 解锁时间→纪元秒', () => {
    const out = adaptAchievements({
      items: [
        {
          achievement_id: 'first_chat',
          name: '初次相遇',
          description: '聊了第一句',
          target: 1,
          progress: 1,
          unlocked: true,
          unlocked_at: '2026-12-18T10:00:00+00:00',
        },
        {
          achievement_id: 'chat_100',
          name: '百句',
          description: '累计一百句',
          target: 100,
          progress: 40,
          unlocked: false,
          unlocked_at: null,
        },
        { achievement_id: '', name: '脏数据' },
      ],
    });
    expect(out).toHaveLength(2);
    expect(out[0]).toMatchObject({
      id: 'first_chat',
      title: '初次相遇',
      description: '聊了第一句',
      threshold: 1,
      progress: 1,
    });
    expect(out[0].unlocked_at).toBe(Date.parse('2026-12-18T10:00:00+00:00') / 1000);
    expect(out[1].unlocked_at).toBe(0);
    expect(out[1]).toMatchObject({ id: 'chat_100', title: '百句', threshold: 100, progress: 40 });
  });

  it('日记：items.date→day、summary→content、next_cursor→cursor', () => {
    const out = adaptDiary({
      items: [
        { id: 'a1', date: '2026-12-18', character_id: 'shisi', summary: '今天一起去散步。' },
        { id: 'a2', date: '2026-12-17', character_id: 'shisi', summary: '聊了很久。' },
      ],
      next_cursor: '2026-12-17',
    });
    expect(out.cursor).toBe('2026-12-17');
    expect(out.entries).toHaveLength(2);
    expect(out.entries[0]).toMatchObject({
      id: 'a1',
      day: '2026-12-18',
      content: '今天一起去散步。',
      title: '',
    });
    expect(out.entries[0].ts).toBe(Math.floor(new Date(2026, 11, 18).getTime() / 1000));
    expect(adaptDiary(null)).toEqual({ entries: [], cursor: null });
  });

  it('心理快照：ocean→traits（*100），缺 ocean / unavailable → null', () => {
    const snap = adaptPsychSnapshot({
      status: 'stable',
      stability: 0.82,
      snapshots: 12,
      ocean: { openness: 0.64, conscientiousness: 0.5, extraversion: 0.3, agreeableness: 0.7, neuroticism: 0.4 },
      last_updated: 1797600000,
    });
    expect(snap).not.toBeNull();
    expect(snap?.traits.map((t) => t.key)).toEqual([
      'openness',
      'conscientiousness',
      'extraversion',
      'agreeableness',
      'neuroticism',
    ]);
    expect(snap?.traits[0]).toEqual({ key: 'openness', label: '开放', value: 64 });
    expect(snap?.summary).toContain('稳定度 82%');
    expect(snap?.summary).toContain('12 次观察');
    expect(snap?.updated_at).toBe(1797600000);
    expect(adaptPsychSnapshot({ status: 'unavailable', scope: '', snapshots: 0 })).toBeNull();
    expect(adaptPsychSnapshot({ status: 'insufficient_data' })).toBeNull();
  });

  it('toEpochSeconds：秒 / 毫秒 / ISO 字符串 / 非法值', () => {
    expect(toEpochSeconds(1797600000)).toBe(1797600000);
    expect(toEpochSeconds(1797600000000)).toBe(1797600000);
    expect(toEpochSeconds('2026-12-18T00:00:00+00:00')).toBe(Date.parse('2026-12-18T00:00:00+00:00') / 1000);
    expect(toEpochSeconds(null)).toBe(0);
    expect(toEpochSeconds('not-a-date')).toBe(0);
  });
});

describe('记忆转发 target_kind 口径', () => {
  it('屏上「角色」映射为后端 chat，群保持 group', () => {
    expect(memoryForwardKind('character')).toBe('chat');
    expect(memoryForwardKind('group')).toBe('group');
  });
});
