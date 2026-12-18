/**
 * 音色分区（1.8.0，P1-1）：目录列表、试听播放、当前绑定标记、绑定 / 解绑。
 *
 * - 目录 GET /voices；试听 POST /voices/{id}/preview；绑定 GET/PUT /characters/{cid}/voice；解绑 DELETE。
 * - GET 绑定端点未落地（404/501）时静默降级为未绑定，不报错、不阻塞目录。
 * - 所有回执真实：loading / 成功 toast / 失败 Alert（后端 message 直出，不吞异常）。
 */

import React, { useCallback, useEffect, useState } from 'react';
import {
  ActivityIndicator,
  Alert,
  Pressable,
  StyleSheet,
  Text,
  View,
} from 'react-native';
import { Ionicons } from '@expo/vector-icons';

import {
  bindVoice,
  getVoiceBinding,
  listVoices,
  previewVoice,
  resolvePreviewUrl,
  unbindVoice,
  type VoiceBinding,
  type VoiceItem,
} from '../../api/characterApi';
import { playUrl, stopPlayback } from '../../api/audio';
import { authHeaders } from '../../api/client';
import { useTheme } from '../../theme/ThemeProvider';
import { radius, space, touch } from '../../theme/tokens';
import { boundVoiceId, isVoiceBound } from './personaModel';

interface VoicePickerProps {
  cid: string;
}

export function VoicePicker({ cid }: VoicePickerProps) {
  const { theme, type } = useTheme();

  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [items, setItems] = useState<VoiceItem[]>([]);
  const [binding, setBinding] = useState<VoiceBinding | null>(null);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [previewingId, setPreviewingId] = useState<string | null>(null);
  const [toast, setToast] = useState<string | null>(null);

  const reload = useCallback(async () => {
    setLoading(true);
    setLoadError(null);
    try {
      const voiceRes = await listVoices();
      setItems(voiceRes.items);
      // 绑定状态为可选：端点未落地 / 404/501 时降级为未绑定，不影响目录。
      try {
        const bindingRes = await getVoiceBinding(cid);
        setBinding(bindingRes);
      } catch {
        setBinding(null);
      }
    } catch (err) {
      setLoadError(err instanceof Error ? err.message : '音色目录暂时读不到');
    } finally {
      setLoading(false);
    }
  }, [cid]);

  useEffect(() => {
    void reload();
    return () => stopPlayback();
  }, [reload]);

  const showToast = (message: string) => {
    setToast(message);
    setTimeout(() => setToast(null), 1800);
  };

  const onPreview = async (voice: VoiceItem) => {
    stopPlayback();
    setPreviewingId(voice.id);
    try {
      let url = voice.preview_url ?? '';
      if (!url) {
        const preview = await previewVoice(voice.id);
        url = resolvePreviewUrl(preview);
      }
      if (!url) throw new Error('试听地址没准备好');
      playUrl(url, authHeaders());
    } catch (err) {
      setPreviewingId(null);
      Alert.alert('试听失败', err instanceof Error ? err.message : '再试一次。');
    }
  };

  const onBind = async (voice: VoiceItem) => {
    if (busyId) return;
    setBusyId(voice.id);
    try {
      const res = await bindVoice(cid, voice.id);
      setBinding({ voice_id: res.voice_id ?? voice.id, voice_name: res.voice_name ?? voice.name });
      showToast(`已绑定「${voice.name}」`);
    } catch (err) {
      Alert.alert('没绑定上', err instanceof Error ? err.message : '再试一次。');
    } finally {
      setBusyId(null);
    }
  };

  const onUnbind = async () => {
    if (busyId) return;
    const currentId = boundVoiceId(binding);
    setBusyId(currentId ?? 'unbind');
    try {
      await unbindVoice(cid);
      setBinding({ voice_id: null });
      showToast('已解绑音色');
    } catch (err) {
      Alert.alert('没解绑', err instanceof Error ? err.message : '再试一次。');
    } finally {
      setBusyId(null);
    }
  };

  if (loading) {
    return (
      <View style={styles.center}>
        <ActivityIndicator size="small" color={theme.accent} />
      </View>
    );
  }

  if (loadError) {
    return (
      <View style={styles.center}>
        <Text style={[type.meta, { color: theme.text2 }]}>{loadError}</Text>
        <Pressable onPress={() => void reload()} hitSlop={space.sm}>
          <Text style={[type.meta, { color: theme.her, marginTop: space.sm }]}>重试</Text>
        </Pressable>
      </View>
    );
  }

  if (items.length === 0) {
    return (
      <View style={styles.center}>
        <Text style={[type.meta, { color: theme.text3 }]}>当前版本没有可选音色</Text>
      </View>
    );
  }

  return (
    <View style={styles.body}>
      {items.map((voice) => {
        const bound = isVoiceBound(binding, voice.id);
        const busy = busyId === voice.id;
        const previewing = previewingId === voice.id;
        return (
          <View
            key={voice.id}
            style={[
              styles.row,
              { backgroundColor: theme.surface, borderColor: theme.line },
            ]}
          >
            <Pressable
              onPress={() => void onPreview(voice)}
              hitSlop={space.sm}
              accessibilityRole="button"
              accessibilityLabel={`试听 ${voice.name}`}
              style={styles.playBtn}
            >
              <Ionicons
                name={previewing ? 'pause-circle' : 'play-circle-outline'}
                size={24}
                color={theme.accent}
              />
            </Pressable>

            <View style={styles.rowBody}>
              <View style={styles.rowTop}>
                <Text style={[type.body, { color: theme.text, fontSize: 16 }]} numberOfLines={1}>
                  {voice.name}
                </Text>
                {voice.gender ? (
                  <Text style={[type.meta, { color: theme.text3, fontSize: 11 }]}>{voice.gender}</Text>
                ) : null}
              </View>
              {bound ? (
                <Text style={[type.meta, { color: theme.success, fontSize: 12 }]}>
                  {`当前使用中${binding?.voice_name ? ` · ${binding.voice_name}` : ''}`}
                </Text>
              ) : null}
            </View>

            {bound ? (
              <Pressable
                onPress={() => void onUnbind()}
                disabled={Boolean(busyId)}
                accessibilityRole="button"
                style={styles.actionBtn}
              >
                <Text style={[type.meta, { color: theme.danger }]}>解绑</Text>
              </Pressable>
            ) : (
              <Pressable
                onPress={() => void onBind(voice)}
                disabled={busy || Boolean(busyId)}
                accessibilityRole="button"
                style={[styles.actionBtn, { opacity: busy ? 0.5 : 1 }]}
              >
                {busy ? (
                  <ActivityIndicator size="small" color={theme.accent} />
                ) : (
                  <Text style={[type.meta, { color: theme.accent }]}>绑定</Text>
                )}
              </Pressable>
            )}
          </View>
        );
      })}
      {toast ? (
        <Text style={[type.meta, { color: theme.success, marginTop: space.sm }]}>{toast}</Text>
      ) : null}
    </View>
  );
}

const styles = StyleSheet.create({
  body: { gap: space.sm },
  center: { paddingVertical: space.lg, alignItems: 'center' },
  row: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: space.md,
    borderRadius: radius.card,
    borderWidth: StyleSheet.hairlineWidth,
    padding: space.md,
  },
  playBtn: { padding: space.xs },
  rowBody: { flex: 1, gap: space.xxs },
  rowTop: { flexDirection: 'row', alignItems: 'center', gap: space.sm },
  actionBtn: {
    minHeight: touch.min,
    justifyContent: 'center',
    paddingHorizontal: space.md,
  },
});
