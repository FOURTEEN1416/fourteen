/**
 * 桌宠全局状态（zustand）。
 *
 * 状态单一真源在本 store；持久化走 petPrefs（sqlite / LS 回落）。
 * 动作先本地生效（手感不等网络），再落库；落库失败不回滚内存，下次启动再补偿。
 */

import { create } from 'zustand';

import { DEFAULT_PET_PREFS, nextMood, pickLine, type PetPosition, type PetPrefs } from './petLogic';
import { loadPetPrefs, savePetPrefs } from './petPrefs';

interface PetStore {
  prefs: PetPrefs;
  /** 首次启动是否已从持久化读取完成 */
  hydrated: boolean;
  hydrate: () => Promise<void>;
  setEnabled: (v: boolean) => void;
  setMinimized: (v: boolean) => void;
  /** 循环到下一状态并抽一句短句 */
  cycleMood: () => void;
  say: (line: string) => void;
  setPosition: (p: PetPosition) => void;
  /** 关闭桌宠：总开关置关、清空气泡与收起态 */
  dismiss: () => void;
}

export const usePetStore = create<PetStore>((set, get) => ({
  prefs: DEFAULT_PET_PREFS,
  hydrated: false,

  hydrate: async () => {
    const prefs = await loadPetPrefs();
    set({ prefs, hydrated: true });
  },

  setEnabled: (v) => {
    const next = { ...get().prefs, enabled: v, minimized: v ? get().prefs.minimized : false };
    set({ prefs: next });
    void savePetPrefs(next).catch(() => undefined);
  },

  setMinimized: (v) => {
    const next = { ...get().prefs, minimized: v };
    set({ prefs: next });
    void savePetPrefs(next).catch(() => undefined);
  },

  cycleMood: () => {
    const mood = nextMood(get().prefs.mood);
    const line = pickLine(mood, Date.now());
    const next = { ...get().prefs, mood, line };
    set({ prefs: next });
    void savePetPrefs(next).catch(() => undefined);
  },

  say: (line) => {
    const next = { ...get().prefs, line };
    set({ prefs: next });
    void savePetPrefs(next).catch(() => undefined);
  },

  setPosition: (p) => {
    const next = { ...get().prefs, position: p };
    set({ prefs: next });
    void savePetPrefs(next).catch(() => undefined);
  },

  dismiss: () => {
    const next: PetPrefs = {
      ...get().prefs,
      enabled: false,
      minimized: false,
      line: '',
    };
    set({ prefs: next });
    void savePetPrefs(next).catch(() => undefined);
  },
}));
