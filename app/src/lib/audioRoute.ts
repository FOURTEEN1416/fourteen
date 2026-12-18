/**
 * 音频路由与焦点（P2-4 / P2-10）：听筒 / 外放切换 + 音频焦点。
 *
 * 基于 expo-audio 真实 API `setAudioModeAsync`：
 * - 外放：`shouldRouteThroughEarpiece = false`，`interruptionMode = 'doNotMix'` 抢占焦点；
 * - 听筒：`shouldRouteThroughEarpiece = true`；
 * - 播放结束 `restoreAfterPlayback()`：释放独占焦点，回落混音模式。
 *
 * 不可用（Web / 原生缺失）时静默降级，不抛未捕获异常。
 */

import { Platform } from 'react-native';

type AudioModeModule = {
  setAudioModeAsync: (mode: Record<string, unknown>) => Promise<void>;
};

let audioModule: AudioModeModule | null = null;
try {
  // eslint-disable-next-line @typescript-eslint/no-var-requires
  audioModule = require('expo-audio') as AudioModeModule;
} catch {
  audioModule = null;
}

/** 记录最近一次路由：true = 外放，false = 听筒。 */
let lastSpeaker: boolean | null = null;

export function lastRouteSpeaker(): boolean | null {
  return lastSpeaker;
}

/**
 * 切换听筒 / 外放。
 * @param on true 外放扬声器；false 听筒。
 */
export async function setSpeaker(on: boolean): Promise<void> {
  lastSpeaker = on;
  if (!audioModule || Platform.OS === 'web') return;
  try {
    await audioModule.setAudioModeAsync({
      playsInSilentMode: true,
      interruptionMode: 'doNotMix',
      allowsRecording: false,
      shouldPlayInBackground: false,
      shouldRouteThroughEarpiece: !on,
    });
  } catch {
    /* 音频模块不可用：路由保持系统默认 */
  }
}

/**
 * 播放结束后恢复：释放独占音频焦点，回落混音模式（不强制路由听筒/外放）。
 * 通话页挂断、语音消息播完后调用。
 */
export async function restoreAfterPlayback(): Promise<void> {
  lastSpeaker = null;
  if (!audioModule || Platform.OS === 'web') return;
  try {
    await audioModule.setAudioModeAsync({
      playsInSilentMode: true,
      interruptionMode: 'mixWithOthers',
      allowsRecording: false,
      shouldPlayInBackground: false,
      shouldRouteThroughEarpiece: false,
    });
  } catch {
    /* 恢复失败不阻断后续播放 */
  }
}
