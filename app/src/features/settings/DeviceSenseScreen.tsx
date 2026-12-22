/**
 * 设备感知 / 手机状态（2.0.0）。
 *
 * 三项独立开关：电量与充电、位置与城市、应用使用摘要。
 * - 只上报状态摘要，不上传屏幕内容、密码或聊天记录；
 * - 开关变更即保存偏好（本地持久化 + PUT /device/preferences），并按需同步一次；
 * - 定位走系统权限申请；使用情况跳转系统「使用情况访问」设置页；
 * - 进入页面与回到前台由 reporter 统一触发同步，页面内也可手动「立即同步」。
 */

import React, { useCallback, useEffect, useState } from 'react';
import {
  PermissionsAndroid,
  Platform,
  Pressable,
  ScrollView,
  StyleSheet,
  Text,
  View,
} from 'react-native';
import { Ionicons } from '@expo/vector-icons';
import { useFocusEffect } from '@react-navigation/native';

import {
  nativeHasLocationPermission,
  nativeHasUsageAccess,
  nativeOpenUsageSettings,
} from '../../lib/deviceContextNative';
import {
  loadDeviceConsent,
  saveDeviceConsent,
  syncDeviceContextIfAllowed,
} from '../../lib/deviceContextReporter';
import type { DeviceConsent } from '../../api/appApi';
import { AppBar, PrimaryButton, Screen, SectionLabel, Toggle } from '../../components/ui';
import { useTheme } from '../../theme/ThemeProvider';
import { radius, space } from '../../theme/tokens';

type ConsentKey = keyof DeviceConsent;

const ROW_META: Record<ConsentKey, { title: string; hint: string; icon: string }> = {
  battery: {
    title: '电量与充电',
    hint: '电量百分比、是否在充电、电池温度',
    icon: 'battery-charging-outline',
  },
  location: {
    title: '位置与城市',
    hint: '大致定位与所在城市，用于贴合当下处境',
    icon: 'location-outline',
  },
  usage: {
    title: '应用使用摘要',
    hint: '近几小时前台时长与启动次数，Top 应用摘要',
    icon: 'stats-chart-outline',
  },
};

