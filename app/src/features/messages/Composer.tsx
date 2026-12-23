/**
 * 统一输入栏（单聊 / 多人共用）。
 *
 * - 文本输入 + 加号面板入口 + 发送键；输入为空时右侧为麦克风，点击进入录音条；
 * - 录音：expo-audio recorder（HIGH_QUALITY / m4a），权限拒绝给提示；时长 <1s 不发送；
 * - 有引用时输入框上方出现引用条：「回复 谁：摘要」+ 关闭；
 * - 草稿：未发送内容存模块级 Map，key 由 draftKey（一般传会话 id）给出，切走再回来回填。
 */

import React, { useEffect, useRef, useState } from 'react';
import {
  Platform,
  Pressable,
  StyleSheet,
  Text,
  TextInput,
  View,
} from 'react-native';
import { Ionicons } from '@expo/vector-icons';
import {
  RecordingPresets,
  requestRecordingPermissionsAsync,
  setAudioModeAsync,
  useAudioRecorder,
} from 'expo-audio';
import { readAsStringAsync, EncodingType } from 'expo-file-system/legacy';

import { useTheme } from '../../theme/ThemeProvider';
import { cover, FONT_SCALE_CAP, radius, space, touch } from '../../theme/tokens';
import { success as hapticSuccess } from '../../lib/haptics';
import { clearThreadSyncTimer, fetchServerThreads, queueThreadSync } from '../../lib/syncPrefs';
import { AtPicker, mentionTag, type AtMember } from './AtPicker';

/** 模块级草稿表：key = draftKey，value = 未发送文本。 */
const drafts = new Map<string, string>();

const MAX_LINES = 5;
const LINE_HEIGHT = 22;
const INPUT_VERTICAL_PAD = 8;
const MAX_INPUT_HEIGHT = MAX_LINES * LINE_HEIGHT + INPUT_VERTICAL_PAD * 2;

/** 最短录音时长（秒）；低于此值不允许发送 */
const MIN_VOICE_SEC = 1;

export interface ReplyDraft {
  name: string;
  snippet: string;
}

export interface ComposerProps {
  value: string;
  onChange: (text: string) => void;
  onSend: () => void;
  onPlus: () => void;
  reply: ReplyDraft | null;
  onClearReply: () => void;
  disabled?: boolean;
  placeholder?: string;
  sending?: boolean;
  draftKey?: string;
  hidePlus?: boolean;
  /** 仅单聊开放语音；多人会话麦克风入口给提示 */
  direct?: boolean;
  /** 发送录音：base64（不含 data: 前缀）、mime、时长毫秒 */
  onSendVoice?: (base64: string, mime: string, durationMs: number) => void;
  /** 录音 / 权限失败提示 */
  onRecordingError?: (message: string) => void;
  /** 多人会话可 @ 的成员（有值才出现 @ 入口） */
  atMembers?: AtMember[];
  /** 选中成员：调用方把 character_id 记进 mentions，随消息一起上行 */
  onMention?: (member: AtMember) => void;
}

interface WebKeyEvent {
  key?: string;
  shiftKey?: boolean;
  preventDefault: () => void;
}

