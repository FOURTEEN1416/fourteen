/**
 * 多模态长尾纯逻辑测试（1.8.0 P1-6 / P2-7）：
 * 可见范围枚举、贴纸收藏持久化序列化、面板排序。不触网、不依赖原生模块。
 */

import { request } from '../src/api/client';
import {
  parseCustom,
  parseIds,
  serializeCustom,
  serializeIds,
  toggleFavorite,
  type CustomSticker,
} from '../src/lib/stickerFavorites';
import { orderStickers } from '../src/features/messages/EmojiPanel';
import type { StickerItem } from '../src/shared/contracts';
import { VISIBILITY_OPTIONS } from '../src/features/moments/palette';

jest.mock('../src/api/client', () => ({
  request: jest.fn(),
  getBaseUrl: () => 'http://localhost:8000',
}));

describe('可见范围枚举', () => {
  it('含公开 / 仅自己两项，值合法', () => {
    expect(VISIBILITY_OPTIONS.map((o) => o.value)).toEqual(['public', 'self']);
    expect(VISIBILITY_OPTIONS.map((o) => o.label)).toEqual(['公开', '仅自己']);
  });
});

describe('贴纸收藏持久化', () => {
  it('toggleFavorite 追加 / 移除', () => {
    expect(toggleFavorite([], 'hug')).toEqual(['hug']);
    expect(toggleFavorite(['hug', 'love'], 'hug')).toEqual(['love']);
  });
  it('序列化往返一致，脏数据回空数组', () => {
    const ids = ['hug', 'love'];
    expect(parseIds(serializeIds(ids))).toEqual(ids);
    expect(parseIds(null)).toEqual([]);
    expect(parseIds('{not json')).toEqual([]);
    expect(parseIds('"str"')).toEqual([]);
  });
  it('自定义贴纸序列化校验字段', () => {
    const list: CustomSticker[] = [{ id: 'c1', label: '我的', uri: 'data:img' }];
    expect(parseCustom(serializeCustom(list))).toEqual(list);
    expect(parseCustom('[123]')).toEqual([]);
  });
});

describe('贴纸面板排序', () => {
  it('收藏内置 → 未收藏内置 → 自定义', () => {
    const items: StickerItem[] = [
      { id: 'hug', label: '抱抱' },
      { id: 'love', label: '比心' },
    ];
    const customs: CustomSticker[] = [{ id: 'custom1', label: '我的', uri: 'data:img' }];
    const out = orderStickers(items, ['love'], customs);
    expect(out.map((s) => s.key)).toEqual(['love', 'hug', 'custom1']);
    expect(out.find((s) => s.key === 'love')?.favorite).toBe(true);
    expect(out.find((s) => s.key === 'custom1')?.custom).toBe(true);
  });
});
