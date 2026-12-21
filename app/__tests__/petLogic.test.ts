import {
  DEFAULT_PET_PREFS,
  PET_LINES,
  PET_MOOD_ORDER,
  clampPosition,
  isPetMood,
  nextMood,
  normalizePetPrefs,
  pickLine,
  type PetMood,
} from '../src/features/pet/petLogic';

describe('pet / 状态机 nextMood', () => {
  it('按顺序循环，末尾回到首项', () => {
    let mood: PetMood = 'idle';
    const seen: PetMood[] = [];
    for (let i = 0; i <= PET_MOOD_ORDER.length; i += 1) {
      seen.push(mood);
      mood = nextMood(mood);
    }
    expect(seen).toEqual([...PET_MOOD_ORDER, 'idle']);
  });

  it('非法当前值回到首项', () => {
    expect(nextMood('sleeping')).toBe('chatting');
  });
});

describe('pet / pickLine', () => {
  it('同一种子确定性返回同一句', () => {
    expect(pickLine('reading', 7)).toBe(pickLine('reading', 7));
  });

  it('种子按库长取模循环', () => {
    const lines = PET_LINES.music;
    expect(pickLine('music', lines.length)).toBe(lines[0]);
    expect(pickLine('music', lines.length + 1)).toBe(lines[1]);
  });

  it('非法状态回落 idle 句库；非法种子回落 0', () => {
    expect(pickLine('idle' as PetMood, NaN)).toBe(PET_LINES.idle[0]);
  });
});

describe('pet / clampPosition', () => {
  it('边界内保持原值', () => {
    expect(clampPosition(20, 30, 64, 400, 700)).toEqual({ x: 20, y: 30 });
  });

  it('负数回收到 0，越界收到宽高减主体尺寸', () => {
    expect(clampPosition(-50, -10, 64, 400, 700)).toEqual({ x: 0, y: 0 });
    expect(clampPosition(500, 800, 64, 400, 700)).toEqual({ x: 336, y: 636 });
  });

  it('宽高非法时回落原点', () => {
    expect(clampPosition(30, 40, 64, 0, 0)).toEqual({ x: 0, y: 0 });
  });
});

describe('pet / normalizePetPrefs', () => {
  it('空输入补默认值', () => {
    expect(normalizePetPrefs(undefined)).toEqual(DEFAULT_PET_PREFS);
    expect(normalizePetPrefs(null)).toEqual(DEFAULT_PET_PREFS);
  });

  it('非法状态回落 idle，位置数字兜底 0', () => {
    const prefs = normalizePetPrefs({
      enabled: true,
      mood: 'fly' as PetMood,
      position: { x: NaN, y: 20 },
    });
    expect(prefs.mood).toBe('idle');
    expect(prefs.enabled).toBe(true);
    expect(prefs.position).toEqual({ x: 0, y: 20 });
  });

  it('布尔值严格归一，非 true 视为关', () => {
    const prefs = normalizePetPrefs({ enabled: 1 as unknown as boolean, minimized: 'yes' as unknown as boolean });
    expect(prefs.enabled).toBe(true);
    expect(prefs.minimized).toBe(false);
  });

  it('isPetMood 校验合法状态', () => {
    expect(isPetMood('reading')).toBe(true);
    expect(isPetMood('nope')).toBe(false);
    expect(isPetMood(3)).toBe(false);
  });
});