export function Composer({
  value,
  onChange,
  onSend,
  onPlus,
  reply,
  onClearReply,
  disabled,
  placeholder,
  sending,
  draftKey,
  hidePlus,
  direct = true,
  onSendVoice,
  onRecordingError,
  atMembers,
  onMention,
}: ComposerProps) {
  const { theme, type } = useTheme();
  const restoredRef = useRef(false);

  const recorder = useAudioRecorder(RecordingPresets.HIGH_QUALITY);
  const [recording, setRecording] = useState(false);
  const [seconds, setSeconds] = useState(0);
  const [busy, setBusy] = useState(false);
  const [atOpen, setAtOpen] = useState(false);
  const timerRef = useRef<ReturnType<typeof setInterval> | null>(null);
  const canAt = Boolean(atMembers && atMembers.length > 0);

  const canSend = value.trim().length > 0 && !disabled && !sending;
  const lineCount = Math.max(
    1,
    Math.min(MAX_LINES, value.split('\n').length + Math.floor(value.length / 24)),
  );
  const inputHeight = 40 + (lineCount - 1) * LINE_HEIGHT;

  // 回来时回填草稿：本地优先，本地没有则取服务端草稿（跨端）。
  useEffect(() => {
    if (!draftKey || restoredRef.current) return;
    const saved = drafts.get(draftKey);
    if (saved != null) {
      restoredRef.current = true;
      onChange(saved);
      return;
    }
    restoredRef.current = true;
    void fetchServerThreads()
      .then((rows) => {
        const remote = rows.find((r) => r.thread_id === draftKey)?.draft ?? '';
        if (remote) onChange(remote);
      })
      .catch(() => undefined);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [draftKey]);

  // 卸载时停掉录音并释放定时器；recorder 由 hook 生命周期回收。
  useEffect(() => {
    return () => {
      if (timerRef.current) clearInterval(timerRef.current);
      if (draftKey) clearThreadSyncTimer(draftKey);
      try {
        recorder.stop();
      } catch {
        /* 设备已释放 */
      }
    };
  }, [recorder, draftKey]);

  const startRecording = async () => {
    if (busy || recording || disabled) return;
    setBusy(true);
    try {
      const perm = await requestRecordingPermissionsAsync();
      if (!perm.granted) {
        onRecordingError?.('需要麦克风权限才能发语音');
        return;
      }
      await setAudioModeAsync({ allowsRecording: true });
      await recorder.prepareToRecordAsync();
      recorder.record();
      setRecording(true);
      setSeconds(0);
      timerRef.current = setInterval(() => setSeconds((s) => s + 1), 1000);
    } catch (err) {
      onRecordingError?.(err instanceof Error ? err.message : '录音没启动');
    } finally {
      setBusy(false);
    }
  };

  const stopRecording = async (send: boolean) => {
    if (!recording || busy) return;
    setBusy(true);
    try {
      // 时长必须在 stop() 之前读：stop 之后 currentTime 会归零，导致 <1s 误判。
      const status = recorder.getStatus();
      const durationSec = Math.max(
        (status?.durationMillis ?? 0) / 1000,
        recorder.currentTime || 0,
        seconds,
      );
      await recorder.stop();
      if (timerRef.current) {
        clearInterval(timerRef.current);
        timerRef.current = null;
      }
      const uri = recorder.uri;
      setRecording(false);
      setSeconds(0);
      if (!send) return;
      if (!uri || durationSec < MIN_VOICE_SEC) {
        onRecordingError?.('录音太短了，再按一会儿');
        return;
      }
      const base64 = await readAsStringAsync(uri, { encoding: EncodingType.Base64 });
      void hapticSuccess();
      onSendVoice?.(base64, 'audio/mp4', Math.round(durationSec * 1000));
    } catch (err) {
      onRecordingError?.(err instanceof Error ? err.message : '语音没录上');
    } finally {
      setBusy(false);
    }
  };

  const handleMicPress = () => {
    if (!onSendVoice) return;
    if (!direct) {
      onRecordingError?.('仅单聊支持发送语音');
      return;
    }
    void startRecording();
  };

  const handleChange = (text: string) => {
    if (draftKey) {
      drafts.set(draftKey, text);
      queueThreadSync(draftKey, { draft: text });
    }
    onChange(text);
  };

  const handleSend = () => {
    if (!canSend) return;
    if (draftKey) {
      drafts.delete(draftKey);
      queueThreadSync(draftKey, { draft: '' });
    }
    void hapticSuccess();
    onChange('');
    onSend();
  };

  /** 选中 @ 成员：把 `@名字 ` 拼进输入（缺空格自动补），并把成员交给调用方记 mentions。 */
  const handlePickMember = (name: string) => {
    const member = (atMembers ?? []).find((m) => m.name === name);
    const needsSpace = value.length > 0 && !/\s$/.test(value);
    setAtOpen(false);
    if (draftKey) {
      const next = `${value}${needsSpace ? ' ' : ''}${mentionTag(name)}`;
      drafts.set(draftKey, next);
      queueThreadSync(draftKey, { draft: next });
    }
    onChange(`${value}${needsSpace ? ' ' : ''}${mentionTag(name)}`);
    if (member) onMention?.(member);
  };

  // Web/桌面：Enter 发送，Shift+Enter 换行；原生端走多行输入与发送键。
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  const handleKeyDown = (e: any) => {
    const event = e as WebKeyEvent;
    if (event.key === 'Enter' && !event.shiftKey) {
      event.preventDefault();
      handleSend();
    }
  };

  return (
    <View
      style={[
        styles.bar,
        {
          // 1.4.5 输入条＝一条半透明纸带（与顶栏呼应），输入框是更亮的硫酸纸片
          backgroundColor: cover.barVellum,
          borderTopColor: theme.line,
        },
      ]}
    >
      {reply ? (
        <View style={[styles.replyBar, { borderColor: theme.line, backgroundColor: theme.surface2 }]}>
          <View style={styles.replyBody}>
            <Text style={[styles.replyLabel, { color: theme.her }]} numberOfLines={1}>
              回复 {reply.name}
            </Text>
            <Text style={[styles.replySnippet, { color: theme.text2 }]} numberOfLines={1}>
              {reply.snippet}
            </Text>
          </View>
          <Pressable
            onPress={onClearReply}
            hitSlop={8}
            accessibilityRole="button"
            accessibilityLabel="取消引用"
            style={styles.replyClose}
          >
            <Ionicons name="close" size={16} color={theme.text3} />
          </Pressable>
        </View>
      ) : null}

      {recording ? (
        <View style={styles.row}>
          <View style={[styles.recBar, { borderColor: theme.line, backgroundColor: theme.surface2 }]}>
            <View style={[styles.recDot, { backgroundColor: theme.danger }]} />
            <Text style={[type.meta, styles.recTime, { color: theme.text }]}>{seconds}″</Text>
            <Pressable
              onPress={() => void stopRecording(false)}
              hitSlop={8}
              accessibilityRole="button"
              accessibilityLabel="取消录音"
              style={styles.recAction}
            >
              <Ionicons name="close-circle-outline" size={26} color={theme.text2} />
            </Pressable>
            <Pressable
              onPress={() => void stopRecording(true)}
              hitSlop={8}
              accessibilityRole="button"
              accessibilityLabel="发送语音"
              style={styles.recAction}
            >
              <Ionicons name="checkmark-circle" size={28} color={theme.accent} />
            </Pressable>
          </View>
        </View>
      ) : (
        <View style={styles.row}>
          {hidePlus ? null : (
            <Pressable
              onPress={onPlus}
              disabled={disabled}
              hitSlop={6}
              accessibilityRole="button"
              accessibilityLabel="更多操作"
              style={({ pressed }) => [
                styles.plus,
                { opacity: disabled ? 0.4 : pressed ? 0.7 : 1 },
              ]}
            >
              <Ionicons name="add-circle-outline" size={29} color={theme.text} />
            </Pressable>
          )}

          {canAt ? (
            <Pressable
              onPress={() => setAtOpen(true)}
              disabled={disabled}
              hitSlop={6}
              accessibilityRole="button"
              accessibilityLabel="提到成员"
              style={({ pressed }) => [
                styles.at,
                { opacity: disabled ? 0.4 : pressed ? 0.7 : 1 },
              ]}
            >
              <Text style={[styles.atText, { color: theme.text }]}>@</Text>
            </Pressable>
          ) : null}

          <View
            style={[
              styles.inputWrap,
              {
                backgroundColor: cover.vellumLift,
                borderColor: theme.line,
                maxHeight: MAX_INPUT_HEIGHT,
                height: inputHeight,
              },
            ]}
          >
            <TextInput
              value={value}
              onChangeText={handleChange}
              placeholder={placeholder ?? ''}
              placeholderTextColor={theme.text3}
              editable={!disabled}
              multiline
              numberOfLines={1}
              textAlignVertical="center"
              maxFontSizeMultiplier={FONT_SCALE_CAP}
              style={[
                styles.input,
                { color: theme.text, lineHeight: LINE_HEIGHT },
                Platform.OS === 'web'
                  ? ({ outlineStyle: 'none', scrollbarWidth: 'none' } as unknown as object)
                  : null,
              ]}
              {...(Platform.OS === 'web' ? { onKeyDown: handleKeyDown } : null)}
            />
          </View>

          {/* 左侧对齐输入区：没输入时右侧是麦克风，有输入才出现「发送」；纸间皮肤＝淡彩纸片 + 青石墨边 + 青石墨字 */}
          {canSend ? (
            <Pressable
              onPress={handleSend}
              hitSlop={6}
              accessibilityRole="button"
              accessibilityLabel="发送"
              style={({ pressed }) => [
                styles.send,
                {
                  backgroundColor: pressed ? theme.bubbleMeAlt : theme.accentSoft,
                  borderColor: theme.accent,
                  opacity: pressed ? 0.9 : 1,
                },
              ]}
            >
              <Text style={[styles.sendText, { color: theme.accent }]}>发送</Text>
            </Pressable>
          ) : (
            <Pressable
              onPress={handleMicPress}
              disabled={disabled || !onSendVoice}
              hitSlop={6}
              accessibilityRole="button"
              accessibilityLabel="语音"
              style={[styles.plus, { opacity: disabled || !onSendVoice ? 0.4 : 0.9 }]}
            >
              <Ionicons name="mic-outline" size={24} color={theme.text2} />
            </Pressable>
          )}
        </View>
      )}

      <AtPicker
        visible={atOpen && canAt}
        members={atMembers ?? []}
        onPick={handlePickMember}
        onClose={() => setAtOpen(false)}
      />
    </View>
  );
}

const styles = StyleSheet.create({
  bar: {
    borderTopWidth: StyleSheet.hairlineWidth,
    paddingHorizontal: 6,
    paddingTop: 7,
    paddingBottom: 7,
  },
  row: { flexDirection: 'row', alignItems: 'flex-end', gap: 6, minHeight: 44 },
  replyBar: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: space.sm,
    borderWidth: StyleSheet.hairlineWidth,
    borderRadius: radius.input,
    paddingHorizontal: space.md,
    paddingVertical: space.sm2,
    marginBottom: space.sm,
  },
  replyBody: { flex: 1, minWidth: 0, gap: 2 },
  replyLabel: { fontSize: 12, fontWeight: '600' },
  replySnippet: { fontSize: 12.5 },
  replyClose: { width: touch.min, height: touch.min, alignItems: 'center', justifyContent: 'center' },
  plus: {
    width: touch.min,
    height: touch.min,
    borderRadius: touch.min / 2,
    alignItems: 'center',
    justifyContent: 'center',
  },
  at: {
    width: touch.min,
    height: touch.min,
    alignItems: 'center',
    justifyContent: 'center',
  },
  atText: { fontSize: 19, fontWeight: '600' },
  recBar: {
    flex: 1,
    flexDirection: 'row',
    alignItems: 'center',
    gap: space.sm,
    height: 44,
    borderRadius: radius.input,
    borderWidth: StyleSheet.hairlineWidth,
    paddingHorizontal: space.md,
  },
  recDot: {
    width: 10,
    height: 10,
    borderRadius: 5,
  },
  recTime: { fontSize: 15, fontWeight: '600', minWidth: 34 },
  recAction: {
    width: touch.min,
    height: touch.min,
    alignItems: 'center',
    justifyContent: 'center',
  },
  inputWrap: {
    flex: 1,
    borderRadius: radius.input,
    borderWidth: StyleSheet.hairlineWidth,
    paddingHorizontal: 10,
    paddingVertical: INPUT_VERTICAL_PAD,
    justifyContent: 'center',
  },
  input: { fontSize: 16, padding: 0 },
  send: {
    height: touch.min,
    minWidth: 54,
    borderRadius: radius.input,
    borderWidth: 1,
    paddingHorizontal: 12,
    alignItems: 'center',
    justifyContent: 'center',
  },
  sendText: { fontSize: 15, fontWeight: '600' },
});
