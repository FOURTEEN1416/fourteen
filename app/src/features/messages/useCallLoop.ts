/**
 * 通话自动循环 hook（语音 / 视频共用）。
 *
 * 状态机：接通 → 自动监听（本地 VAD）→ 录音结束上传 → 打开 SSE turn 流
 * → 按序播放 segment 短段 → 播完自动回到监听，形成无人值守多轮。
 *
 * 异常可恢复：上传 / ASR / 网络失败回到监听并给错误提示；静音只停采集，
 * 取消静音恢复监听；挂断 / 卸载时清理流、录音器、播放器与全部定时器。
 */

import { useCallback, useEffect, useRef, useState } from 'react';
import {
  createAudioPlayer,
  RecordingPresets,
  requestRecordingPermissionsAsync,
  setAudioModeAsync,
  useAudioRecorder,
  type AudioPlayer,
} from 'expo-audio';
import { readAsStringAsync, EncodingType } from 'expo-file-system/legacy';

import { callTurnStream, endCall, mediaUrl, startCall, uploadMedia } from '../../api/appApi';
import { authHeaders } from '../../api/client';
import type { CallSegment, CallStreamEvent } from '../../shared/contracts';
import { freshVadState, SEGMENT_GAP_MS, vadStep } from './callLoopUtils';

export type CallPhase =
  | 'connecting'
  | 'listening'
  | 'recording'
  | 'sending'
  | 'speaking'
  | 'error'
  | 'ended';

export interface CallLoopError {
  message: string;
  retryable: boolean;
}

export interface UseCallLoopOptions {
  cid: string;
  mode: 'audio' | 'video';
  onEnd?: () => void;
}

export interface CallLoop {
  phase: CallPhase;
  muted: boolean;
  speakerOn: boolean;
  herText: string;
  myText: string;
  totalMs: number;
  error: CallLoopError | null;
  start: () => Promise<void>;
  hangup: () => Promise<void>;
  toggleMute: () => void;
  toggleSpeaker: () => void;
  interrupt: () => void;
  sendText: (text: string) => void;
  retry: () => Promise<void>;
}

const POLL_INTERVAL_MS = 120;

const sleep = (ms: number) => new Promise<void>((resolve) => setTimeout(resolve, ms));

