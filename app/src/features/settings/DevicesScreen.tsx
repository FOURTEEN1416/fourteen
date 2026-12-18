/**
 * 已登录设备（1.8.0，P0-1）：列表 + 当前设备标记 + 单设备远程注销。
 *
 * - GET    /devices               → {items:[{device_id,platform,last_seen,app_version}], current_device_id}
 * - DELETE /devices/{device_id}    → {deleted, server_time}
 */

import React, { useCallback, useEffect, useState } from 'react';
import { Alert, Pressable, RefreshControl, ScrollView, StyleSheet, Text, View } from 'react-native';
import { Ionicons } from '@expo/vector-icons';

import { listDevices, removeDevice, type DeviceItem } from '../../api/accountApi';
import { AppBar, EmptyState, ErrorState, Loading, Screen } from '../../components/ui';
import { useTheme } from '../../theme/ThemeProvider';
import { radius, space } from '../../theme/tokens';

function platformLabel(p: string): string {
  switch (p) {
    case 'ios':
      return 'iOS';
    case 'android':
      return 'Android';
    case 'web':
      return 'Web';
    default:
      return p || '未知设备';
  }
}

function formatSeen(at: number | string | null): string {
  if (at === null || at === undefined || at === '') return '从未在线';
  const ts = typeof at === 'number' ? (at < 1e12 ? at * 1000 : at) : Date.parse(String(at));
  if (Number.isNaN(ts)) return '—';
  const date = new Date(ts);
  const pad = (n: number) => (n < 10 ? `0${n}` : String(n));
  return `${date.getFullYear()}/${pad(date.getMonth() + 1)}/${pad(date.getDate())} ${pad(date.getHours())}:${pad(date.getMinutes())}`;
}

export default function DevicesScreen({ onBack }: { onBack: () => void }) {
  const { theme, type } = useTheme();
  const [items, setItems] = useState<DeviceItem[]>([]);
  const [currentId, setCurrentId] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [removingId, setRemovingId] = useState<string | null>(null);

  const load = useCallback(async (opts: { silent?: boolean } = {}) => {
    if (!opts.silent) setLoading(true);
    setError(null);
    try {
      const res = await listDevices();
      setItems(res.items ?? []);
      setCurrentId(res.current_device_id ?? null);
    } catch (err) {
      setError(err instanceof Error ? err.message : '没接上，再试一次');
    } finally {
      setLoading(false);
      setRefreshing(false);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  const confirmRemove = (device: DeviceItem) => {
    const isCurrent = device.device_id === currentId;
    Alert.alert(
      isCurrent ? '注销当前设备' : '注销设备',
      isCurrent ? '注销后这台设备会退出登录，需要重新登录。' : '这台设备将被远程退出登录。',
      [
        { text: '取消', style: 'cancel' },
        {
          text: '注销',
          style: 'destructive',
          onPress: async () => {
            setRemovingId(device.device_id);
            try {
              await removeDevice(device.device_id);
              setItems((prev) => prev.filter((d) => d.device_id !== device.device_id));
              if (isCurrent) setCurrentId(null);
            } catch (err) {
              Alert.alert('注销没成功', err instanceof Error ? err.message : '再试一次');
            } finally {
              setRemovingId(null);
            }
          },
        },
      ],
    );
  };

  return (
    <Screen padded={false}>
      <AppBar title="已登录设备" subtitle={items.length ? `${items.length} 台设备` : undefined} onBack={onBack} />
      {loading ? (
        <Loading label="正在读取设备列表" />
      ) : error ? (
        <ErrorState message={error} onRetry={() => void load()} />
      ) : items.length === 0 ? (
        <EmptyState
          title="还没有设备记录"
          description="在其他设备登录后会出现在这里"
          icon={<Ionicons name="hardware-chip-outline" size={22} color={theme.her} />}
        />
      ) : (
        <ScrollView
          contentContainerStyle={styles.body}
          showsVerticalScrollIndicator={false}
          refreshControl={
            <RefreshControl
              refreshing={refreshing}
              onRefresh={() => {
                setRefreshing(true);
                void load({ silent: true });
              }}
              colors={[theme.accent]}
              tintColor={theme.accent}
            />
          }
        >
          <View style={[styles.card, { backgroundColor: theme.surface, borderColor: theme.line }]}>
            {items.map((device, idx) => {
              const isCurrent = device.device_id === currentId;
              return (
                <View key={device.device_id}>
                  {idx > 0 ? <Divider /> : null}
                  <View style={styles.row}>
                    <View style={[styles.iconTile, { backgroundColor: theme.surface2, borderColor: theme.line }]}>
                      <Ionicons name="phone-portrait-outline" size={18} color={theme.accent} />
                    </View>
                    <View style={{ flex: 1 }}>
                      <Text style={[type.body, { color: theme.text, fontSize: 16 }]} numberOfLines={1}>
                        {platformLabel(device.platform)}
                        {isCurrent ? '（当前设备）' : ''}
                      </Text>
                      <Text style={[type.meta, { color: theme.text3, marginTop: 2 }]} numberOfLines={1}>
                        {device.app_version ? `版本 ${device.app_version} · ` : ''}
                        {formatSeen(device.last_seen)}
                      </Text>
                    </View>
                    <Pressable
                      onPress={() => confirmRemove(device)}
                      disabled={removingId === device.device_id}
                      style={[styles.removeBtn, { borderColor: theme.danger, opacity: removingId === device.device_id ? 0.5 : 1 }]}
                      accessibilityRole="button"
                      accessibilityLabel={`注销 ${platformLabel(device.platform)} 设备`}
                      accessibilityState={{ disabled: removingId === device.device_id }}
                    >
                      <Text style={[type.meta, { color: theme.danger, fontWeight: '600' }]}>注销</Text>
                    </Pressable>
                  </View>
                </View>
              );
            })}
          </View>
          <Text style={[type.meta, { color: theme.text3, marginTop: space.md, textAlign: 'center' }]}>
            发现不认识的设备，请尽快注销并修改密码
          </Text>
        </ScrollView>
      )}
    </Screen>
  );
}

function Divider() {
  const { theme } = useTheme();
  return <View style={[styles.divider, { backgroundColor: theme.line }]} />;
}

const styles = StyleSheet.create({
  body: { paddingHorizontal: space.lg, paddingTop: space.md, paddingBottom: 60 },
  card: { borderRadius: radius.card, borderWidth: StyleSheet.hairlineWidth, overflow: 'hidden' },
  row: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: space.md,
    minHeight: 64,
    paddingHorizontal: space.lg,
    paddingVertical: 10,
  },
  iconTile: {
    width: 36,
    height: 36,
    borderRadius: radius.sm,
    borderWidth: StyleSheet.hairlineWidth,
    alignItems: 'center',
    justifyContent: 'center',
  },
  divider: { height: StyleSheet.hairlineWidth, marginLeft: space.lg },
  removeBtn: {
    height: 32,
    paddingHorizontal: space.md,
    borderRadius: radius.button,
    borderWidth: 1,
    alignItems: 'center',
    justifyContent: 'center',
  },
});
