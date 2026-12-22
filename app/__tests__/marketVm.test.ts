/**
 * 市场卡片 VM 构建测试（纯函数，不触网）。
 * 覆盖详情弹层依赖的字段映射：标题 / 描述 / 作者 / 版本 / 权限 / 能力面 / 触发词 / 来源，
 * 以及已安装、最近使用两种来源的状态补齐与缺省回退。
 */

import { buildCardVM, compareVersions, isUpdateAvailable } from '../src/features/market/vm';
import type { InstalledPlugin, MarketItem } from '../src/api/marketApi';
import type { RecentApp } from '../src/features/market/recentApps';

const ITEM: MarketItem = {
  id: 'plugin-1',
  kind: 'tool',
  title: { zh: '天气工具', en: 'Weather Tool' },
  summary: { zh: '查天气与提醒' },
  author: 'air-lab',
  version: '1.2.0',
  license: 'MIT',
  source: 'official',
  permissions: ['linking', 'notifications'],
  expose: { tools: ['weather_now', 'weather_forecast'] },
  instructions: [{ pattern: '^天气$', description: '查询天气' }],
  repository: { url: 'https://git.example.com/p', directory: 'apps/mobile' },
  homepage: 'https://example.com',
};

describe('buildCardVM（市场条目）', () => {
  it('详情字段原样带入：标题 / 描述 / 作者 / 版本 / 权限 / 能力面 / 触发词 / 来源', () => {
    const vm = buildCardVM(ITEM);
    expect(vm.id).toBe('plugin-1');
    expect(vm.title).toBe('天气工具');
    expect(vm.summary).toBe('查天气与提醒');
    expect(vm.author).toBe('air-lab');
    expect(vm.version).toBe('1.2.0');
    expect(vm.kind).toBe('tool');
    expect(vm.installed).toBe(false);
    expect(vm.enabled).toBe(false);
    expect(vm.permissions).toEqual(['linking', 'notifications']);
    expect(vm.expose?.tools).toEqual(['weather_now', 'weather_forecast']);
    expect(vm.instructions?.[0]?.description).toBe('查询天气');
    expect(vm.license).toBe('MIT');
    expect(vm.repository?.url).toBe('https://git.example.com/p');
    expect(vm.homepage).toBe('https://example.com');
  });

  it('缺省字段回退为空串 / undefined，不编造数据', () => {
    const vm = buildCardVM({ id: 'x', kind: 'skill', title: '技能 X' });
    expect(vm.title).toBe('技能 X');
    expect(vm.summary).toBe('');
    expect(vm.author).toBe('');
    expect(vm.version).toBe('');
    expect(vm.permissions).toBeUndefined();
    expect(vm.expose).toBeUndefined();
  });
});

describe('buildCardVM（已安装 / 最近使用补齐）', () => {
  const INSTALLED: InstalledPlugin = {
    id: 'plugin-1',
    kind: 'tool',
    name: '天气工具',
    enabled: false,
    version: '1.1.0',
    source: 'local-builtin',
    permissions: ['linking'],
  };

  it('命中已安装清单：installed=true，enabled 取插件状态，版本 / 作者回退到插件字段', () => {
    const vm = buildCardVM({ ...ITEM, version: '', author: '' }, INSTALLED);
    expect(vm.installed).toBe(true);
    expect(vm.enabled).toBe(false);
    expect(vm.version).toBe('1.1.0');
    expect(vm.author).toBe('local-builtin');
    expect(vm.permissions).toEqual(['linking', 'notifications']);
  });

  it('命中最近使用：条目缺图标时回退到最近使用记录图标', () => {
    const recent: RecentApp = {
      id: 'plugin-1',
      title: '天气工具',
      kind: 'tool',
      icon: 'https://example.com/icon.png',
      launch_uri: 'aiy_test://open?id=plugin-1',
      last_used_at: 1700000000000,
    };
    const vm = buildCardVM({ id: 'plugin-1', kind: 'tool', title: '天气工具' }, undefined, recent);
    expect(vm.icon).toBe('https://example.com/icon.png');
    expect(vm.installed).toBe(false);
  });
});

describe('compareVersions / isUpdateAvailable（版本比较）', () => {
  it('相等版本返回 0，段数不齐按 0 补齐', () => {
    expect(compareVersions('1.2.0', '1.2.0')).toBe(0);
    expect(compareVersions('1.0', '1.0.0')).toBe(0);
  });

  it('市场更新返回 1，市场更旧返回 -1', () => {
    expect(compareVersions('1.2.0', '1.1.9')).toBe(1);
    expect(compareVersions('2.0', '2.1.3')).toBe(-1);
  });

  it('可更新判定：市场版本更高为 true，相等/更旧/无市场版本为 false', () => {
    expect(isUpdateAvailable('1.2.0', '1.1.0')).toBe(true);
    expect(isUpdateAvailable('1.1.0', '1.1.0')).toBe(false);
    expect(isUpdateAvailable('1.0.0', '1.1.0')).toBe(false);
    expect(isUpdateAvailable('', '1.1.0')).toBe(false);
  });

  it('已安装条目缺版本时视为可更新', () => {
    expect(isUpdateAvailable('1.0.0', '')).toBe(true);
  });

  it('buildCardVM 回写 updateAvailable：市场版本高于已安装为 true', () => {
    const installed: InstalledPlugin = {
      id: 'plugin-1',
      kind: 'tool',
      name: '天气工具',
      enabled: true,
      version: '1.1.0',
    };
    const newer = buildCardVM({ ...ITEM, version: '1.2.0' }, installed);
    expect(newer.updateAvailable).toBe(true);

    const same = buildCardVM({ ...ITEM, version: '1.1.0' }, installed);
    expect(same.updateAvailable).toBe(false);
  });
});
