/**
 * 聊天背景（1.8.0 · 聊天信息 → 设置当前聊天背景）。
 *
 * 只有浅色纸感预设：这是「纸间皮肤」的一部分，全 App 禁深色。每个预设等于在纸纹上
 * 叠一层极淡的纸色膜（wash），不换图片、不引入新素材，保证和既有气泡/纸纹关系不变。
 *
 * 选择结果按「用户 + 会话」持久化：本地落 threadPrefs，上行 /sync/threads 的
 * `background` 字段（服务端 app_v18_thread_prefs.background），跨设备 LWW 合并。
 */

export interface ChatBackgroundPreset {
  /** 持久化 id；'' 表示默认纸面（不叠膜） */
  id: string;
  name: string;
  /** 一句话说明，列表里展示 */
  hint: string;
  /** 叠在纸纹上的颜色（rgba，透明度很低） */
  wash: string;
}

export const CHAT_BACKGROUNDS: ChatBackgroundPreset[] = [
  { id: '', name: '默认米纸', hint: '和别的页面一致的纸面', wash: 'transparent' },
  { id: 'warm', name: '暖米', hint: '偏暖的旧纸色', wash: 'rgba(243, 232, 214, 0.55)' },
  { id: 'mist', name: '雾青', hint: '很淡的青灰，安静些', wash: 'rgba(226, 234, 231, 0.55)' },
  { id: 'ink', name: '淡墨', hint: '像纸上落了一点墨', wash: 'rgba(232, 231, 228, 0.6)' },
];

const BY_ID: Record<string, ChatBackgroundPreset> = Object.fromEntries(
  CHAT_BACKGROUNDS.map((p) => [p.id, p]),
);

/** 把持久化值解析成预设：未知 id 一律回落默认（不编造新背景）。 */
export function resolveChatBackground(id: string | null | undefined): ChatBackgroundPreset {
  const key = typeof id === 'string' ? id : '';
  return BY_ID[key] ?? CHAT_BACKGROUNDS[0];
}

/** 该背景要叠的膜颜色；默认背景返回 transparent，UI 可据此跳过渲染。 */
export function chatBackgroundWash(id: string | null | undefined): string {
  return resolveChatBackground(id).wash;
}

/** 是否是非默认背景（用于列表里显示「当前」）。 */
export function isCustomBackground(id: string | null | undefined): boolean {
  return resolveChatBackground(id).id !== '';
}