/**
 * 聊天内通用深链卡片解析测试（纯函数，不触网、不拉起应用）。
 * 通用形式 `<scheme:payload|文案>`；scheme 原样保留，不绑定任何具体外部应用数据。
 */

import { parseAppLinkCard } from '../src/features/chat/AppLinkCard';

describe('parseAppLinkCard', () => {
  it('解析测试 scheme 卡片：scheme / payload / 文案 分离', () => {
    const card = parseAppLinkCard('<aiy_test:open?ticket=abc123|打开测试条目>');
    expect(card).toEqual({
      scheme: 'aiy_test',
      payload: 'open?ticket=abc123',
      label: '打开测试条目',
    });
  });

  it('dscript scheme 作为通用 scheme 占位解析，不绑定题目数据', () => {
    const card = parseAppLinkCard('<dscript:1234|查看题目>');
    expect(card).toEqual({ scheme: 'dscript', payload: '1234', label: '查看题目' });
  });

  it('scheme 归一化为小写', () => {
    expect(parseAppLinkCard('<AIY_TEST:open|文案>')?.scheme).toBe('aiy_test');
  });

  it('普通文本返回 null，不做猜测', () => {
    expect(parseAppLinkCard('今天天气怎么样')).toBeNull();
    expect(parseAppLinkCard('')).toBeNull();
  });

  it('缺竖线 / 缺右尖括号等畸形形式返回 null', () => {
    expect(parseAppLinkCard('<aiy_test:open|文案')).toBeNull();
    expect(parseAppLinkCard('<aiy_test:|文案>')).toBeNull();
    expect(parseAppLinkCard('aiy_test:open?ticket=x|文案')).toBeNull();
  });
});
