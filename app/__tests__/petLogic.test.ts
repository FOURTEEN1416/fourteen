import {
  DEFAULT_PET_PREFS,
  DOUBLE_TAP_MS,
  LONG_PRESS_MS,
  PET_BUBBLE_MAX_WIDTH,
  PET_LINES,
  PET_PARTICLE_COUNT,
  PET_STATE_ORDER,
  nextIdleActionAt,
  pickIdleAction,
  affinityTier,
  clampPosition,
  defaultPosition,
  isLegacyPosition,
  isLongPress,
  isPetState,
  isTap,
  nextState,
  normalizePetPrefs,
  pickLine,
  resolveCharacterKey,
  resolveSpriteState,
  selectStateFromWorld,
  clampPetPosition,
  defaultOverlayPosition,
  PET_OVERLAY_SIZE,
  TAB_BAR_HEIGHT,
  type PetState,
} from '../src/features/pet/petLogic';

describe('pet / nextState', () => {
  it('按顺序循环，末尾回到首项', () => {
    let state: PetState = 'idle';
    const seen: PetState[] = [];
    for (let i = 0; i <= PET_STATE_ORDER.length; i += 1) {
      seen.push(state);
      state = nextState(state);
    }
    expect(seen).toEqual([...PET_STATE_ORDER, 'idle']);
  });

  it('非法当前值回到首项', () => {
    expect(nextState('sleep' as PetState)).toBe('read');
  });
});

describe('pet / pickLine', () => {
  it('同一种子确定性返回同一句', () => {
    expect(pickLine('read', 7)).toBe(pickLine('read', 7));
  });

  it('种子按库长取模循环', () => {
    const lines = PET_LINES.listen;
    expect(pickLine('listen', lines.length)).toBe(lines[0]);
    expect(pickLine('listen', lines.length + 1)).toBe(lines[1]);
  });

  it('高亲密度档位走亲昵池，非法种子回落 0', () => {
    const affectionate = pickLine('happy', 0, 2);
    expect(PET_LINES.happy).not.toContain(affectionate);
    expect(pickLine('idle' as PetState, NaN)).toBe(PET_LINES.idle[0]);
  });
});

describe('pet / resolveCharacterKey', () => {
  it('按 id 别名解析', () => {
    expect(resolveCharacterKey('shisi')).toBe('shisi');
    expect(resolveCharacterKey('alan')).toBe('alan');
    expect(resolveCharacterKey('xiaoman')).toBe('xiaoman');
    expect(resolveCharacterKey('default')).toBe('shisi');
  });

  it('按显示名解析', () => {
    expect(resolveCharacterKey(null, '十四')).toBe('shisi');
    expect(resolveCharacterKey(null, '阿岚')).toBe('alan');
    expect(resolveCharacterKey(null, '小满')).toBe('xiaoman');
    expect(resolveCharacterKey(null, '林挽夏')).toBe('generic');
  });

  it('读不到或未收录回落 generic', () => {
    expect(resolveCharacterKey()).toBe('generic');
    expect(resolveCharacterKey('unknown-id', '陌生角色')).toBe('generic');
  });
});

describe('pet / resolveSpriteState', () => {
  it('可用状态原样返回', () => {
    expect(resolveSpriteState('shisi', 'read')).toBe('read');
  });

  it('缺失 / 非法状态回落 idle', () => {
    expect(resolveSpriteState('generic', 'nope' as PetState)).toBe('idle');
  });
});

describe('pet / selectStateFromWorld', () => {
  it('空入参回落 idle', () => {
    expect(selectStateFromWorld(null)).toBe('idle');
    expect(selectStateFromWorld(undefined)).toBe('idle');
  });

  it('动作 / 地点关键词优先映射', () => {
    expect(selectStateFromWorld({ action: '趴在桌上打瞌睡' })).toBe('sleep');
    expect(selectStateFromWorld({ place: '书房', action: '看书' })).toBe('read');
    expect(selectStateFromWorld({ action: '戴着耳机听歌' })).toBe('listen');
  });

  it('心情 ≥70 开心，精力 ≤25 睡觉，其余待机', () => {
    expect(selectStateFromWorld({ mood: 82 })).toBe('happy');
    expect(selectStateFromWorld({ energy: 18 })).toBe('sleep');
    expect(selectStateFromWorld({ mood: 40, energy: 60 })).toBe('idle');
  });
});

