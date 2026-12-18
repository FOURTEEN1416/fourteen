/**
 * 洞察 / 知识角色 / 记忆清空门槛 纯模型测试（1.8.0）。
 *
 * 覆盖：趋势数据归一化（脏值丢弃、区间钳制、同日平均、排序）、
 * 知识角色清单去空去重、记忆按角色清空的确认门槛与文案区分。
 */

import {
  memoryClearGate,
  normalizeTrend,
  resolveKnowledgeCharacters,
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
