/**
 * 路径 → 命名路由 适配器（唯一入口）。
 *
 * 全仓只允许两种写法：
 *   1) `const go = useAppNavigate(); go('/chat/shisi')`
 *   2) `navigatePath(navigation, '/chat/shisi')`
 *
 * 禁止再写 `navigation.navigate('/chat/xxx')` —— React Navigation 认的是注册名，
 * 传路径字符串会抛错，被 catch 掉就变成「页面还没准备好」。
 */

import { useCallback, useContext } from 'react';
import { NavigationContext } from '@react-navigation/native';

export type Resolved = { name: string; params?: Record<string, unknown> };

/**
 * 安全解码 query 参数：`decodeURIComponent` 遇到畸形 `%`（如 `%ZZ`、残缺 `%E4%B8`）
 * 会抛 `URIError`，这里 try/catch 回落原串，保证导航解析不被坏参数打断。
 */
export function safeDecode(value: string): string {
  try {
    return decodeURIComponent(value);
  } catch {
    return value;
  }
}

/** 把 `/chat/xxx` 这类路径解析成 { name, params }；不认识的路径返回 null。 */
export function resolveRoute(path: string): Resolved | null {
  if (!path) return null;
  const clean = path.split('?')[0].replace(/\/+$/, '');
  const parts = clean.split('/').filter(Boolean);

  // Tab（微信四格：消息 / 角色 / 发现 / 我）
  if (parts.length === 1) {
    const tab = { messages: 'Messages', cast: 'Cast', discover: 'Discover', me: 'Me' }[
      parts[0].toLowerCase()
    ];
    if (tab) return { name: tab };
  }

  // 发现域：她的生活 / 她的日常（都是栈页）
  if (parts[0] === 'discover' && parts[1] === 'life') return { name: 'Life' };
  if (parts[0] === 'discover' && parts[1] === 'moments') return { name: 'Moments' };
  if (parts[0] === 'life') return { name: 'Life' };

  // /group/new 必须先于 /group/:id
  if (parts[0] === 'group' && parts[1] === 'new') return { name: 'CreateGroup' };
  if (parts[0] === 'group' && parts[1]) return { name: 'Group', params: { roomId: parts[1] } };
  if (parts[0] === 'chat' && parts[1]) return { name: 'Chat', params: { cid: parts[1] } };
  if (parts[0] === 'call' && parts[1]) return { name: 'Call', params: { cid: parts[1] } };
  if (parts[0] === 'video-call' && parts[1]) return { name: 'VideoCall', params: { cid: parts[1] } };
  if (parts[0] === 'video' && parts[1]) return { name: 'VideoCall', params: { cid: parts[1] } };
  if (parts[0] === 'cast' && parts[1] && parts[2] === 'assets')
    return { name: 'CastAssets', params: { cid: parts[1] } };
  if (parts[0] === 'cast' && parts[1]) return { name: 'CastProfile', params: { cid: parts[1] } };
  if (parts[0] === 'character' && parts[1] === 'new') return { name: 'CharacterNew' };
  if (parts[0] === 'me' && parts[1] === 'profile') return { name: 'MeProfile' };
  if (parts[0] === 'me' && parts[1] === 'insights') return { name: 'MeInsights' };
  if (parts[0] === 'me' && parts[1] === 'achievements') return { name: 'MeAchievements' };
  if (parts[0] === 'me' && parts[1] === 'diary') return { name: 'MeDiary' };
  if (parts[0] === 'world' && parts[1] === 'storyline') return { name: 'WorldStoryline' };
  if (parts[0] === 'world' && parts[1] === 'bible') return { name: 'WorldBible' };
  if (parts[0] === 'market') {
    const qIndex = path.indexOf('?');
    const params: Record<string, string> = {};
    if (qIndex >= 0) {
      path
        .slice(qIndex + 1)
        .split('&')
        .forEach((pair) => {
          const eq = pair.indexOf('=');
          if (eq > 0) params[pair.slice(0, eq)] = safeDecode(pair.slice(eq + 1));
        });
    }
    const navParams: Record<string, unknown> = {};
    if (params.q) navParams.q = params.q;
    if (params.item) navParams.itemId = params.item;
    return { name: 'Market', params: Object.keys(navParams).length ? navParams : undefined };
  }
  if (parts[0] === 'search') return { name: 'Search' };
  if (parts[0] === 'favorites') return { name: 'Favorites' };
  if (parts[0] === 'moments') return { name: 'Moments' };
  if (parts[0] === 'world' && parts[1] === 'today') return { name: 'Life' };
  if (parts[0] === 'settings' && parts[1] === 'plugins') return { name: 'Plugins' };
  if (parts[0] === 'settings' && parts[1] === 'memories') return { name: 'MemoryBank' };
  if (parts[0] === 'settings' && parts[1] === 'knowledge') return { name: 'KnowledgeBase' };
  if (parts[0] === 'settings' && parts[1] === 'account') {
    const sub = parts[2];
    if (sub === 'password') return { name: 'SettingsPassword' };
    if (sub === 'consent') return { name: 'SettingsConsent' };
    if (sub === 'export') return { name: 'SettingsExport' };
    if (sub === 'devices') return { name: 'SettingsDevices' };
    return { name: 'SettingsAccount' };
  }
  if (parts[0] === 'settings' && parts[1] === 'ai') return { name: 'SettingsAi' };
  if (parts[0] === 'settings' && parts[1] === 'voice-ai') return { name: 'SettingsVoiceAi' };
  if (parts[0] === 'settings' && parts[1] === 'diagnostics') return { name: 'SettingsDiagnostics' };
  if (parts[0] === 'settings' && parts[1] === 'feedback') return { name: 'SettingsFeedback' };
  if (parts[0] === 'settings' && parts[1] === 'about') return { name: 'SettingsAbout' };
  if (parts[0] === 'settings' && parts[1] === 'app-lock') return { name: 'SettingsAppLock' };
  if (parts[0] === 'settings' && parts[1] === 'device-sense') return { name: 'DeviceSense' };
  if (parts[0] === 'settings' && parts[1] === 'dsh-engine') return { name: 'DshEngine' };
  if (parts[0] === 'notices') return { name: 'Notices' };
  if (parts[0] === 'settings') return { name: 'Settings' };

  return null;
}

