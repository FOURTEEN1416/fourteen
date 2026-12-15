import { resolvePortrait } from '../src/lib/portrait';

describe('portrait 二次元默认形象', () => {
  it('内置角色（十四 / 阿岚 / 小满）默认出二次元图', () => {
    for (const cid of ['default', 'alan', 'xiaoman']) {
      const r = resolvePortrait(cid, 'list-avatar', { name: cid });
      expect(r.kind).toBe('anime');
      expect(r.source).toBeTruthy();
      expect(r.uri).toBeNull();
    }
  });

  it('详情槽位仍能拿到二次元形象（十四为竖版立绘）', () => {
    const r = resolvePortrait('default', 'cast-hero', { name: '十四' });
    expect(r.kind).toBe('anime');
    expect(r.source).toBeTruthy();
  });

  it('自定义 / 未收录角色回落到通用二次元头像', () => {
    const r = resolvePortrait('custom_abc123', 'presence', { name: '新角色' });
    expect(r.kind).toBe('anime');
    expect(r.source).toBeTruthy();
  });

  it('用户自定义形象优先于内置二次元', () => {
    const r = resolvePortrait(
      'default',
      'list-avatar',
      {},
      {
        'default::list-avatar': {
          cid: 'default',
          slot: 'list-avatar',
          ext: 'jpg',
          uri: 'file:///custom.jpg',
          updatedAt: 1,
        },
      },
    );
    expect(r.kind).toBe('custom');
    expect(r.uri).toBe('file:///custom.jpg');
  });
});