describe('pet / affinityTier', () => {
  it('stage 命中亲密档 / 亲近档，相伴天数兜底', () => {
    expect(affinityTier('lover')).toBe(3);
    expect(affinityTier('close')).toBe(2);
    expect(affinityTier(null, 45)).toBe(2);
    expect(affinityTier('stranger', 3)).toBe(1);
  });
});

describe('pet / clampPosition', () => {
  it('边界内保持原值', () => {
    expect(clampPosition(20, 30, 120, 400, 700, 0)).toEqual({ x: 20, y: 30 });
  });

  it('负数回收到 0，越界收到宽高减主体尺寸', () => {
    expect(clampPosition(-50, -10, 120, 400, 700, 0)).toEqual({ x: 0, y: 0 });
    expect(clampPosition(500, 800, 120, 400, 700, 0)).toEqual({ x: 280, y: 580 });
  });

  it('顶部受 minTop 约束', () => {
    expect(clampPosition(10, 20, 120, 400, 700, 96)).toEqual({ x: 10, y: 96 });
  });

  it('宽高非法时回落安全区原点', () => {
    expect(clampPosition(30, 40, 120, 0, 0, 0)).toEqual({ x: 0, y: 0 });
  });
});

describe('pet / defaultPosition', () => {
  it('落在右下角安全区，不压标题栏与手势条', () => {
    const p = defaultPosition(400, 700, 40, 24, 120);
    expect(p.x).toBe(400 - 120 - 12);
    expect(p.y).toBe(Math.max(40 + 52, 700 - 24 - 120 - 8));
  });
});

describe('pet / isLegacyPosition', () => {
  it('原点或压在标题栏高度的位置判定为旧位置', () => {
    expect(isLegacyPosition({ x: 0, y: 0 }, 96)).toBe(true);
    expect(isLegacyPosition({ x: 30, y: 40 }, 96)).toBe(true);
    expect(isLegacyPosition({ x: 30, y: 120 }, 96)).toBe(false);
  });
});

describe('pet / 手势阈值', () => {
  it('isTap 位移在阈值内', () => {
    expect(isTap(3, -4)).toBe(true);
    expect(isTap(10, 0)).toBe(false);
  });

  it('isLongPress 达到长按时长', () => {
    expect(isLongPress(LONG_PRESS_MS)).toBe(true);
    expect(isLongPress(LONG_PRESS_MS - 1)).toBe(false);
    expect(isLongPress(NaN)).toBe(false);
  });

  it('双击阈值常量可读', () => {
    expect(DOUBLE_TAP_MS).toBeGreaterThan(0);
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
      state: 'fly' as PetState,
      position: { x: NaN, y: 20 },
    });
    expect(prefs.state).toBe('idle');
    expect(prefs.enabled).toBe(true);
    expect(prefs.position).toEqual({ x: 0, y: 20 });
  });

  it('兼容旧 mood 字段与 system_overlay 列名', () => {
    const prefs = normalizePetPrefs({
      mood: 'sleep',
      system_overlay: 1,
    } as Partial<typeof DEFAULT_PET_PREFS>);
    expect(prefs.state).toBe('sleep');
    expect(prefs.systemOverlay).toBe(true);
  });

  it('布尔值严格归一，非 true 视为关', () => {
    const prefs = normalizePetPrefs({
      enabled: 1 as unknown as boolean,
      minimized: 'yes' as unknown as boolean,
    });
    expect(prefs.enabled).toBe(true);
    expect(prefs.minimized).toBe(false);
  });

  it('isPetState 校验合法状态', () => {
    expect(isPetState('read')).toBe(true);
    expect(isPetState('nope')).toBe(false);
    expect(isPetState(3)).toBe(false);
  });
});

