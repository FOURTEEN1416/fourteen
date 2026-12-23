/**
 * 语音通话全屏页（1.6.0 重做，纸间浅色）。
 *
 * 纸间浅色氛围：居中大头像 + 暖色光晕，角色名 / 真实计时 / 状态文案；
 * 底部圆形控制（免提 / 静音 / 挂断 / 键盘），键盘图标展开收起式输入条；
 * 自动通话循环由 useCallLoop 驱动（VAD → 上传 → SSE 段流 → 顺序播放 → 回到监听）。
 */

import React, { useEffect, useRef, useState } from 'react';
import {
  Animated,
  KeyboardAvoidingView,
  Platform,
  Pressable,
  StyleSheet,
  Text,
  TextInput,
  View,
} from 'react-native';
import { Ionicons, MaterialCommunityIcons } from '@expo/vector-icons';
import { SafeAreaView } from 'react-native-safe-area-context';

import { PaperBackdrop } from '../../components/PaperBackdrop';
import { useTheme } from '../../theme/ThemeProvider';
import { formatClock } from './callLoopUtils';
import { useCallLoop, type CallPhase } from './useCallLoop';
import { PortraitAvatar } from './PortraitAvatar';

interface CallScreenProps {
  cid: string;
  title: string;
  onBack: () => void;
}

const STATUS_TEXT: Record<CallPhase, string> = {
  connecting: '正在接通…',
  listening: '正在听你说…',
  recording: '正在听你说…',
  sending: '正在说…',
  speaking: '她正在说话…',
  error: '信号不太好',
  ended: '已挂断',
};

