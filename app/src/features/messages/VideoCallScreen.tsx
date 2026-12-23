/**
 * 视频通话全屏页（1.6.0，纸间浅色）。
 *
 * 主画面 = 角色立绘 + 动态氛围背景（呼吸缩放 / 暖色光晕）；右上本机摄像头小窗
 * （expo-camera，前后可翻转），权限拒绝 / 无相机 / 模拟器失败时降级为占位不崩。
 * 自动 VAD 对话循环复用 useCallLoop；底部控制：翻转 / 静音 / 免提 / 切语音 / 挂断。
 */

import React, { useEffect, useRef, useState } from 'react';
import {
  Animated,
  Pressable,
  StyleSheet,
  Text,
  View,
} from 'react-native';
import { Ionicons, MaterialCommunityIcons } from '@expo/vector-icons';
import { CameraView, useCameraPermissions, type CameraType } from 'expo-camera';
import { SafeAreaView } from 'react-native-safe-area-context';

import { PaperBackdrop } from '../../components/PaperBackdrop';
import { useTheme } from '../../theme/ThemeProvider';
import { formatClock } from './callLoopUtils';
import { useCallLoop } from './useCallLoop';
import { PortraitAvatar } from './PortraitAvatar';

interface VideoCallScreenProps {
  cid: string;
  title: string;
  onBack: () => void;
  /** 切回语音通话页（同一会话） */
  onSwitchAudio: () => void;
}

export default function VideoCallScreen({ cid, title, onBack, onSwitchAudio }: VideoCallScreenProps) {
  const loop = useCallLoop({ cid, mode: 'video' });
  const { theme, type } = useTheme();
  const [facing, setFacing] = useState<CameraType>('front');
  const [permission, requestPermission] = useCameraPermissions();
  // 相机是否出帧：未授权 / 未 ready / 出错时小窗给明确占位，不留灰块。
  const [cameraReady, setCameraReady] = useState(false);
  const breath = useRef(new Animated.Value(0)).current;

  useEffect(() => {
    void loop.start();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    if (loop.phase === 'ended') onBack();
  }, [loop.phase, onBack]);

  useEffect(() => {
    if (permission?.status === 'undetermined') void requestPermission();
  }, [permission, requestPermission]);

  useEffect(() => {
    const loopAnim = Animated.loop(
      Animated.sequence([
        Animated.timing(breath, { toValue: 1, duration: 2400, easing: undefined, useNativeDriver: true }),
        Animated.timing(breath, { toValue: 0, duration: 2400, easing: undefined, useNativeDriver: true }),
      ]),
    );
    loopAnim.start();
    return () => loopAnim.stop();
  }, [breath]);

  const cameraAvailable = Boolean(permission?.granted) && cameraReady;

  const statusText = loop.muted && loop.phase !== 'ended' && loop.phase !== 'error'
    ? '已静音'
    : loop.phase === 'speaking'
      ? '她正在说话…'
      : loop.phase === 'listening' || loop.phase === 'recording'
        ? '正在听你说…'
        : loop.phase === 'connecting'
          ? '正在接通…'
          : loop.phase === 'error'
            ? '信号不太好'
            : '已挂断';

  const speaking = loop.phase === 'speaking';

  return (
    <SafeAreaView style={[styles.root, { backgroundColor: theme.bg }]} edges={['top', 'bottom']}>
      <PaperBackdrop />

      <Pressable style={styles.flex} onPress={speaking ? loop.interrupt : undefined}>
        {/* 本机摄像头小窗 */}
        <View style={styles.localCamWrap}>
          {cameraAvailable ? (
            <CameraView
              facing={facing}
              mirror={facing === 'front'}
              onCameraReady={() => setCameraReady(true)}
              style={styles.localCam}
            />
          ) : (
            <View
              style={[
                styles.localCam,
                styles.localCamFallback,
                { backgroundColor: theme.surface2, borderColor: theme.line, borderWidth: StyleSheet.hairlineWidth },
              ]}
            >
              <Ionicons name="camera-outline" size={22} color={theme.text3} />
              <Text style={[styles.localCamText, type.meta, { color: theme.text3 }]} numberOfLines={2}>
                本机画面未就绪
              </Text>
            </View>
          )}
        </View>

        <View style={styles.center}>
          <Animated.View
            style={[
              styles.halo,
              {
                backgroundColor: theme.her,
                opacity: breath.interpolate({ inputRange: [0, 1], outputRange: [0.12, 0.24] }),
                transform: [
                  { scale: breath.interpolate({ inputRange: [0, 1], outputRange: [1, 1.1] }) },
                ],
              },
            ]}
          />
          <Animated.View
            style={{
              transform: [
                { scale: breath.interpolate({ inputRange: [0, 1], outputRange: [1, 1.045] }) },
              ],
            }}
          >
            <PortraitAvatar cid={cid} name={title} size={196} />
          </Animated.View>
          <Text style={[styles.name, type.title, { color: theme.text }]} numberOfLines={1}>
            {title}
          </Text>
          <Text style={[styles.status, type.meta, { color: theme.text2 }]} numberOfLines={1}>
            {statusText}
          </Text>
          <Text style={[styles.clock, type.meta, { color: theme.text3 }]}>{formatClock(loop.totalMs)}</Text>
        </View>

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
            onPress={() => setFacing((f) => (f === 'front' ? 'back' : 'front'))}
            hitSlop={10}
            accessibilityRole="button"
            accessibilityLabel="翻转摄像头"
            style={[styles.control, { backgroundColor: theme.surfaceGlass, borderColor: theme.line }]}
          >
            <Ionicons name="camera-reverse" size={23} color={theme.text2} />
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
              size={23}
              color={loop.muted ? theme.danger : theme.text2}
            />
          </Pressable>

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
              size={23}
              color={loop.speakerOn ? theme.accent : theme.text2}
            />
          </Pressable>

          <Pressable
            onPress={onSwitchAudio}
            hitSlop={10}
            accessibilityRole="button"
            accessibilityLabel="切到语音通话"
            style={[styles.control, { backgroundColor: theme.surfaceGlass, borderColor: theme.line }]}
          >
            <Ionicons name="call-outline" size={23} color={theme.text2} />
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
        </View>
      </Pressable>
    </SafeAreaView>
  );
}

