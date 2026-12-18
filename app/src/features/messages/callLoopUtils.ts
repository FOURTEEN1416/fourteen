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
  /** 环境底噪估计（dB）：首帧采样初始化，只在静音时向下修正；阈值随之上浮，避免恒定底噪被当人声 */
  noiseFloorDb?: number | null;
}

export type VadDecision = 'continue' | 'stop' | 'reset';

export function freshVadState(now: number): VadState {
  return { startedAt: now, speakingMs: 0, silentMs: 0, hasSpoken: false, noiseFloorDb: null };
}

/** 有效电平下限：录音器刚启动会返回 -160dB 之类无效值，不参与底噪估计 */
const MIN_VALID_METERING_DB = -80;
/** 首帧底噪上限：避免首帧恰好是人声时把阈值抬得过高，按 -15dB 起步 */
const MAX_INITIAL_FLOOR_DB = -15;
/** 底噪平滑系数：每帧向当前无声电平靠拢，避免单帧尖峰污染底噪 */
const FLOOR_SMOOTHING = 0.08;
/** 人声相对底噪的最小裕量（dB） */
const VOICE_MARGIN_DB = 6;

/** 动态人声阈值：底噪高（嘈杂环境 / 模拟器）时阈值随底噪上浮；安静环境仍用 -36dB */
export function voiceThresholdDb(noiseFloorDb?: number | null): number {
  if (typeof noiseFloorDb !== 'number' || !Number.isFinite(noiseFloorDb)) return VAD_THRESHOLD_DB;
  return Math.min(-2, Math.max(VAD_THRESHOLD_DB, noiseFloorDb + VOICE_MARGIN_DB));
}

/** metering 是否达到人声水平；缺失（未开 metering / 平台不支持）按无声处理 */
export function meteringIsVoice(metering: number | undefined | null, noiseFloorDb?: number | null): boolean {
  return (
    typeof metering === 'number' &&
    Number.isFinite(metering) &&
    metering > voiceThresholdDb(noiseFloorDb)
  );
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
  const finite = typeof metering === 'number' && Number.isFinite(metering);
  const rawLevel = finite ? (metering as number) : null;
  const level = rawLevel !== null && rawLevel > MIN_VALID_METERING_DB ? rawLevel : null;
  const prevFloor = typeof prev.noiseFloorDb === 'number' ? prev.noiseFloorDb : null;
  let baseFloor = level !== null && prevFloor === null ? Math.min(level, MAX_INITIAL_FLOOR_DB) : prevFloor;
  const voice = level !== null && meteringIsVoice(level, baseFloor);
  let noiseFloorDb = baseFloor;
  if (level !== null && baseFloor !== null && !voice) {
    noiseFloorDb = baseFloor + (level - baseFloor) * FLOOR_SMOOTHING;
  }
  const next: VadState = {
    startedAt: prev.startedAt,
    speakingMs: prev.speakingMs + (voice ? intervalMs : 0),
    silentMs: voice ? 0 : prev.silentMs + intervalMs,
    hasSpoken: prev.hasSpoken || voice,
    noiseFloorDb,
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
