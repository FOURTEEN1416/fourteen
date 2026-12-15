import {
  clock,
  relative,
  dayLabel,
  minutesLabel,
  moodColor,
  placeLabel,
  NEED_LABEL,
} from '../src/features/world/format';

describe('world/format clock', () => {
  it('秒级 epoch 格式化为 HH:mm', () => {
    const ts = Math.floor(new Date(2026, 11, 15, 9, 5).getTime() / 1000);
    expect(clock(ts)).toBe('09:05');
  });
});

describe('world/format relative', () => {
  const NOW = Math.floor(new Date(2026, 11, 15, 12, 0, 0).getTime() / 1000);

  it('1 分钟内显示刚刚', () => {
    expect(relative(NOW - 10, NOW)).toBe('刚刚');
    expect(relative(NOW - 59, NOW)).toBe('刚刚');
  });

  it('分钟级显示 N 分钟前', () => {
    expect(relative(NOW - 60, NOW)).toBe('1 分钟前');
    expect(relative(NOW - 30 * 60, NOW)).toBe('30 分钟前');
    expect(relative(NOW - 3599, NOW)).toBe('59 分钟前');
  });

  it('小时级显示 N 小时前', () => {
    expect(relative(NOW - 3600, NOW)).toBe('1 小时前');
    expect(relative(NOW - 5 * 3600, NOW)).toBe('5 小时前');
    expect(relative(NOW - 86399, NOW)).toBe('23 小时前');
  });

  it('天级显示 N 天前', () => {
    expect(relative(NOW - 86400, NOW)).toBe('1 天前');
    expect(relative(NOW - 3 * 86400, NOW)).toBe('3 天前');
  });

  it('未来时间钳制为刚刚，不出现负数', () => {
    expect(relative(NOW + 100, NOW)).toBe('刚刚');
  });
});

describe('world/format dayLabel', () => {
  it('合法 ISO 日期转中文短日期', () => {
    expect(dayLabel('2026-12-07')).toBe('12月7日');
  });

  it('非法输入原样返回', () => {
    expect(dayLabel('')).toBe('');
    expect(dayLabel('2026/12/07')).toBe('2026/12/07');
    expect(dayLabel('2026-ab-07')).toBe('2026-ab-07');
    expect(dayLabel('2026-12')).toBe('2026-12');
  });
});

describe('world/format minutesLabel', () => {
  it('不足 1 小时显示分钟', () => {
    expect(minutesLabel(0)).toBe('0 分钟');
    expect(minutesLabel(45)).toBe('45 分钟');
  });

  it('整小时只显示小时', () => {
    expect(minutesLabel(60)).toBe('1 小时');
    expect(minutesLabel(120)).toBe('2 小时');
  });

  it('非整小时显示小时加分钟', () => {
    expect(minutesLabel(90)).toBe('1 小时 30 分钟');
    expect(minutesLabel(135)).toBe('2 小时 15 分钟');
  });

  it('负数钳制到 0', () => {
    expect(minutesLabel(-20)).toBe('0 分钟');
  });
});

describe('world/format moodColor', () => {
  it('>=20 取品牌绿', () => {
    expect(moodColor(20, 'green', 'red', 'gray')).toBe('green');
    expect(moodColor(42, 'green', 'red', 'gray')).toBe('green');
  });

  it('-20 < 值 < 20 取中间灰', () => {
    expect(moodColor(0, 'green', 'red', 'gray')).toBe('gray');
    expect(moodColor(19, 'green', 'red', 'gray')).toBe('gray');
    expect(moodColor(-19, 'green', 'red', 'gray')).toBe('gray');
  });

  it('<=-20 取警示红', () => {
    expect(moodColor(-20, 'green', 'red', 'gray')).toBe('red');
    expect(moodColor(-50, 'green', 'red', 'gray')).toBe('red');
  });
});

describe('NEED_LABEL', () => {
  it('固定四格顺序：休息 / 社交 / 吃饭 / 独处', () => {
    expect(NEED_LABEL.map((x) => x.key)).toEqual(['rest', 'social', 'eat', 'solitude']);
    expect(NEED_LABEL.map((x) => x.label)).toEqual(['休息', '社交', '吃饭', '独处']);
  });
});

describe('world/format placeLabel', () => {
  it('已知地点 id 转中文名', () => {
    expect(placeLabel('home')).toBe('出租屋');
    expect(placeLabel('cafe')).toBe('咖啡馆');
    expect(placeLabel('transit')).toBe('路上');
  });

  it('未知地点原样保留，空值兜底出租屋', () => {
    expect(placeLabel('library')).toBe('library');
    expect(placeLabel('')).toBe('出租屋');
    expect(placeLabel('  ')).toBe('出租屋');
  });
});