export function useCallLoop({ cid, mode, onEnd }: UseCallLoopOptions): CallLoop {
  const recorder = useAudioRecorder({ ...RecordingPresets.HIGH_QUALITY, isMeteringEnabled: true });

  const [phase, setPhaseState] = useState<CallPhase>('connecting');
  const [muted, setMuted] = useState(false);
  const [speakerOn, setSpeakerOn] = useState(true);
  const [herText, setHerText] = useState('');
  const [myText, setMyText] = useState('');
  const [totalMs, setTotalMs] = useState(0);
  const [error, setError] = useState<CallLoopError | null>(null);

  const endedRef = useRef(false);
  const callIdRef = useRef<string | null>(null);
  const mutedRef = useRef(false);
  const speakerRef = useRef(true);
  const phaseRef = useRef<CallPhase>('connecting');
  const streamRef = useRef<import('../../api/sse').StreamHandle | null>(null);
  const playerRef = useRef<AudioPlayer | null>(null);
  const playerSubRef = useRef<{ remove(): void } | null>(null);
  const pollRef = useRef<ReturnType<typeof setInterval> | null>(null);
  const elapsedRef = useRef<ReturnType<typeof setInterval> | null>(null);
  const timeoutsRef = useRef<Array<ReturnType<typeof setTimeout>>>([]);
  const queueRef = useRef<CallSegment[]>([]);
  const drainingRef = useRef(false);
  const gotSegmentsRef = useRef(false);
  const finishPlayRef = useRef<(() => void) | null>(null);
  const vadRef = useRef(freshVadState(0));
  const turnIndexRef = useRef(0);
  const onEndRef = useRef(onEnd);
  onEndRef.current = onEnd;

  const setPhase = useCallback((p: CallPhase) => {
    phaseRef.current = p;
    setPhaseState(p);
  }, []);

  const reportError = useCallback((message: string, retryable: boolean) => {
    setError({ message, retryable });
  }, []);

  const later = useCallback((fn: () => void, ms: number) => {
    const t = setTimeout(() => {
      fn();
    }, ms);
    timeoutsRef.current.push(t);
  }, []);

  const stopPlayer = useCallback(() => {
    // 先让正在等待段播放结束的 Promise 立即收口（打断/挂断不卡队列）
    const pending = finishPlayRef.current;
    finishPlayRef.current = null;
    if (pending) pending();
    if (playerSubRef.current) {
      try {
        playerSubRef.current.remove();
      } catch {
        /* 订阅已释放 */
      }
      playerSubRef.current = null;
    }
    if (playerRef.current) {
      try {
        playerRef.current.pause();
        playerRef.current.remove();
      } catch {
        /* 设备已释放 */
      }
      playerRef.current = null;
    }
  }, []);

  const clearPoll = useCallback(() => {
    if (pollRef.current) {
      clearInterval(pollRef.current);
      pollRef.current = null;
    }
  }, []);

  const playSegment = useCallback(
    (seg: CallSegment): Promise<void> =>
      new Promise((resolve) => {
        stopPlayer();
        const source = seg.audio_base64
          ? `data:${seg.mime};base64,${seg.audio_base64}`
          : mediaUrl(seg.media_id);
        const player = createAudioPlayer({
          uri: source,
          headers: seg.audio_base64 ? {} : authHeaders(),
        });
        playerRef.current = player;
        let settled = false;
        const finish = () => {
          if (settled) return;
          settled = true;
          clearTimeout(timer);
          if (finishPlayRef.current === finish) finishPlayRef.current = null;
          stopPlayer();
          resolve();
        };
        finishPlayRef.current = finish;
        const sub = player.addListener('playbackStatusUpdate', (status) => {
          if (status.didJustFinish) finish();
        });
        playerSubRef.current = sub;
        // 兜底：个别平台回调缺失时按时长 + 余量收口，不卡死队列
        const timer = setTimeout(finish, Math.max(seg.duration_ms, 1000) + 1000);
        player.play();
      }),
    [stopPlayer],
  );

  const drainQueue = useCallback(async () => {
    if (drainingRef.current) return;
    drainingRef.current = true;
    try {
      while (queueRef.current.length > 0) {
        if (endedRef.current) break;
        const seg = queueRef.current.shift();
        if (!seg) break;
        setHerText(seg.text);
        setPhase('speaking');
        await playSegment(seg);
        await sleep(SEGMENT_GAP_MS);
      }
    } finally {
      drainingRef.current = false;
      if (endedRef.current) return;
      if (mutedRef.current) setPhase('listening');
      else void beginListening();
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [playSegment, setPhase]);

  const beginListening = useCallback(async () => {
    if (endedRef.current || mutedRef.current) return;
    clearPoll();
    setPhase('listening');
    try {
      await recorder.stop().catch(() => undefined);
      await recorder.prepareToRecordAsync();
      recorder.record();
      queueRef.current = [];
      vadRef.current = freshVadState(Date.now());
      pollRef.current = setInterval(() => {
        if (endedRef.current) return;
        const status = recorder.getStatus();
        const now = Date.now();
        const { state, decision } = vadStep(vadRef.current, status.metering, now, POLL_INTERVAL_MS);
        vadRef.current = state;
        if (decision === 'stop' || decision === 'reset') {
          clearPoll();
          if (decision === 'reset') void beginListening();
          else void stopRecordingAndSend();
        }
      }, POLL_INTERVAL_MS);
    } catch (err) {
      reportError(err instanceof Error ? err.message : '监听没启动', true);
      later(() => {
        if (!endedRef.current && !mutedRef.current) void beginListening();
      }, 1200);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [recorder, clearPoll, later, setPhase]);

  const stopRecordingAndSend = useCallback(async () => {
    if (endedRef.current) return;
    setPhase('recording');
    let durationMs = 0;
    let uri: string | null = null;
    try {
      const status = recorder.getStatus();
      durationMs = status.durationMillis || 0;
      await recorder.stop();
      uri = recorder.uri ?? status.url;
    } catch {
      uri = null;
    }
    if (!uri || durationMs < 200) {
      void beginListening();
      return;
    }
    setPhase('sending');
    try {
      const base64 = await readAsStringAsync(uri, { encoding: EncodingType.Base64 });
      const up = await uploadMedia('voice', base64, 'audio/mp4', durationMs);
      openTurn({ mediaId: up.media_id, durationMs: up.duration_ms });
    } catch (err) {
      reportError(err instanceof Error ? err.message : '这条语音没送出去', true);
      later(() => {
        if (!endedRef.current && !mutedRef.current) void beginListening();
      }, 1200);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [recorder, beginListening, later, setPhase]);

  const handleEvent = useCallback(
    (ev: CallStreamEvent) => {
      if (endedRef.current) return;
      switch (ev.type) {
        case 'transcript':
          setError(null);
          setMyText(ev.text);
          setHerText('');
          break;
        case 'segment':
          gotSegmentsRef.current = true;
          queueRef.current.push({
            index: ev.index,
            text: ev.text,
            media_id: ev.media_id,
            mime: ev.mime,
            duration_ms: ev.duration_ms,
            audio_base64: ev.audio_base64,
          });
          void drainQueue();
          break;
        case 'done':
          // 只有整轮一个 segment 都没收到时才用 done.segments 兜底，否则会重复播一遍
          if (!gotSegmentsRef.current && queueRef.current.length === 0 && ev.segments?.length) {
            queueRef.current.push(...ev.segments);
          }
          if (!gotSegmentsRef.current && queueRef.current.length === 0) {
            setHerText(ev.reply);
          }
          void drainQueue();
          break;
        case 'error':
          setPhase('error');
          reportError(ev.detail || '通话信号有点差', ev.retryable ?? true);
          stopPlayer();
          queueRef.current = [];
          if (ev.retryable ?? true) {
            later(() => {
              if (!endedRef.current && !mutedRef.current) void beginListening();
            }, 1200);
          }
          break;
      }
    },
    [drainQueue, stopPlayer, later, beginListening, setPhase],
  );

  const openTurn = useCallback(
    (args: { text?: string; mediaId?: string; durationMs?: number }) => {
      if (endedRef.current || !callIdRef.current) return;
      streamRef.current?.abort();
      gotSegmentsRef.current = false;
      queueRef.current = [];
      setError(null);
      streamRef.current = callTurnStream(
        callIdRef.current,
        { ...args, turnIndex: turnIndexRef.current },
        handleEvent,
        (err) => {
          reportError(err instanceof Error ? err.message : '通话信号有点差', true);
          stopPlayer();
          queueRef.current = [];
          later(() => {
            if (!endedRef.current && !mutedRef.current) void beginListening();
          }, 1200);
        },
      );
      turnIndexRef.current += 1;
    },
    [handleEvent, reportError, stopPlayer, later, beginListening],
  );

  const start = useCallback(async () => {
    setError(null);
    setPhase('connecting');
    try {
      const perm = await requestRecordingPermissionsAsync();
      if (!perm.granted) throw new Error('需要麦克风权限才能通话');
      await setAudioModeAsync({
        allowsRecording: true,
        interruptionMode: 'doNotMix',
        shouldPlayInBackground: true,
        shouldRouteThroughEarpiece: !speakerRef.current,
      });
      const sess = await startCall(cid, mode);
      callIdRef.current = sess.call_id;
      if (elapsedRef.current) clearInterval(elapsedRef.current);
      elapsedRef.current = setInterval(() => setTotalMs((v) => v + 1000), 1000);
      void beginListening();
    } catch (err) {
      reportError(err instanceof Error ? err.message : '这通电话没拨出去', true);
      setPhase('error');
    }
  }, [cid, mode, beginListening, setPhase]);

  const retry = useCallback(async () => {
    if (endedRef.current) return;
    setError(null);
    if (callIdRef.current) {
      if (!mutedRef.current) {
        setPhase('listening');
        await beginListening();
      }
      return;
    }
    await start();
  }, [start, beginListening, setPhase]);

  const hangup = useCallback(async () => {
    if (endedRef.current) return;
    endedRef.current = true;
    streamRef.current?.abort();
    clearPoll();
    stopPlayer();
    queueRef.current = [];
    try {
      await recorder.stop();
    } catch {
      /* 已释放 */
    }
    if (elapsedRef.current) {
      clearInterval(elapsedRef.current);
      elapsedRef.current = null;
    }
    if (callIdRef.current) {
      await endCall(callIdRef.current).catch(() => undefined);
    }
    setPhase('ended');
    onEndRef.current?.();
  }, [recorder, clearPoll, stopPlayer, setPhase]);

  const toggleMute = useCallback(() => {
    const next = !mutedRef.current;
    mutedRef.current = next;
    setMuted(next);
    if (next) {
      clearPoll();
      void recorder.stop().catch(() => undefined);
    } else if (!endedRef.current) {
      void beginListening();
    }
  }, [recorder, clearPoll, beginListening]);

  const toggleSpeaker = useCallback(() => {
    const next = !speakerRef.current;
    speakerRef.current = next;
    setSpeakerOn(next);
    void setAudioModeAsync({
      allowsRecording: true,
      shouldRouteThroughEarpiece: !next,
    }).catch(() => undefined);
    if (playerRef.current) playerRef.current.volume = next ? 1 : 0.6;
  }, []);

  const interrupt = useCallback(() => {
    if (endedRef.current) return;
    streamRef.current?.abort();
    stopPlayer();
    queueRef.current = [];
    // 正在 drainQueue 时由它的 finally 统一回到监听；否则立即监听
    if (!drainingRef.current && !mutedRef.current) void beginListening();
  }, [stopPlayer, beginListening]);

  const sendText = useCallback(
    (text: string) => {
      const trimmed = text.trim();
      if (!trimmed || endedRef.current) return;
      clearPoll();
      void recorder.stop().catch(() => undefined);
      stopPlayer();
      queueRef.current = [];
      setMyText(trimmed);
      openTurn({ text: trimmed });
    },
    [recorder, clearPoll, stopPlayer, openTurn],
  );

  // 卸载：清理流 / 录音器 / 播放器 / 定时器，防泄漏
  useEffect(() => {
    return () => {
      endedRef.current = true;
      streamRef.current?.abort();
      clearPoll();
      stopPlayer();
      queueRef.current = [];
      timeoutsRef.current.forEach((t) => clearTimeout(t));
      timeoutsRef.current = [];
      if (elapsedRef.current) clearInterval(elapsedRef.current);
      try {
        recorder.stop();
      } catch {
        /* 已释放 */
      }
    };
  }, [recorder, clearPoll, stopPlayer]);

  return {
    phase,
    muted,
    speakerOn,
    herText,
    myText,
    totalMs,
    error,
    start,
    hangup,
    toggleMute,
    toggleSpeaker,
    interrupt,
    sendText,
    retry,
  };
}
