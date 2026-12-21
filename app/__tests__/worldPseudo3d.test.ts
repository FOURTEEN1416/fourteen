import {
  clampUnit,
  initialChar,
  layerParallax,
  normalizeTilt,
  PSEUDO3D_DEFAULTS,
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
