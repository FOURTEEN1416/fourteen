/**
 * 通话页：一句一停的轮次通话（transport=sse-voice）。
 * 诚实标注：webrtc 恒为 false，输入是文字（无录音采集），服务端回 TTS 音频，
 * 不显示任何视频入口。
 */

import React, { useEffect, useRef, useState } from 'react';
import { Pressable, ScrollView, StyleSheet, Text, View } from 'react-native';

import { callTurn, endCall, startCall } from '../../api/appApi';
import { playBase64 } from '../../api/audio';
import { ErrorState, Loading, Screen } from '../../components/ui';
import type { CallSession } from '../../shared/contracts';
import { useTheme } from '../../theme/ThemeProvider';
import { radius, space } from '../../theme/tokens';
import { Composer } from './Composer';
import { MessageBubble } from './MessageBubble';
import type { ChatMessage } from './model';
import { Waveform } from './Waveform';

interface Turn {
  role: 'me' | 'her';
  text: string;
  emotion?: string;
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
  const [turns, setTurns] = useState<Turn[]>([]);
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

  const speakTurn = async () => {
    const trimmed = input.trim();
    if (!trimmed || busy || !callIdRef.current) return;
    setBusy(true);
    setError(null);
    setInput('');
    setTurns((prev) => [...prev, { role: 'me', text: trimmed }]);
    try {
      const result = await callTurn(callIdRef.current, trimmed, turnIndexRef.current);
      turnIndexRef.current += 1;
      setTurns((prev) => [...prev, { role: 'her', text: result.reply, emotion: result.emotion }]);
      if (result.audio_base64) playBase64(result.audio_base64, result.mime);
    } catch (err) {
      setError(err instanceof Error ? err.message : '这通电话信号有点差');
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

        {turns.map((t, index) => {
          const msg: ChatMessage = {
            key: `turn-${index}`,
            messageId: null,
            clientMsgId: null,
            sender: t.role === 'me' ? 'user' : 'character',
            characterId: t.role === 'me' ? '' : cid,
            name: t.role === 'me' ? '我' : title,
            bubbles: [t.text],
            ts: 0,
            status: 'sent',
            emotionTag: t.emotion ?? '',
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
            voiceText: t.text,
            voice: null,
            localUri: null,
            localBase64: null,
          };
          return (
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
          );
        })}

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
        onSend={() => void speakTurn()}
        onPlus={() => undefined}
        reply={null}
        onClearReply={() => undefined}
        disabled={busy}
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
