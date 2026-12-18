/**
 * 聊天信息页的纯逻辑契约（1.8.0）。
 *
 * 覆盖三件事，都是页面上看得见的行为：
 * 1) 聊天背景预设解析：未知值一律回落默认纸面，默认不叠膜；
 * 2) 聊天页 ↔ 聊天信息页的一次性意图：取一次就清空，不会返回后重复触发；
 * 3) 线程偏好默认值与同步镜像：「提醒」默认开、背景默认空，镜像可同步读取。
 */

import { CHAT_BACKGROUNDS, chatBackgroundWash, isCustomBackground, resolveChatBackground } from '../src/lib/chatBackground';
import { consumeThreadIntents, requestThreadIntent } from '../src/features/messages/chatInfoBus';
import { DEFAULT_PREF, getPrefSync, primePrefs } from '../src/lib/threadPrefs';

describe('聊天背景预设', () => {
  it('四套浅色纸感预设，默认是空 id（不叠膜）', () => {
    expect(CHAT_BACKGROUNDS).toHaveLength(4);
    expect(CHAT_BACKGROUNDS[0].id).toBe('');
    expect(CHAT_BACKGROUNDS.every((p) => typeof p.name === 'string' && p.name.length > 0)).toBe(true);
  });

  it('未知 id 回落默认纸面，不编造新背景', () => {
    expect(resolveChatBackground('green-wechat').id).toBe('');
    expect(resolveChatBackground(undefined).name).toBe('默认米纸');
    expect(resolveChatBackground(null).id).toBe('');
  });

  it('默认背景的膜是 transparent，非默认返回具体颜色', () => {
    expect(chatBackgroundWash('')).toBe('transparent');
    expect(chatBackgroundWash('warm')).toMatch(/^rgba\(/);
    expect(isCustomBackground('warm')).toBe(true);
    expect(isCustomBackground('')).toBe(false);
  });
});

describe('聊天页意图通道', () => {
  it('写一次读一次，读完即清空', () => {
    requestThreadIntent('chat:shisi', 'search');
    expect(consumeThreadIntents('chat:shisi')).toEqual(['search']);
    expect(consumeThreadIntents('chat:shisi')).toEqual([]);
  });

  it('同一线程多个意图去重合并，线程之间不串', () => {
    requestThreadIntent('chat:a', 'search');
    requestThreadIntent('chat:a', 'reload');
    requestThreadIntent('chat:a', 'search');
    expect(consumeThreadIntents('chat:a').sort()).toEqual(['reload', 'search']);
    expect(consumeThreadIntents('chat:b')).toEqual([]);
  });

  it('空线程 id 不写不读', () => {
    requestThreadIntent('', 'search');
    expect(consumeThreadIntents('')).toEqual([]);
  });
});

describe('线程偏好默认值与镜像', () => {
  it('提醒默认开，背景默认空，置顶/免打扰默认关', () => {
    expect(DEFAULT_PREF).toEqual({
      pinned: false,
      muted: false,
      hidden: false,
      alert: true,
      background: '',
    });
  });

  it('未加载过的线程返回默认值，镜像写入后同步可读', () => {
    expect(getPrefSync('chat:unknown').alert).toBe(true);
    primePrefs({ 'chat:shisi': { ...DEFAULT_PREF, alert: false, background: 'warm', muted: true } });
    const pref = getPrefSync('chat:shisi');
    expect(pref.alert).toBe(false);
    expect(pref.background).toBe('warm');
    expect(pref.muted).toBe(true);
  });
});