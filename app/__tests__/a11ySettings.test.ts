/**
 * 无障碍纯函数 + 设置首页结构模型单测。
 *
 * 覆盖：
 * - `extractA11yLabel`：嵌套数组 / 元素 / 数字 / 空 / 纯装饰符号；
 * - `mergeA11yState`：默认值与调用方显式值合并，override 优先、false 不被覆盖；
 * - `buildSettingsSections`：路由唯一、无已下线字样、保留收藏与运行状态、守护开关语义；
 * - `bridgeStatusModel` / `bridgeStatusCopy`：未支持 / 未开启 / 已开启三态。
 *
 * 不触网、不渲染原生组件，jest 直跑。
 */

import type { ReactNode } from 'react';
import {
  extractA11yLabel,
  mergeA11yState,
} from '../src/lib/a11y';
import { buildSettingsSections } from '../src/features/settings/settingsSections';
import {
  bridgeStatusCopy,
  bridgeStatusModel,
} from '../src/features/settings/deviceBridgeStatus';

/** 模拟 React 元素节点（只保留 props.children 供递归下钻）。 */
function el(child: ReactNode): ReactNode {
  return { props: { children: child } } as unknown as ReactNode;
}

describe('extractA11yLabel', () => {
  it('字符串原样去空白返回', () => {
    expect(extractA11yLabel('你好')).toBe('你好');
    expect(extractA11yLabel('  设置 ')).toBe('设置');
  });

  it('数字转字符串', () => {
    expect(extractA11yLabel(123)).toBe('123');
    expect(extractA11yLabel(0)).toBe('0');
  });

  it('嵌套数组逐级拼接，空值被过滤', () => {
    expect(extractA11yLabel(['她', ['在', ['想你']]])).toBe('她 在 想你');
    expect(extractA11yLabel(['', null, '话题', undefined, false])).toBe('话题');
  });

  it('元素节点下钻到 props.children', () => {
    expect(extractA11yLabel(el(el('模型设置')))).toBe('模型设置');
    expect(extractA11yLabel([el('收藏'), el('消息')])).toBe('收藏 消息');
  });

  it('空 / 布尔 / 纯装饰符号返回空串', () => {
    expect(extractA11yLabel(null)).toBe('');
    expect(extractA11yLabel(undefined)).toBe('');
    expect(extractA11yLabel(true)).toBe('');
    expect(extractA11yLabel('')).toBe('');
    expect(extractA11yLabel(' · • ★ ')).toBe('');
    expect(extractA11yLabel(['—', '•'])).toBe('');
  });
});

describe('mergeA11yState', () => {
  it('无 override 时保留 base', () => {
    expect(mergeA11yState({ disabled: true })).toEqual({ disabled: true });
    expect(mergeA11yState(undefined)).toEqual({});
  });

  it('override 显式值优先，未传字段沿用 base', () => {
    const merged = mergeA11yState({ disabled: false, selected: false }, { selected: true });
    expect(merged).toEqual({ disabled: false, selected: true });
  });

  it('override 的 false 不被 base 覆盖', () => {
    const merged = mergeA11yState({ disabled: true, busy: true }, { disabled: false });
    expect(merged.disabled).toBe(false);
    expect(merged.busy).toBe(true);
  });

  it('合并 checked / busy / expanded 字段', () => {
    const merged = mergeA11yState(undefined, { checked: true, busy: true, expanded: false });
    expect(merged).toEqual({ checked: true, busy: true, expanded: false });
  });
});

describe('buildSettingsSections 结构约束', () => {
  const sections = buildSettingsSections();
  const entries = sections.flatMap((s) => s.entries);
  const routes = entries.map((e) => e.route).filter((r): r is string => Boolean(r));

  it('所有路由唯一，无死入口', () => {
    expect(new Set(routes).size).toBe(routes.length);
  });

  it('不含「通话记录」「微信」字样', () => {
    const text = JSON.stringify(sections);
    expect(text).not.toContain('通话记录');
    expect(text).not.toContain('微信');
  });

  it('保留「收藏的消息」与「运行状态」入口', () => {
    const titles = entries.map((e) => e.title);
    expect(titles).toContain('收藏的消息');
    expect(titles).toContain('运行状态');
    expect(routes).toContain('/favorites');
    expect(routes).toContain('/settings/diagnostics');
  });

  it('仅一个未成年人守护开关，标题语义不变', () => {
    const guardian = entries.filter((e) => e.toggle === 'roleplay_mode');
    expect(guardian).toHaveLength(1);
    expect(guardian[0]?.title).toBe('未成年人守护模式');
    expect(guardian[0]?.subtitle).toContain('默认关闭');
  });

  it('每个开关条目都绑定已知 toggle 键', () => {
    const known = new Set(['roleplay_mode', 'notifications_enabled', 'reduce_motion']);
    for (const entry of entries) {
      if (entry.toggle) expect(known.has(entry.toggle)).toBe(true);
    }
  });

  it('分组标题不重复', () => {
    expect(new Set(sections.map((s) => s.id)).size).toBe(sections.length);
  });
});

describe('设备桥三态模型', () => {
  it('桥不可用归 unsupported，不假装开启', () => {
    expect(bridgeStatusModel(false, true)).toBe('unsupported');
    expect(bridgeStatusModel(false, false)).toBe('unsupported');
  });

  it('桥可用时按服务是否开启区分 disabled / enabled', () => {
    expect(bridgeStatusModel(true, false)).toBe('disabled');
    expect(bridgeStatusModel(true, true)).toBe('enabled');
  });

  it('三态文案：未支持无按钮、未开启给开启动作、已开启只读', () => {
    const unsupported = bridgeStatusCopy('unsupported');
    expect(unsupported.action).toBe('');
    expect(unsupported.enabled).toBe(false);

    const disabled = bridgeStatusCopy('disabled');
    expect(disabled.action).toBe('去开启');
    expect(disabled.enabled).toBe(false);

    const enabled = bridgeStatusCopy('enabled');
    expect(enabled.action).toBe('已开启');
    expect(enabled.enabled).toBe(true);
  });
});
