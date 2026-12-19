/**
 * 全局状态（冻结骨架）：身份 + bootstrap + 偏好。
 * 页面只读这里，写操作走 api/*，不在这里塞业务逻辑。
 */

import { create } from 'zustand';

import {
  ApiError,
  acceptConsent,
  bootstrap as fetchBootstrap,
  clearTokens,
  hasToken,
  loadSession,
  login as apiLogin,
  registerAccount,
  logout as apiLogout,
  refreshBaseUrl,
} from '../api/client';
import { loadApiBase } from '../api/base';
import { getSettings as apiGetSettings, putSettings as apiPutSettings } from '../api/appApi';
import { hydrateSessions } from '../lib/threadSessions';
import type { AppSettings, Bootstrap, FeatureFlags } from '../shared/contracts';

export type SessionStatus = 'boot' | 'login' | 'consent' | 'ready' | 'offline';

interface AppState {
  status: SessionStatus;
  boot: Bootstrap | null;
  agreementVersion: string;
  settings: AppSettings;
  features: FeatureFlags;
  lastError: string | null;
  lastSyncAt: number;
  /** 本次会话内本地设置是否被改过（启动水合远端时不覆盖已改动的本地值）。 */
  settingsDirty: boolean;

  start: () => Promise<void>;
  login: (loginId: string, password: string) => Promise<void>;
  register: (input: {
    email: string;
    username: string;
    password: string;
    displayName: string;
  }) => Promise<void>;
  finishConsent: () => Promise<void>;
  refresh: () => Promise<void>;
  logout: () => Promise<void>;
  updateSettings: (patch: Partial<AppSettings>) => void;
  setStatus: (s: SessionStatus) => void;
}

const DEFAULT_FEATURES: FeatureFlags = {
  voice: false,
  group: false,
  push: false,
  calls: false,
  webrtc: false,
};

const DEFAULT_SETTINGS: AppSettings = {
  theme: 'daylight',
  font_scale: 1,
  reduce_motion: false,
  notifications_enabled: true,
  language: 'zh',
};

/** 旧版本持久化的「墨色(ink)」夜间主题已下线：读到一律回落浅色 daylight，任何入口都进不了深色页。 */
function normalizeTheme(theme: string | undefined): AppSettings['theme'] {
  return theme === 'paper' ? 'paper' : 'daylight';
}

export const useApp = create<AppState>((set, get) => ({
  status: 'boot',
  boot: null,
  agreementVersion: '1.0.0',
  settings: DEFAULT_SETTINGS,
  features: DEFAULT_FEATURES,
  lastError: null,
  lastSyncAt: 0,
  settingsDirty: false,

  start: async () => {
    set({ status: 'boot', lastError: null });
    await loadApiBase();
    refreshBaseUrl();
    const ok = await loadSession();
    if (!ok || !hasToken()) {
      set({ status: 'login' });
      return;
    }
    await get().refresh();
  },

  login: async (loginId, password) => {
    try {
      const data = await apiLogin(loginId, password);
      set({ agreementVersion: data.agreement_version || '1.0.0' });
      if (data.needs_consent) {
        set({ status: 'consent' });
        return;
      }
      await get().refresh();
    } catch (err) {
      const e = err as ApiError;
      set({ status: 'login', lastError: e.message });
      throw err;
    }
  },

  register: async ({ email, username, password, displayName }) => {
    try {
      const data = await registerAccount({
        email,
        username,
        password,
        display_name: displayName,
      });
      set({ agreementVersion: data.agreement_version || '1.0.0' });
      if (data.needs_consent) {
        set({ status: 'consent' });
        return;
      }
      await get().refresh();
    } catch (err) {
      const e = err as ApiError;
      set({ status: 'login', lastError: e.message });
      throw err;
    }
  },

  finishConsent: async () => {
    await acceptConsent(get().agreementVersion);
    await get().refresh();
  },

  refresh: async () => {
    try {
      const data = await fetchBootstrap();
      // P0-1/B03：把服务端下发的线程 session 落本地，发消息时带上，
      // 否则每轮都换会话 = 失忆（1.2.0 最致命的缺陷）。
      try {
        await hydrateSessions(data.threads);
      } catch {
        /* 本地落盘失败不影响主流程：下次打开会重新 hydrate */
      }
      const rawSettings = { ...DEFAULT_SETTINGS, ...(data as any).settings };
      const settings = { ...rawSettings, theme: normalizeTheme(rawSettings.theme) };
      set({
        boot: data,
        features: data.features,
        agreementVersion: data.agreement_version || '1.0.0',
        status: data.needs_consent ? 'consent' : 'ready',
        settings,
        lastSyncAt: Date.now(),
        lastError: null,
      });
      // bootstrap 不下发应用级偏好：启动后单独 GET /me/settings 合并。
      // 非阻塞；本地本次会话已改过（settingsDirty）则不被远端覆盖，远端不可用静默保留本地默认。
      void apiGetSettings()
        .then((remote) => {
          if (get().settingsDirty) return;
          // 远端缺省（undefined）的字段不覆盖本地，只合并服务端明确下发的值。
          const remoteDefined = Object.fromEntries(
            Object.entries(remote).filter(([, v]) => v !== undefined),
          );
          const merged = {
            ...get().settings,
            ...remoteDefined,
            theme: normalizeTheme(remote.theme ?? get().settings.theme),
          };
          set({ settings: merged, lastSyncAt: Date.now() });
        })
        .catch(() => undefined);
    } catch (err) {
      const e = err as ApiError;
      if (e.code === 'APP_AUTH_REQUIRED') {
        await clearTokens();
        set({ status: 'login' });
        return;
      }
      // 有缓存快照时进离线态，不把用户踢回登录
      if (get().boot) set({ status: 'offline', lastError: e.message });
      else set({ status: 'login', lastError: e.message });
    }
  },

  logout: async () => {
    await apiLogout();
    set({ status: 'login', boot: null, lastSyncAt: 0 });
  },

  updateSettings: (patch) => {
    const prev = get().settings;
    const next = { ...prev, ...patch, theme: normalizeTheme(patch.theme) };
    // 先本地生效（开关手感不能等网络），再落库；落库失败回滚，避免「看起来开了其实没存」。
    set({ settings: next, settingsDirty: true });
    void apiPutSettings(next)
      .then((server) =>
        set({ settings: { ...get().settings, ...server, theme: normalizeTheme(server.theme) } }),
      )
      .catch(() => set({ settings: prev, settingsDirty: false }));
  },

  setStatus: (s) => set({ status: s }),
}));

export function activeCharacterId(): string {
  const boot = useApp.getState().boot;
  return boot?.active_character_id || boot?.characters?.[0]?.id || '';
}
