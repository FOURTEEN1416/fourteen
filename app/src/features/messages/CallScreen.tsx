/**
 * 通话页：一句一停的语音轮次通话（transport=sse-voice）。
 * 文字 / 语音都可发起一轮：语音走 Composer 录音 → uploadMedia('voice') 落库 → callTurn 上送；
 * 服务端回文字（可附 TTS 音频，自动播放）。无 WebRTC / 视频入口。
 */

import React, { useEffect, useRef, useState } from 'react';
import { Pressable, ScrollView, StyleSheet, Text, View } from 'react-native';

import { callTurn, endCall, startCall, uploadMedia } from '../../api/appApi';
import { playBase64 } from '../../api/audio';
import { ErrorState, Loading, Screen } from '../../components/ui';
import type { CallSession, CallTurnResult } from '../../shared/contracts';
import { useTheme } from '../../theme/ThemeProvider';
import { radius, space } from '../../theme/tokens';
import { Composer } from './Composer';
import { MessageBubble } from './MessageBubble';
import type { ChatMessage } from './model';
import { genClientMsgId } from './model';
import { Waveform } from './Waveform';

/** 回复文本拆气泡：按换行切；无换行则整条作为单气泡 */
function splitReply(text: string): string[] {
  const parts = (text || '')
    .split(/\n+/)
    .map((s) => s.trim())
    .filter(Boolean);
  return parts.length > 0 ? parts : [text || ''];
}

