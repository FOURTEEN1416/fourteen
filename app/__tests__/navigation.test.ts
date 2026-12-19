/**
 * 导航真值表：底部四格 + 发现域路由 + 旧深链别名。
 *
 * 为什么值得单测：上一版「生活」占一个 Tab、朋友圈靠深链兜底，结果截图里
 * 09-moments 截出来还是生活页。这里把「路径 → 路由名」的映射钉死，
 * 谁再把 discover 改回 world、把 moments 只留深链，测试会直接红。
 */

import { resolveRoute } from '../src/navigation/appNavigate';

describe('底部 Tab 四格', () => {
  it.each([
    ['/messages', 'Messages'],
    ['/cast', 'Cast'],
    ['/discover', 'Discover'],
    ['/me', 'Me'],
  ])('%s → %s', (path, name) => {
    expect(resolveRoute(path)?.name).toBe(name);
  });

  it('「生活」不再是 Tab：/world 不再解析成 Tab', () => {
    expect(resolveRoute('/world')).toBeNull();
  });
});

describe('发现域（她的生活 / 她的日常 / 你们走过的时间）', () => {
  it('/discover/life → Life（栈页，带返回）', () => {
    expect(resolveRoute('/discover/life')?.name).toBe('Life');
  });

  it('/discover/moments → Moments（栈页）', () => {
    expect(resolveRoute('/discover/moments')?.name).toBe('Moments');
  });

  it('/discover/replay → WorldReplay（你们走过的时间）', () => {
    expect(resolveRoute('/discover/replay')?.name).toBe('WorldReplay');
  });

  it('旧路径 /world/replay 与 /replay 归到同一屏', () => {
    expect(resolveRoute('/world/replay')?.name).toBe('WorldReplay');
    expect(resolveRoute('/replay')?.name).toBe('WorldReplay');
  });

  it('旧路径 /moments 仍然可用（已发出去的深链不能断）', () => {
    expect(resolveRoute('/moments')?.name).toBe('Moments');
  });

  it('旧路径 /world/today 归到 Life，不再进旧「今天」屏', () => {
    expect(resolveRoute('/world/today')?.name).toBe('Life');
  });
});

describe('通话路由（语音 / 视频）', () => {
  it('/call/:cid → Call；/video-call/:cid 与 /video/:cid → VideoCall', () => {
    expect(resolveRoute('/call/c1')?.name).toBe('Call');
    expect(resolveRoute('/video-call/c1')?.name).toBe('VideoCall');
    expect(resolveRoute('/video/c1')?.name).toBe('VideoCall');
  });
});

describe('设置只有一条入口路径', () => {
  it('/settings → Settings', () => {
    expect(resolveRoute('/settings')?.name).toBe('Settings');
  });

  it('/me/profile → MeProfile（关于我编辑页）', () => {
    expect(resolveRoute('/me/profile')?.name).toBe('MeProfile');
  });

  it('/settings/app-lock → SettingsAppLock（应用锁设置页）', () => {
    expect(resolveRoute('/settings/app-lock')?.name).toBe('SettingsAppLock');
  });

  it('未知路径返回 null，不瞎跳', () => {
    expect(resolveRoute('/nope/nope')).toBeNull();
    expect(resolveRoute('')).toBeNull();
  });
});