/**
 * 音频播放（冻结）：base64 WAV → 播放；同一时刻只播一条。
 * 引擎恒为服务端 MiMo（L6），App 不做本地合成。
 */

import { createAudioPlayer, type AudioPlayer } from 'expo-audio';

let current: AudioPlayer | null = null;

function stopCurrent(): void {
  if (!current) return;
  try {
    current.pause();
    current.remove();
  } catch {
    /* 设备已释放 */
  }
  current = null;
}

export function playBase64(base64: string, mime = 'audio/wav'): AudioPlayer {
  stopCurrent();
  const player = createAudioPlayer({ uri: `data:${mime};base64,${base64}` });
  current = player;
  player.play();
  return player;
}

export function stopPlayback(): void {
  stopCurrent();
}

export function isSpeaking(): boolean {
  return current !== null;
}