export default function CallScreen({
  cid,
  title,
  onBack,
}: {
  cid: string;
  title: string;
  onBack: () => void;
}) {
  const { theme, type } = useTheme();

  const [session, setSession] = useState<CallSession | null>(null);
  const [turns, setTurns] = useState<ChatMessage[]>([]);
  const [input, setInput] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [ending, setEnding] = useState(false);

  const turnIndexRef = useRef(0);
  const callIdRef = useRef<string | null>(null);
  const endedRef = useRef(false);

  // 开通话会话；失败进错误态，可重试
  const openSession = async () => {
    setError(null);
    try {
      const sess = await startCall(cid, 'audio');
      callIdRef.current = sess.call_id;
      turnIndexRef.current = 0;
      setSession(sess);
    } catch (err) {
      setError(err instanceof Error ? err.message : '这通电话没拨出去');
    }
  };

  useEffect(() => {
    void openSession();
    return () => {
      // 离开页面时若仍在通话，静默挂断
      if (callIdRef.current && !endedRef.current) {
        endedRef.current = true;
        void endCall(callIdRef.current).catch(() => undefined);
      }
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [cid]);

  const baseMe = (): ChatMessage => ({
    key: genClientMsgId(),
    messageId: null,
    clientMsgId: null,
    sender: 'user',
    characterId: '',
    name: '我',
    bubbles: [],
    ts: 0,
    status: 'sent',
    emotionTag: '',
    replyTo: null,
    replySnippet: null,
    recalledAt: 0,
    recalledBy: '',
    mentions: [],
    streaming: false,
    messageType: 'text',
    mediaId: null,
    mediaMime: '',
    mediaDurationMs: 0,
    stickerId: null,
    voiceText: '',
    voice: null,
    localUri: null,
    localBase64: null,
  });

  const herReply = (result: CallTurnResult): ChatMessage => ({
    ...baseMe(),
    sender: 'character',
    characterId: cid,
    name: title,
    bubbles: splitReply(result.reply),
    emotionTag: result.emotion,
    voiceText: result.reply,
    voice: result.audio_base64
      ? { media_id: '', mime: result.mime, duration_ms: result.duration_ms }
      : null,
    localBase64: result.audio_base64
      ? `data:${result.mime};base64,${result.audio_base64}`
      : null,
  });

  const sendText = async () => {
    const trimmed = input.trim();
    if (!trimmed || busy || !callIdRef.current) return;
    setBusy(true);
    setError(null);
    setInput('');
    const mine: ChatMessage = {
      ...baseMe(),
      bubbles: [trimmed],
      voiceText: trimmed,
    };
    setTurns((prev) => [...prev, mine]);
    try {
      const result = await callTurn(callIdRef.current, {
        text: trimmed,
        turnIndex: turnIndexRef.current,
      });
      turnIndexRef.current += 1;
      setTurns((prev) => [...prev, herReply(result)]);
      if (result.audio_base64) playBase64(result.audio_base64, result.mime);
    } catch (err) {
      setError(err instanceof Error ? err.message : '这通电话信号有点差');
    } finally {
      setBusy(false);
    }
  };

  const sendVoice = async (base64: string, mime: string, durationMs: number) => {
    if (busy || !callIdRef.current) return;
    setBusy(true);
    setError(null);
    const localKey = genClientMsgId();
    const localUri = `data:${mime};base64,${base64}`;
    const mine: ChatMessage = {
      ...baseMe(),
      key: localKey,
      messageType: 'voice',
      status: 'pending',
      mediaMime: mime,
      mediaDurationMs: durationMs,
      localBase64: localUri,
      voiceText: '',
      bubbles: ['[语音]'],
    };
    setTurns((prev) => [...prev, mine]);
    try {
      const up = await uploadMedia('voice', base64, mime, durationMs);
      const result = await callTurn(callIdRef.current, {
        mediaId: up.media_id,
        durationMs: up.duration_ms,
        turnIndex: turnIndexRef.current,
      });
      turnIndexRef.current += 1;
      const transcript = result.transcript || '[语音]';
      setTurns((prev) =>
        prev.map((m) =>
          m.key === localKey
            ? {
                ...m,
                status: 'sent',
                mediaId: up.media_id,
                mediaMime: up.mime,
                mediaDurationMs: up.duration_ms,
                voiceText: transcript,
                bubbles: [transcript],
              }
            : m,
        ),
      );
      setTurns((prev) => [...prev, herReply(result)]);
      if (result.audio_base64) playBase64(result.audio_base64, result.mime);
    } catch (err) {
      setTurns((prev) =>
        prev.map((m) => (m.key === localKey ? { ...m, status: 'failed' } : m)),
      );
      setError(err instanceof Error ? err.message : '这条语音没送出去');
    } finally {
      setBusy(false);
    }
  };

  const hangUp = async () => {
    if (ending) return;
    setEnding(true);
    if (callIdRef.current && !endedRef.current) {
      endedRef.current = true;
      await endCall(callIdRef.current).catch(() => undefined);
    }
    onBack();
  };

  if (!session && !error) {
    return (
      <Screen paperCalm>
        <Loading label="正在接通…" />
      </Screen>
    );
  }

  if (error && !session) {
    return (
      <Screen paperCalm>
        <ErrorState message={error} onRetry={() => void openSession()} />
      </Screen>
    );
  }

  return (
    <Screen padded={false} paperCalm>
      <View style={styles.header}>
        <Pressable onPress={onBack} hitSlop={12} style={styles.back}>
          <Text style={[type.body, { color: theme.text }]}>‹</Text>
        </Pressable>
        <View style={{ flex: 1 }}>
          <Text style={[type.title, { color: theme.text }]} numberOfLines={1}>
            {title}
          </Text>
          <Text style={[type.meta, { color: theme.textDim }]}>语音通话 · 一句一停</Text>
        </View>
      </View>

      <ScrollView style={styles.list} contentContainerStyle={styles.listInner} keyboardShouldPersistTaps="handled">
        {turns.length === 0 ? (
          <Text style={[type.meta, { color: theme.textDim, textAlign: 'center', marginTop: space.xl }]}>
            拨通了，先说点什么吧
          </Text>
        ) : null}

        {turns.map((msg) => (
          <MessageBubble
            key={msg.key}
            kind="direct"
            msg={msg}
            showAvatar={false}
            showName={false}
            tail
            onLongPress={() => undefined}
            onRetry={() => undefined}
          />
        ))}

        {busy ? <Waveform label="她正在说话" /> : null}
        {error ? (
          <View style={[styles.banner, { borderColor: theme.danger }]}>
            <Text style={[type.meta, { color: theme.danger, flex: 1 }]}>{error}</Text>
          </View>
        ) : null}
      </ScrollView>

      <View style={styles.hangupRow}>
        <Pressable
          onPress={() => void hangUp()}
          style={[styles.hangup, { backgroundColor: theme.danger }]}
          hitSlop={10}
        >
          <Text style={[type.body, { color: '#FFFFFF' }]}>挂断</Text>
        </Pressable>
      </View>

      <Composer
        value={input}
        onChange={setInput}
        onSend={() => void sendText()}
        onPlus={() => undefined}
        reply={null}
        onClearReply={() => undefined}
        disabled={busy}
        sending={busy}
        direct
        onSendVoice={(base64, mime, durationMs) => void sendVoice(base64, mime, durationMs)}
        onRecordingError={(msg) => setError(msg)}
        hidePlus
      />
    </Screen>
  );
}

const styles = StyleSheet.create({
  header: {
    flexDirection: 'row',
    alignItems: 'center',
    paddingHorizontal: space.lg,
    paddingVertical: space.md,
    gap: space.sm,
  },
  back: { paddingRight: space.sm },
  list: { flex: 1 },
  listInner: { paddingHorizontal: space.lg, paddingVertical: space.md },
  banner: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: space.sm,
    marginHorizontal: space.lg,
    marginVertical: space.sm,
    padding: space.md,
    borderRadius: radius.md,
    borderWidth: StyleSheet.hairlineWidth,
  },
  hangupRow: { flexDirection: 'row', justifyContent: 'center', paddingVertical: space.sm },
  hangup: { paddingHorizontal: space.xxl, paddingVertical: 12, borderRadius: radius.pill },
});