const styles = StyleSheet.create({
  root: { flex: 1 },
  flex: { flex: 1 },
  localCamWrap: { position: 'absolute', top: 18, right: 18, zIndex: 2 },
  localCam: {
    width: 96,
    height: 128,
    borderRadius: 12,
    overflow: 'hidden',
  },
  localCamFallback: {
    alignItems: 'center',
    justifyContent: 'center',
    gap: 6,
    paddingHorizontal: 8,
  },
  localCamText: { fontSize: 10, textAlign: 'center' },
  center: { flex: 1, alignItems: 'center', justifyContent: 'center', gap: 14 },
  halo: {
    position: 'absolute',
    width: 260,
    height: 260,
    borderRadius: 130,
  },
  name: { fontSize: 22, fontWeight: '600', letterSpacing: 1 },
  status: { fontSize: 14 },
  clock: { fontSize: 13, fontVariant: ['tabular-nums'] },
  subtitleLayer: { position: 'absolute', left: 24, right: 24, bottom: 150, gap: 8, alignItems: 'center' },
  herCaption: { fontSize: 15, textAlign: 'center', maxWidth: '90%' },
  myCaption: { fontSize: 13, textAlign: 'right', alignSelf: 'flex-end', maxWidth: '80%' },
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
    gap: 20,
    paddingBottom: 18,
  },
  control: {
    width: 54,
    height: 54,
    borderRadius: 27,
    alignItems: 'center',
    justifyContent: 'center',
    borderWidth: StyleSheet.hairlineWidth,
  },
  hangup: {
    width: 62,
    height: 62,
    borderRadius: 31,
    alignItems: 'center',
    justifyContent: 'center',
  },
});