export default function CallScreen({ cid, title, onBack }: CallScreenProps) {
  const loop = useCallLoop({ cid, mode: 'audio' });
  const { theme, type } = useTheme();
  const [text, setText] = useState('');
  const [inputOpen, setInputOpen] = useState(false);
  const glow = useRef(new Animated.Value(0)).current;

  useEffect(() => {
    void loop.start();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // 挂断 / 卸载后回到上一页
  useEffect(() => {
    if (loop.phase === 'ended') onBack();
  }, [loop.phase, onBack]);

  useEffect(() => {
    const pulse = Animated.loop(
      Animated.sequence([
        Animated.timing(glow, { toValue: 1, duration: 1600, easing: undefined, useNativeDriver: true }),
        Animated.timing(glow, { toValue: 0, duration: 1600, easing: undefined, useNativeDriver: true }),
      ]),
    );
    pulse.start();
    return () => pulse.stop();
  }, [glow]);

  const statusText = loop.muted && loop.phase !== 'ended' && loop.phase !== 'error'
    ? '已静音'
    : STATUS_TEXT[loop.phase];

  const submitText = () => {
    const trimmed = text.trim();
    if (!trimmed) return;
    loop.sendText(trimmed);
    setText('');
    setInputOpen(false);
  };

  const speaking = loop.phase === 'speaking';

  return (
    <SafeAreaView style={[styles.root, { backgroundColor: theme.bg }]} edges={['top', 'bottom']}>
      <PaperBackdrop />

      <KeyboardAvoidingView
        style={styles.flex}
        behavior={Platform.OS === 'ios' ? 'padding' : undefined}
      >
        {/* 点按打断：她说话时点屏幕直接回监听 */}
        <Pressable style={styles.flex} onPress={speaking ? loop.interrupt : undefined}>
          <View style={styles.center}>
            <Animated.View
              style={[
                styles.halo,
                {
                  backgroundColor: theme.her,
                  opacity: glow.interpolate({ inputRange: [0, 1], outputRange: [0.14, 0.26] }),
                  transform: [{ scale: glow.interpolate({ inputRange: [0, 1], outputRange: [1, 1.12] }) }],
                },
              ]}
            />
            <PortraitAvatar cid={cid} name={title} size={176} />
            <Text style={[styles.name, type.title, { color: theme.text }]} numberOfLines={1}>
              {title}
            </Text>
            <Text style={[styles.status, type.meta, { color: theme.text2 }]} numberOfLines={1}>
              {statusText}
            </Text>
            <Text style={[styles.clock, type.meta, { color: theme.text3 }]}>{formatClock(loop.totalMs)}</Text>
          </View>

          {/* 字幕浮层：她的最新回复居中偏下，我的转写右对齐 */}
          <View style={styles.subtitleLayer} pointerEvents="none">
            {loop.herText ? (
              <Text style={[styles.herCaption, type.body, { color: theme.text2 }]} numberOfLines={2}>
                {loop.herText}
              </Text>
            ) : null}
            {loop.myText ? (
              <Text style={[styles.myCaption, type.meta, { color: theme.text3 }]} numberOfLines={2}>
                {loop.myText}
              </Text>
            ) : null}
          </View>

          {loop.error ? (
            <View
              style={[
                styles.errorBanner,
                { backgroundColor: `${theme.danger}1A`, borderColor: `${theme.danger}66` },
              ]}
            >
              <Text style={[styles.errorText, type.meta, { color: theme.danger }]} numberOfLines={2}>
                {loop.error.message}
              </Text>
              {loop.error.retryable ? (
                <Pressable
                  onPress={() => void loop.retry()}
                  hitSlop={8}
                  accessibilityRole="button"
                  accessibilityLabel="重试通话"
                >
                  <Text style={[styles.errorRetry, type.meta, { color: theme.her, fontWeight: '600' }]}>重试</Text>
                </Pressable>
              ) : null}
            </View>
          ) : null}

          <View style={styles.controls}>
            <Pressable
              onPress={loop.toggleSpeaker}
              hitSlop={10}
              accessibilityRole="button"
              accessibilityLabel={loop.speakerOn ? '关闭免提' : '开启免提'}
              style={[
                styles.control,
                loop.speakerOn
                  ? { backgroundColor: theme.accentSoft, borderColor: theme.accent }
                  : { backgroundColor: theme.surfaceGlass, borderColor: theme.line },
              ]}
            >
              <Ionicons
                name={loop.speakerOn ? 'volume-high' : 'volume-mute-outline'}
                size={24}
                color={loop.speakerOn ? theme.accent : theme.text2}
              />
            </Pressable>

            <Pressable
              onPress={loop.toggleMute}
              hitSlop={10}
              accessibilityRole="button"
              accessibilityLabel={loop.muted ? '取消静音' : '静音'}
              style={[
                styles.control,
                loop.muted
                  ? { backgroundColor: theme.surface2, borderColor: theme.danger }
                  : { backgroundColor: theme.surfaceGlass, borderColor: theme.line },
              ]}
            >
              <Ionicons
                name={loop.muted ? 'mic-off' : 'mic'}
                size={24}
                color={loop.muted ? theme.danger : theme.text2}
              />
            </Pressable>

            <Pressable
              onPress={() => void loop.hangup()}
              hitSlop={10}
              accessibilityRole="button"
              accessibilityLabel="挂断"
              style={[styles.hangup, { backgroundColor: theme.danger }]}
            >
              <MaterialCommunityIcons name="phone-hangup" size={28} color={theme.onDanger} />
            </Pressable>

            <Pressable
              onPress={() => setInputOpen((v) => !v)}
              hitSlop={10}
              accessibilityRole="button"
              accessibilityLabel="文字输入"
              style={[
                styles.control,
                inputOpen
                  ? { backgroundColor: theme.accentSoft, borderColor: theme.accent }
                  : { backgroundColor: theme.surfaceGlass, borderColor: theme.line },
              ]}
            >
              <Ionicons
                name="keypad-outline"
                size={24}
                color={inputOpen ? theme.accent : theme.text2}
              />
            </Pressable>
          </View>

          {inputOpen ? (
            <View style={styles.inputBar}>
              <TextInput
                value={text}
                onChangeText={setText}
                placeholder="说点什么…"
                placeholderTextColor={theme.text3}
                style={[styles.input, type.body, { color: theme.text, backgroundColor: theme.surface2 }]}
                multiline
                returnKeyType="send"
                onSubmitEditing={submitText}
              />
              <Pressable
                onPress={submitText}
                hitSlop={8}
                accessibilityRole="button"
                accessibilityLabel="发送文字"
                style={[styles.sendBtn, { backgroundColor: theme.accentSoft }]}
              >
                <Ionicons name="send" size={18} color={theme.accent} />
              </Pressable>
            </View>
          ) : null}
        </Pressable>
      </KeyboardAvoidingView>
    </SafeAreaView>
  );
}

const styles = StyleSheet.create({
  root: { flex: 1 },
  flex: { flex: 1 },
  center: { flex: 1, alignItems: 'center', justifyContent: 'center', gap: 14 },
  halo: {
    position: 'absolute',
    width: 240,
    height: 240,
    borderRadius: 120,
  },
  name: { fontSize: 22, fontWeight: '600', letterSpacing: 1 },
  status: { fontSize: 14 },
  clock: { fontSize: 13, fontVariant: ['tabular-nums'] },
  subtitleLayer: {
    position: 'absolute',
    left: 24,
    right: 24,
    bottom: 150,
    gap: 8,
    alignItems: 'center',
  },
  herCaption: {
    fontSize: 15,
    textAlign: 'center',
    maxWidth: '90%',
  },
  myCaption: {
    fontSize: 13,
    textAlign: 'right',
    alignSelf: 'flex-end',
    maxWidth: '80%',
  },
  errorBanner: {
    position: 'absolute',
    left: 24,
    right: 24,
    top: 70,
    flexDirection: 'row',
    alignItems: 'center',
    gap: 10,
    paddingHorizontal: 14,
    paddingVertical: 10,
    borderRadius: 12,
    borderWidth: StyleSheet.hairlineWidth,
  },
  errorText: { flex: 1, fontSize: 13 },
  errorRetry: { fontSize: 13 },
  controls: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'center',
    gap: 26,
    paddingBottom: 18,
  },
  control: {
    width: 56,
    height: 56,
    borderRadius: 28,
    alignItems: 'center',
    justifyContent: 'center',
    borderWidth: StyleSheet.hairlineWidth,
  },
  hangup: {
    width: 64,
    height: 64,
    borderRadius: 32,
    alignItems: 'center',
    justifyContent: 'center',
  },
  inputBar: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 10,
    paddingHorizontal: 20,
    paddingBottom: 24,
  },
  input: {
    flex: 1,
    minHeight: 42,
    paddingHorizontal: 14,
    borderRadius: 12,
    fontSize: 15,
  },
  sendBtn: {
    width: 42,
    height: 42,
    borderRadius: 21,
    alignItems: 'center',
    justifyContent: 'center',
  },
});
