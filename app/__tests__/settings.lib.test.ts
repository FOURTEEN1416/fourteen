/**
 * 设置三域纯逻辑：分组、正文兜底、置信度归一、图标映射、路径解析。
 * 不依赖 RN 运行时，jest 直跑。
 */

import { resolveRoute } from '../src/navigation/appNavigate';
import {
  confidencePercent,
  groupPluginsByCategory,
  memoryDisplayText,
  pluginIconName,
} from '../src/features/settings/lib';
import type { MemoryBankItem, PluginItem } from '../src/shared/contracts';

const plugin = (over: Partial<PluginItem>): PluginItem => ({
  id: 'p',
  name: '插件',
  description: '',
  category: '工具',
  enabled: false,
  configurable: false,
  config: {},
  ...over,
});

describe('groupPluginsByCategory', () => {
  it('按 category 分组并保持接口返回顺序', () => {
    const groups = groupPluginsByCategory([
      plugin({ id: 'a', category: '天气' }),
      plugin({ id: 'b', category: '工具' }),
      plugin({ id: 'c', category: '天气' }),
    ]);
    expect(groups.map((g) => g.category)).toEqual(['天气', '工具']);
    expect(groups[0].items.map((p) => p.id)).toEqual(['a', 'c']);
  });

  it('空类别归到「其他」', () => {
    const groups = groupPluginsByCategory([plugin({ id: 'x', category: '  ' })]);
    expect(groups[0].category).toBe('其他');
  });

  it('空清单返回空组', () => {
    expect(groupPluginsByCategory([])).toEqual([]);
  });
});

describe('memoryDisplayText', () => {
  const mem = (over: Partial<MemoryBankItem>): MemoryBankItem => ({
    id: 'm',
    kind: 'fact',
    text: '',
    category: '',
    confidence: 0.8,
    created_at: 0,
    ...over,
  });

  it('text 优先于 fact', () => {
    expect(memoryDisplayText(mem({ text: '喜欢养猫', fact: 'fact 字段' }))).toBe('喜欢养猫');
  });

  it('旧条目只有 fact 时回退 fact', () => {
    expect(memoryDisplayText(mem({ fact: '住在昆明' }))).toBe('住在昆明');
  });

  it('都为空返回空串', () => {
    expect(memoryDisplayText(mem({}))).toBe('');
  });
});

describe('confidencePercent', () => {
  it('0–1 归到 0–100 整数', () => {
    expect(confidencePercent(0.9)).toBe(90);
    expect(confidencePercent(0.333)).toBe(33);
  });

  it('越界值夹紧到 0 / 100', () => {
    expect(confidencePercent(1.5)).toBe(100);
    expect(confidencePercent(-0.2)).toBe(0);
  });

  it('空值 / NaN 归 0', () => {
    expect(confidencePercent(null)).toBe(0);
    expect(confidencePercent(undefined)).toBe(0);
    expect(confidencePercent(Number.NaN)).toBe(0);
  });
});

describe('pluginIconName', () => {
  it('常用能力 id 映射到对应图标', () => {
    expect(pluginIconName('weather')).toBe('partly-sunny-outline');
    expect(pluginIconName('search')).toBe('search-outline');
    expect(pluginIconName('module_call')).toBe('call-outline');
  });

  it('空值兜底网格图标', () => {
    expect(pluginIconName()).toBe('apps-outline');
    expect(pluginIconName('')).toBe('apps-outline');
  });

  it('未知图标名兜底网格，不抛错', () => {
    expect(pluginIconName('not-a-real-icon-xyz')).toBe('apps-outline');
  });
});

describe('设置子页面路径解析', () => {
  it('/settings/plugins → Plugins', () => {
    expect(resolveRoute('/settings/plugins')?.name).toBe('Plugins');
  });

  it('/settings/memories → MemoryBank', () => {
    expect(resolveRoute('/settings/memories')?.name).toBe('MemoryBank');
  });

  it('/settings/knowledge → KnowledgeBase', () => {
    expect(resolveRoute('/settings/knowledge')?.name).toBe('KnowledgeBase');
  });

  it('/settings 仍回设置主页', () => {
    expect(resolveRoute('/settings')?.name).toBe('Settings');
  });
});
