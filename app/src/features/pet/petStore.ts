/**
 * 桌宠全局状态（zustand）。
 *
 * 状态单一真源在本 store；持久化走 petPrefs（sqlite / LS 回落）。
 * 动作先本地生效（手感不等网络），再落库；落库失败不回滚内存，下次启动再补偿。
 */

import { create } from 'zustand';

import {
  DEFAULT_PET_PREFS,
  nextState,
  pickLine,
  type PetPosition,
  type PetPrefs,
  type PetState,
} from './petLogic';
import { loadPetPrefs, savePetPrefs } from './petPrefs';

interface PetStore {
  prefs: PetPrefs;
  /** 首次启动是否已从持久化读取完成 */
  hydrated: boolean;
  /** 桌宠面板是否打开：面板打开期间全局悬浮实例避让，只保留面板内舞台实例 */
  panelOpen: boolean;
  setPanelOpen: (v: boolean) => void;
  hydrate: () => Promise<void>;
  setEnabled: (v: boolean) => void;
  setMinimized: (v: boolean) => void;
  setState: (state: PetState) => void;
  /** 循环到下一状态并抽一句短句 */
  cycleState: () => void;
  say: (line: string) => void;
  setPosition: (p: PetPosition) => void;
  setSystemOverlay: (v: boolean) => void;
  /** 关闭桌宠：总开关置关、清空气泡与收起态 */
  dismiss: () => void;
}

export const usePetStore = create<PetStore>((set, get) => ({
  prefs: DEFAULT_PET_PREFS,
  hydrated: false,
  panelOpen: false,

  setPanelOpen: (v) => set({ panelOpen: v }),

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

  setState: (state) => {
    const next = { ...get().prefs, state };
    set({ prefs: next });
    void savePetPrefs(next).catch(() => undefined);
  },

  cycleState: () => {
    const state = nextState(get().prefs.state);
    const line = pickLine(state, Date.now());
    const next = { ...get().prefs, state, line };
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

  setSystemOverlay: (v) => {
    const next = { ...get().prefs, systemOverlay: v };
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