describe('pet / 展示常量与台词池', () => {
  it('气泡最大宽度为正整数', () => {
    expect(PET_BUBBLE_MAX_WIDTH).toBeGreaterThan(0);
  });

  it('每个状态基础台词池非空，且抽句不为空串', () => {
    for (const state of PET_STATE_ORDER) {
      expect(PET_LINES[state].length).toBeGreaterThan(0);
      expect(pickLine(state, 1)).not.toBe('');
    }
  });

  it('四个角色的五个状态素材都可解析，不回落 idle', () => {
    const chars = ['shisi', 'alan', 'xiaoman', 'generic'] as const;
    for (const char of chars) {
      for (const state of PET_STATE_ORDER) {
        expect(resolveSpriteState(char, state)).toBe(state);
      }
    }
  });
});

describe('pet / 待机小动作调度', () => {
  it('粒子数量为正整数', () => {
    expect(PET_PARTICLE_COUNT).toBeGreaterThan(0);
  });

  it('下一次小动作落在 4–8s 区间内', () => {
    const now = 1_000_000;
    const at = nextIdleActionAt(now, () => 0.5);
    expect(at).toBeGreaterThanOrEqual(now + 4000);
    expect(at).toBeLessThanOrEqual(now + 8000);
  });

  it('非法 now 兜底 0，不抛错', () => {
    expect(nextIdleActionAt(NaN, () => 0.2)).toBeGreaterThanOrEqual(4000);
  });

  it('同一种子确定性返回同一动作，且属于合法动作集', () => {
    const actions = ['look-left', 'look-right', 'tilt', 'hop', 'wander'] as const;
    for (let seed = 0; seed < 20; seed += 1) {
      const action = pickIdleAction(seed);
      expect(actions).toContain(action);
      expect(pickIdleAction(seed)).toBe(action);
    }
    expect(pickIdleAction(NaN)).toBe('look-left');
  });
});

describe('pet / clampPetPosition 安全区钳制', () => {
  const bounds = {
    width: 400,
    height: 800,
    petW: PET_OVERLAY_SIZE,
    petH: PET_OVERLAY_SIZE * (640 / 512),
    insetsTop: 0,
    insetsBottom: 0,
    bottomBar: TAB_BAR_HEIGHT,
  };

  it('压到底栏区域的旧坐标自动上移到安全区，下沿不压 Tab 栏', () => {
    const pos = clampPetPosition({ x: 360, y: 750, ...bounds });
    const maxY = bounds.height - bounds.insetsBottom - bounds.bottomBar - bounds.petH - 12;
    expect(pos.y).toBe(maxY);
    expect(pos.x).toBe(Math.max(8, bounds.width - bounds.petW - 8));
    // 下沿仍在 Tab 栏之上
    expect(pos.y + bounds.petH).toBeLessThanOrEqual(bounds.height - bounds.bottomBar - 12);
  });

  it('超出顶部安全线的坐标被上抬到顶部安全线', () => {
    const pos = clampPetPosition({ x: -40, y: -50, ...bounds });
    expect(pos.x).toBe(8);
    expect(pos.y).toBe(bounds.insetsTop + 52);
  });

  it('合法坐标原样保留，横向留半贴边余量', () => {
    const pos = clampPetPosition({ x: 20, y: 300, ...bounds });
    expect(pos.x).toBe(20);
    expect(pos.y).toBe(300);
  });

  it('非法尺寸 / 坐标回落安全区，不产生 NaN 落点', () => {
    const pos = clampPetPosition({ x: NaN, y: NaN, width: 0, height: 0, petW: 0, petH: 0, insetsTop: NaN, insetsBottom: NaN, bottomBar: NaN });
    expect(Number.isFinite(pos.x)).toBe(true);
    expect(Number.isFinite(pos.y)).toBe(true);
    expect(pos.x).toBeGreaterThanOrEqual(8);
  });
});

describe('pet / defaultOverlayPosition 默认落点', () => {
  it('停靠左缘中部偏下，纵向落在安全区内', () => {
    const pos = defaultOverlayPosition(400, 800, PET_OVERLAY_SIZE, PET_OVERLAY_SIZE * (640 / 512), 0, 0, TAB_BAR_HEIGHT);
    expect(pos.x).toBe(8);
    expect(pos.y).toBeGreaterThanOrEqual(52);
    expect(pos.y).toBeLessThanOrEqual(800 - TAB_BAR_HEIGHT - PET_OVERLAY_SIZE * (640 / 512) - 12);
  });
});
