/**
 * 音频播放：base64 / 鉴权 URL → expo-audio 播放；同一时刻只播一条。
 * 1.6.0 起新增 playSegmentQueue 供分段短语音顺序播放；引擎恒为服务端 MiMo（L6），App 不做本地合成。
 */

import { createAudioPlayer, type AudioPlayer } from 'expo-audio';

let current: AudioPlayer | null = null;

function stopCurrent(): void {
  queueAborted = true;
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

export interface QueuedSegment {
  audio_base64: string;
  mime: string;
  duration_ms: number;
}

/** 队列中断标记：stopCurrent() 时置位，正在排队的短段不再接续播放 */
let queueAborted = false;

/**
 * 顺序播放一组语音短段：段间留 gapMs 停顿；任一播放器回调缺失时按时长 + 余量兜底收口。
 * 同一时刻只播一条，中途调用 stopPlayback() 即可中断队列。
 */
export function playSegmentQueue(segments: QueuedSegment[], gapMs = 180): Promise<void> {
  stopCurrent();
  queueAborted = false;
  const sleep = (ms: number) => new Promise<void>((resolve) => setTimeout(resolve, ms));
  const run = async (): Promise<void> => {
    for (const seg of segments) {
      if (queueAborted) return;
      await new Promise<void>((resolve) => {
        const player = createAudioPlayer({ uri: `data:${seg.mime};base64,${seg.audio_base64}` });
        current = player;
        let settled = false;
        const finish = () => {
          if (settled) return;
          settled = true;
          clearTimeout(timer);
          try {
            player.pause();
            player.remove();
          } catch {
            /* 设备已释放 */
          }
          if (current === player) current = null;
          resolve();
        };
        player.addListener('playbackStatusUpdate', (status) => {
          if (status.didJustFinish) finish();
        });
        const timer = setTimeout(finish, Math.max(seg.duration_ms, 1000) + 1000);
        player.play();
      });
      await sleep(gapMs);
    }
  };
  return run();
}

/** 外部停止入口：若正在播放则停掉并释放。 */
export function stopIfPlaying(): void {
  stopCurrent();
}

export function isSpeaking(): boolean {
  return current !== null;
}
