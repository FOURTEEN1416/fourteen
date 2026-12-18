/**
 * 通话循环纯函数工具（VAD 判定 / 计时格式化 / 段队列归一化）。
 * 不依赖原生模块，可直接单测；状态机编排见 useCallLoop。
 */

/** 有声阈值：metering 大于该值（dB，越接近 0 越大）判为人声。MuMu 实测人声约 -22，环境 -28~-40 */
export const VAD_THRESHOLD_DB = -36;
/** 本句有声最短时长（ms）：短于不判为一句，避免误触发 */
export const VAD_SPEAKING_MIN_MS = 300;
/** 说完后静音持续多久（ms）判定一句结束 */
export const VAD_SILENCE_STOP_MS = 700;
/** 单句录音上限（ms）：到点自动停 */
export const VAD_MAX_RECORD_MS = 15_000;
/** 一直无声多久（ms）重置一次监听（刷新录音器 / 会话预热） */
export const VAD_SILENT_RESET_MS = 12_000;
/** 相邻语音短段播放间隔（ms） */
export const SEGMENT_GAP_MS = 200;

/** 单轮轮次内 VAD 累积状态 */
export interface VadState {
  startedAt: number;
  /** 累计有声时长（ms） */
  speakingMs: number;
  /** 当前连续静音时长（ms） */
  silentMs: number;
  /** 本轮是否已经出现过人声 */
  hasSpoken: boolean;
}

export type VadDecision = 'continue' | 'stop' | 'reset';

export function freshVadState(now: number): VadState {
  return { startedAt: now, speakingMs: 0, silentMs: 0, hasSpoken: false };
}

/** metering 是否达到人声水平；缺失（未开 metering / 平台不支持）按无声处理 */
export function meteringIsVoice(metering: number | undefined | null): boolean {
  return typeof metering === 'number' && Number.isFinite(metering) && metering > VAD_THRESHOLD_DB;
}

/**
 * 推进一步 VAD。
 * @param prev 上一步状态
 * @param metering 本次轮询的录音电平
 * @param now 当前时间戳（ms）
 * @param intervalMs 距上一步的间隔（ms）
 */
export function vadStep(
  prev: VadState,
  metering: number | undefined | null,
  now: number,
  intervalMs: number,
): { state: VadState; decision: VadDecision } {
  const voice = meteringIsVoice(metering);
  const next: VadState = {
    startedAt: prev.startedAt,
    speakingMs: prev.speakingMs + (voice ? intervalMs : 0),
    silentMs: voice ? 0 : prev.silentMs + intervalMs,
    hasSpoken: prev.hasSpoken || voice,
  };
  const durationMs = now - prev.startedAt;

  if (durationMs >= VAD_MAX_RECORD_MS) {
    return { state: next, decision: 'stop' };
  }
  if (next.hasSpoken && next.speakingMs >= VAD_SPEAKING_MIN_MS && next.silentMs >= VAD_SILENCE_STOP_MS) {
    return { state: next, decision: 'stop' };
  }
  if (!next.hasSpoken && durationMs >= VAD_SILENT_RESET_MS) {
    return { state: next, decision: 'reset' };
  }
  return { state: next, decision: 'continue' };
}

/** 总时长 → mm:ss（不足 1 分钟 mm=00） */
export function formatClock(totalMs: number): string {
  const total = Math.max(0, Math.floor(totalMs / 1000));
  const mm = Math.floor(total / 60);
  const ss = total % 60;
  return `${String(mm).padStart(2, '0')}:${String(ss).padStart(2, '0')}`;
}

/** 段序号归一化：缺失 / 乱序时按传入顺序补齐 index，便于队列顺序播放 */
export function normalizeSegments<T extends { index: number }>(segments: T[]): T[] {
  return [...segments].sort((a, b) => a.index - b.index);
}
