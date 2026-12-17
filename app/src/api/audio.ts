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

/** 播放带鉴权头的远程媒体（/media/{id}）；同一时刻只播一条。 */
export function playUrl(url: string, headers?: Record<string, string>): AudioPlayer {
  stopCurrent();
  const player = createAudioPlayer({ uri: url, headers: headers ?? {} });
  current = player;
  player.play();
  return player;
}

export function stopPlayback(): void {
  stopCurrent();
}

/** 外部停止入口：若正在播放则停掉并释放。 */
export function stopIfPlaying(): void {
  stopCurrent();
}

export function isSpeaking(): boolean {
  return current !== null;
}