export default function DeviceSenseScreen({ onBack }: { onBack: () => void }) {
  const { theme, type } = useTheme();
  const [consent, setConsent] = useState<DeviceConsent>({ battery: false, location: false, usage: false });
  const [locationGranted, setLocationGranted] = useState(false);
  const [usageGranted, setUsageGranted] = useState(false);
  const [syncing, setSyncing] = useState(false);
  const [syncResult, setSyncResult] = useState<string | null>(null);

  const refreshPermissions = useCallback(async () => {
    setLocationGranted(await nativeHasLocationPermission());
    setUsageGranted(await nativeHasUsageAccess());
  }, []);

  const runSync = useCallback(async () => {
    setSyncing(true);
    const res = await syncDeviceContextIfAllowed();
    setSyncResult(
      res.ok
        ? (res.summary ?? '已同步')
        : res.reason === 'all_disabled'
          ? '开关全关，未上报'
          : `同步失败：${res.reason ?? '未知原因'}`,
    );
    setSyncing(false);
  }, []);

  // 进入页面：读本地偏好 + 刷新权限状态 + 静默同步一次
  useEffect(() => {
    let alive = true;
    void (async () => {
      const stored = await loadDeviceConsent();
      if (alive) setConsent(stored);
      await refreshPermissions();
      await runSync();
    })();
    return () => {
      alive = false;
    };
  }, [refreshPermissions, runSync]);

  // 从系统设置页返回时刷新使用情况授权状态
  useFocusEffect(
    useCallback(() => {
      void refreshPermissions();
    }, [refreshPermissions]),
  );

  const requestLocationPermission = useCallback(async () => {
    if (Platform.OS !== 'android') return;
    try {
      const result = await PermissionsAndroid.requestMultiple([
        PermissionsAndroid.PERMISSIONS.ACCESS_COARSE_LOCATION,
        PermissionsAndroid.PERMISSIONS.ACCESS_FINE_LOCATION,
      ]);
      const granted = Object.values(result).some(
        (r) => r === PermissionsAndroid.RESULTS.GRANTED,
      );
      setLocationGranted(granted);
    } catch {
      setLocationGranted(false);
    }
  }, []);

  const toggleKey = useCallback(
    async (key: ConsentKey, value: boolean) => {
      const next = { ...consent, [key]: value };
      setConsent(next);
      await saveDeviceConsent(next);
      if (key === 'location' && value) await requestLocationPermission();
      if (key === 'usage' && value) nativeOpenUsageSettings();
      await refreshPermissions();
      await runSync();
    },
    [consent, refreshPermissions, requestLocationPermission, runSync],
  );

  const statusText = (key: ConsentKey): string => {
    if (key === 'location') return locationGranted ? '已授权' : '未授权';
    if (key === 'usage') return usageGranted ? '已授权' : '未授权';
    return '无需系统权限';
  };

  return (
    <Screen padded={false}>
      <AppBar title="设备感知" subtitle="手机状态摘要" onBack={onBack} />
      <ScrollView contentContainerStyle={styles.body} showsVerticalScrollIndicator={false}>
        <View style={[styles.card, { backgroundColor: theme.surface, borderColor: theme.line }]}>
          <Text style={[type.body, { color: theme.text, fontSize: 15, lineHeight: 22 }]}>
            她可以参考你手机的电量、大致位置和应用使用摘要，让聊天更贴合当下。这里只上报状态
            摘要，不会读取屏幕内容、密码或聊天记录；任何一项都可以随时关掉。
          </Text>
        </View>

        <SectionLabel text="采集项" />
        <View style={[styles.card, { backgroundColor: theme.surface, borderColor: theme.line }]}>
          {(Object.keys(ROW_META) as ConsentKey[]).map((key, idx) => {
            const meta = ROW_META[key];
            const granted = key === 'location' ? locationGranted : key === 'usage' ? usageGranted : true;
            return (
              <View key={String(key)}>
                {idx > 0 ? <View style={[styles.divider, { backgroundColor: theme.line }]} /> : null}
                <View style={styles.row}>
                  <View style={[styles.iconTile, { backgroundColor: theme.surface2, borderColor: theme.line }]}>
                    <Ionicons name={meta.icon as keyof typeof Ionicons.glyphMap} size={18} color={theme.accent} />
                  </View>
                  <View style={{ flex: 1 }}>
                    <Text style={[type.body, { color: theme.text, fontSize: 16 }]}>{meta.title}</Text>
                    <Text style={[type.meta, { color: theme.text3, marginTop: 2 }]} numberOfLines={2}>
                      {meta.hint}
                    </Text>
                    <Text
                      style={[
                        type.meta,
                        { marginTop: 4, color: granted ? theme.accent : theme.text3 },
                      ]}
                    >
                      {statusText(key)}
                    </Text>
                  </View>
                  <Toggle
                    value={consent[key]}
                    onChange={(v) => void toggleKey(key, v)}
                    accessibilityLabel={meta.title}
                  />
                </View>
                {key === 'location' && consent.location && !locationGranted ? (
                  <Pressable
                    onPress={() => void requestLocationPermission()}
                    style={[styles.linkBtn, { borderColor: theme.accent }]}
                    accessibilityRole="button"
                    accessibilityLabel="申请定位权限"
                  >
                    <Text style={[type.meta, { color: theme.accent, fontWeight: '600' }]}>
                      申请定位权限
                    </Text>
                  </Pressable>
                ) : null}
                {key === 'usage' && consent.usage && !usageGranted ? (
                  <Pressable
                    onPress={() => nativeOpenUsageSettings()}
                    style={[styles.linkBtn, { borderColor: theme.accent }]}
                    accessibilityRole="button"
                    accessibilityLabel="打开使用情况访问设置"
                  >
                    <Text style={[type.meta, { color: theme.accent, fontWeight: '600' }]}>
                      打开使用情况访问
                    </Text>
                  </Pressable>
                ) : null}
              </View>
            );
          })}
        </View>

        <SectionLabel text="同步" />
        <View style={[styles.card, { backgroundColor: theme.surface, borderColor: theme.line }]}>
          <PrimaryButton
            label={syncing ? '正在同步…' : '立即同步'}
            disabled={syncing}
            onPress={() => void runSync()}
          />
          {syncResult ? (
            <Text style={[type.meta, { color: theme.text2, marginTop: space.md }]}>{syncResult}</Text>
          ) : null}
          <Text style={[type.meta, { color: theme.text3, marginTop: space.md, lineHeight: 20 }]}>
            回到 App 前台时也会按当前开关自动同步一次；关闭的项不会采集。
          </Text>
        </View>
      </ScrollView>
    </Screen>
  );
}

const styles = StyleSheet.create({
  body: { paddingHorizontal: space.lg, paddingTop: space.md, paddingBottom: 96 },
  card: {
    borderRadius: radius.card,
    borderWidth: StyleSheet.hairlineWidth,
    padding: space.lg,
    marginBottom: space.sm,
  },
  row: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: space.md,
    paddingVertical: space.sm,
  },
  iconTile: {
    width: 36,
    height: 36,
    borderRadius: radius.sm,
    borderWidth: StyleSheet.hairlineWidth,
    alignItems: 'center',
    justifyContent: 'center',
  },
  divider: { height: StyleSheet.hairlineWidth, marginVertical: space.sm },
  linkBtn: {
    alignSelf: 'flex-start',
    height: 32,
    paddingHorizontal: space.md,
    borderRadius: radius.button,
    borderWidth: 1,
    alignItems: 'center',
    justifyContent: 'center',
    marginTop: space.xs,
  },
});
