import {
  clamp01,
  clampUnit,
  daypartOf,
  donutSegments,
  initialChar,
  layerParallax,
  moodRatio,
  normalizeTilt,
  PSEUDO3D_DEFAULTS,
  sparklinePoints,
} from '../src/features/world/pseudo3dLogic';

describe('pseudo3d / clampUnit', () => {
  it('钳制到 [-1, 1]', () => {
    expect(clampUnit(0.5)).toBe(0.5);
    expect(clampUnit(2)).toBe(1);
    expect(clampUnit(-3)).toBe(-1);
  });

  it('非法输入回落 0', () => {
    expect(clampUnit(NaN)).toBe(0);
    expect(clampUnit(Infinity)).toBe(0);
    expect(clampUnit(-Infinity)).toBe(0);
  });
});

describe('pseudo3d / normalizeTilt', () => {
  it('卡心位置倾斜与视差均为 0', () => {
    const tilt = normalizeTilt(0, 0, 300);
    expect(tilt).toEqual({ rx: 0, ry: 0, px: 0, py: 0 });
  });

  it('向右拖产生正 Y 轴倾斜，垂直分量为 0', () => {
    const tilt = normalizeTilt(60, 0, 300);
    expect(tilt.ry).toBeCloseTo((60 / 150) * PSEUDO3D_DEFAULTS.maxTilt);
    expect(tilt.rx).toBeCloseTo(0);
    expect(tilt.px).toBeCloseTo((60 / 150) * PSEUDO3D_DEFAULTS.parallax);
  });

  it('向下拖绕 X 轴倾斜符号取反', () => {
    const tilt = normalizeTilt(0, 60, 300);
    expect(tilt.rx).toBeCloseTo(-(60 / 150) * PSEUDO3D_DEFAULTS.maxTilt);
    expect(tilt.ry).toBe(0);
  });

  it('超限位移钳制在最大倾斜 / 视差内', () => {
    // dx=+999 → nx=1；dy=-999 → ny=-1；rx=-ny*maxTilt=+10，ry=nx*maxTilt=+10
    const tilt = normalizeTilt(999, -999, 300);
    expect(tilt.rx).toBe(PSEUDO3D_DEFAULTS.maxTilt);
    expect(tilt.ry).toBe(PSEUDO3D_DEFAULTS.maxTilt);
    expect(tilt.px).toBe(PSEUDO3D_DEFAULTS.parallax);
    expect(tilt.py).toBe(-PSEUDO3D_DEFAULTS.parallax);
  });

  it('尺寸非法时按 1 归一化，不抛错', () => {
    const tilt = normalizeTilt(10, -10, 0);
    expect(Number.isFinite(tilt.rx)).toBe(true);
    expect(Number.isFinite(tilt.ry)).toBe(true);
  });
});

describe('pseudo3d / layerParallax', () => {
  it('背景层反向小位移，前景层放大位移', () => {
    const tilt = normalizeTilt(75, 0, 300);
    const back = layerParallax(tilt, -0.3);
    const front = layerParallax(tilt, 1.3);
    expect(back.x).toBeCloseTo(tilt.px * -0.3);
    expect(front.x).toBeCloseTo(tilt.px * 1.3);
  });

  it('非法层深回落本位 1', () => {
    const tilt = normalizeTilt(30, 0, 300);
    const layer = layerParallax(tilt, NaN);
    expect(layer.x).toBeCloseTo(tilt.px);
  });
});

describe('pseudo3d / initialChar', () => {
  it('取首字符，空名回落占位字', () => {
    expect(initialChar('十四')).toBe('十');
    expect(initialChar('  ')).toBe('她');
    expect(initialChar(null)).toBe('她');
    expect(initialChar(undefined)).toBe('她');
  });
});

describe('pseudo3d / clamp01', () => {
  it('钳制到 [0,1]', () => {
    expect(clamp01(0.4)).toBe(0.4);
    expect(clamp01(2)).toBe(1);
    expect(clamp01(-3)).toBe(0);
  });

  it('非法输入回落 0', () => {
    expect(clamp01(NaN)).toBe(0);
    expect(clamp01(Infinity)).toBe(0);
  });
});

describe('pseudo3d / moodRatio', () => {
  it('-100 → 0，100 → 1，0 → 0.5', () => {
    expect(moodRatio(-100)).toBe(0);
    expect(moodRatio(100)).toBe(1);
    expect(moodRatio(0)).toBe(0.5);
  });

  it('越界钳制，非法回落中性', () => {
    expect(moodRatio(-200)).toBe(0);
    expect(moodRatio(200)).toBe(1);
    expect(moodRatio(NaN)).toBe(0.5);
  });
});

describe('pseudo3d / sparklinePoints', () => {
  it('空输入返回空数组', () => {
    expect(sparklinePoints([])).toEqual([]);
  });

  it('单点落在水平中点', () => {
    const pts = sparklinePoints([40]);
    expect(pts).toHaveLength(1);
    expect(pts[0].x).toBe(0.5);
    expect(pts[0].y).toBeCloseTo(0.3, 6);
  });

  it('多点 x 均分，y 随值升降，坐标落在 0..1', () => {
    const pts = sparklinePoints([-100, 0, 100]);
    expect(pts.map((p) => p.x)).toEqual([0, 0.5, 1]);
    expect(pts[0].y).toBe(1);
    expect(pts[1].y).toBe(0.5);
    expect(pts[2].y).toBe(0);
    pts.forEach((p) => {
      expect(p.x).toBeGreaterThanOrEqual(0);
      expect(p.x).toBeLessThanOrEqual(1);
      expect(p.y).toBeGreaterThanOrEqual(0);
      expect(p.y).toBeLessThanOrEqual(1);
    });
  });

  it('越界值被钳制，不抛出', () => {
    const pts = sparklinePoints([-300, 300, NaN]);
    expect(pts).toHaveLength(2);
    expect(pts[0].x).toBe(0);
    expect(pts[0].y).toBeCloseTo(1, 6);
    expect(pts[1].x).toBe(1);
    expect(pts[1].y).toBeCloseTo(0, 6);
  });
});

describe('pseudo3d / donutSegments', () => {
  it('count 格等分 360°，前 filled 格点亮', () => {
    const segs = donutSegments(12, 5);
    expect(segs).toHaveLength(12);
    expect(segs[0].start).toBe(-90);
    expect(segs[0].sweep).toBe(30);
    expect(segs.slice(0, 5).every((s) => s.filled)).toBe(true);
    expect(segs.slice(5).every((s) => !s.filled)).toBe(true);
  });

  it('filled 越界钳制，count 为 0 返回空', () => {
    expect(donutSegments(12, 99).every((s) => s.filled)).toBe(true);
    expect(donutSegments(12, -9).some((s) => s.filled)).toBe(false);
    expect(donutSegments(0, 3)).toEqual([]);
  });
});

describe('pseudo3d / daypartOf', () => {
  it('按时辰归类早/午/晚/夜', () => {
    const at = (h: number) => daypartOf(new Date(2026, 11, 22, h, 30).getTime() / 1000);
    expect(at(8)).toBe('morning');
    expect(at(12)).toBe('noon');
    expect(at(16)).toBe('evening');
    expect(at(22)).toBe('night');
  });
});