type NavLike = { navigate: (name: string, params?: Record<string, unknown>) => void };

/** 根导航引用：供 NavigationContainer 之外的浮层（桌宠）使用。 */
let rootNavigation: NavLike | null = null;

export function setRootNavigation(nav: NavLike | null): void {
  rootNavigation = nav;
}

/** 命令式调用（不在组件里时用）：返回是否导航成功。 */
export function navigatePath(navigation: NavLike, path: string): boolean {
  const resolved = resolveRoute(path);
  if (!resolved) return false;
  try {
    navigation.navigate(resolved.name, resolved.params);
    return true;
  } catch {
    return false;
  }
}

/** 组件外命令式跳转（客户端工具 / 浮层使用）：命中路由返回 true，否则 false。 */
export function navigateApp(path: string): boolean {
  const nav = rootNavigation;
  if (!nav) return false;
  return navigatePath(nav, path);
}

/** 组件内首选：`const go = useAppNavigate(); go('/chat/' + cid)`。
 *  根组件里、NavigationContainer 之外的浮层也能用（退回根导航引用）。 */
export function useAppNavigate(): (path: string, fallback?: () => void) => boolean {
  const navigation = useContext(NavigationContext) as NavLike | undefined;
  return useCallback(
    (path: string, fallback?: () => void) => {
      const nav = navigation ?? rootNavigation;
      if (!nav) {
        fallback?.();
        return false;
      }
      const ok = navigatePath(nav, path);
      if (!ok) fallback?.();
      return ok;
    },
    [navigation],
  );
}