/**
 * 托盘 ↔ 市场闭环测试：深链参数解析、拉起深链推导、市场卡片视觉归一（纯函数，不触网）。
 */

import { resolveRoute, safeDecode } from '../src/navigation/appNavigate';
import { itemLaunchUri } from '../src/api/marketApi';
import { buildCardVM, launchUriForVM, appVisualFor } from '../src/features/market/vm';
import type { MarketItem } from '../src/api/marketApi';

describe('市场深链参数解析（appNavigate）', () => {
  it('/market?item=<id>&q=<kw> 同时带出 itemId 与 q', () => {
    const resolved = resolveRoute('/market?item=academic_workflow_pack&q=%E5%AD%A6%E6%9C%AF');
    expect(resolved?.name).toBe('Market');
    expect(resolved?.params).toEqual({
      itemId: 'academic_workflow_pack',
      q: '学术',
    });
  });

  it('/market?q=<kw> 只带搜索词', () => {
    const resolved = resolveRoute('/market?q=%E6%8F%90%E9%86%92');
    expect(resolved?.name).toBe('Market');
    expect(resolved?.params).toEqual({ q: '提醒' });
  });

  it('/market 无参数时 params 为 undefined', () => {
    const resolved = resolveRoute('/market');
    expect(resolved?.name).toBe('Market');
    expect(resolved?.params).toBeUndefined();
  });
});

describe('itemLaunchUri（市场条目深链推导）', () => {
  it('优先显式 launch_uri', () => {
    expect(
      itemLaunchUri({ launch_uri: 'scheme://direct?x=1', install: { type: 'deep_link', scheme: 'other' } }),
    ).toBe('scheme://direct?x=1');
  });

  it('其次 install.scheme://host', () => {
    expect(itemLaunchUri({ install: { type: 'deep_link', scheme: 'aiy_test', host: 'open' } })).toBe(
      'aiy_test://open',
    );
  });

  it('缺省 host 回退 open', () => {
    expect(itemLaunchUri({ install: { type: 'deep_link', scheme: 'aiy_test' } })).toBe('aiy_test://open');
  });

  it('再其次 homepage；都没有返回空串', () => {
    expect(itemLaunchUri({ homepage: 'https://example.com' })).toBe('https://example.com');
    expect(itemLaunchUri({})).toBe('');
  });
});

describe('launchUriForVM（卡片 VM 深链）', () => {
  const item: MarketItem = {
    id: 'p1',
    kind: 'app_link',
    title: '测试应用',
    install: { type: 'deep_link', scheme: 'aiy_test', host: 'open' },
  };

  it('由 install 推导可拉起地址', () => {
    const vm = buildCardVM(item);
    expect(launchUriForVM(vm)).toBe('aiy_test://open');
  });

  it('无 scheme 时回退 homepage', () => {
    const vm = buildCardVM({ ...item, install: undefined, homepage: 'https://example.com' });
    expect(launchUriForVM(vm)).toBe('https://example.com');
  });
});

describe('appVisualFor（市场卡片与托盘共用视觉）', () => {
  it('技能桶与 MCP 桶图标互不相同', () => {
    const skill = appVisualFor({ id: 's1', kind: 'skill', title: '技能' });
    const mcp = appVisualFor({ id: 'm1', kind: 'mcp', title: 'MCP' });
    expect(skill.icon).not.toBe(mcp.icon);
  });

  it('角色包用人物系图标，与工具系区分', () => {
    const persona = appVisualFor({ id: 'r1', kind: 'persona_pack', title: '角色' });
    const tool = appVisualFor({ id: 't1', kind: 'tool', title: '工具' });
    expect(persona.icon).not.toBe(tool.icon);
  });
});

describe('safeDecode（畸形百分号编码不抛异常）', () => {
  it('`%ZZ` 等非法编码回落原串', () => {
    expect(safeDecode('%ZZ')).toBe('%ZZ');
    expect(safeDecode('%E4%B8')).toBe('%E4%B8');
  });

  it('正常编码照常解码', () => {
    expect(safeDecode('%E5%AD%A6%E6%9C%AF')).toBe('学术');
  });

  it('resolveRoute 遇到坏 query 不抛异常，参数回落原串', () => {
    expect(() => resolveRoute('/market?q=%ZZ')).not.toThrow();
    const resolved = resolveRoute('/market?q=%ZZ');
    expect(resolved?.name).toBe('Market');
    expect(resolved?.params?.q).toBe('%ZZ');
  });

  it('残缺编码段不抛异常', () => {
    expect(() => resolveRoute('/market?q=%E4%B8%AD')).not.toThrow();
  });
});
