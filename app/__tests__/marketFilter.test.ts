/**
 * 市场分区 chips 与关键词过滤测试（纯函数，不触网）。
 * 指南 §4.1：7 个分区；已安装 / 最近使用按本地集合判定，其余按条目 kind。
 */

import { filterMarketItems, type MarketChip } from '../src/features/market/filter';
import type { MarketItem } from '../src/api/marketApi';

const ITEMS: MarketItem[] = [
  { id: 'a', kind: 'app_link', title: { zh: '测试小程序' }, author: '官方', summary: { zh: '示例条目' } },
  { id: 'b', kind: 'tool', title: { zh: '天气工具' }, author: 'air' },
  { id: 'c', kind: 'skill', title: { zh: '学术技能' }, author: 'scholar' },
  { id: 'd', kind: 'app_link', title: { zh: '另一个小程序' }, author: 'beta' },
];

const INSTALLED = new Set(['b']);
const RECENT = new Set(['c']);

function run(chip: MarketChip, query = '') {
  return filterMarketItems({ items: ITEMS, chip, query, installedIds: INSTALLED, recentIds: RECENT });
}

describe('分区 chips', () => {
  it('小程序 App 分区只保留 kind=app_link', () => {
    expect(run('app_link').map((x) => x.id)).toEqual(['a', 'd']);
  });

  it('插件分区只保留 kind=tool', () => {
    expect(run('tool').map((x) => x.id)).toEqual(['b']);
  });

  it('技能分区只保留 kind=skill', () => {
    expect(run('skill').map((x) => x.id)).toEqual(['c']);
  });

  it('已安装分区按本地安装集合判定', () => {
    expect(run('installed').map((x) => x.id)).toEqual(['b']);
  });

  it('最近使用分区按本地最近集合判定', () => {
    expect(run('recent').map((x) => x.id)).toEqual(['c']);
  });
});

describe('关键词过滤', () => {
  it('命中标题', () => {
    expect(run('app_link', '测试小程序').map((x) => x.id)).toEqual(['a']);
  });

  it('命中作者', () => {
    expect(run('tool', 'air').map((x) => x.id)).toEqual(['b']);
  });

  it('无匹配返回空数组', () => {
    expect(run('app_link', '不存在的条目')).toEqual([]);
  });
});
