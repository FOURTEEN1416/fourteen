/**
 * 客户端工具纯函数测试：参数归一化 + 页面标识映射。
 * 不触网、不依赖原生模块；executeClientTool 的设备桥分支由实机覆盖。
 */

import { argNumber, argString, resolvePagePath } from '../src/features/chat/agentClientTools';

describe('argString', () => {
  it('字符串原样返回', () => {
    expect(argString({ text: '你好' }, 'text')).toBe('你好');
  });

  it('数值 / 布尔转字符串，缺省回退 fallback', () => {
    expect(argString({ n: 42 }, 'n')).toBe('42');
    expect(argString({ b: true }, 'b')).toBe('true');
    expect(argString({}, 'missing', '默认')).toBe('默认');
  });
});

describe('argNumber', () => {
  it('数值原样返回，数字字符串转换', () => {
    expect(argNumber({ x: 12 }, 'x')).toBe(12);
    expect(argNumber({ y: '34' }, 'y')).toBe(34);
  });

  it('非有限数回退 fallback，缺省回退 0', () => {
    expect(argNumber({ x: 'abc' }, 'x', 5)).toBe(5);
    expect(argNumber({}, 'x')).toBe(0);
  });
});

describe('resolvePagePath', () => {
  it('已知标识映射到已注册深链', () => {
    expect(resolvePagePath('settings')).toBe('/settings');
    expect(resolvePagePath('设置')).toBe('/settings');
    expect(resolvePagePath('world')).toBe('/discover/life');
    expect(resolvePagePath('她的生活')).toBe('/discover/life');
    expect(resolvePagePath('discover')).toBe('/discover');
    expect(resolvePagePath('messages')).toBe('/messages');
  });

  it('大小写与空白归一化', () => {
    expect(resolvePagePath('  DISCOVER ')).toBe('/discover');
  });

  it('未知标识返回 null，不编造路径', () => {
    expect(resolvePagePath('rocket')).toBeNull();
    expect(resolvePagePath('')).toBeNull();
  });
});
