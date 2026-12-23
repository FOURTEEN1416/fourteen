/**
 * 设置页（真实生效，不做假开关）。
 *
 * 信息架构见 `settingsSections.ts`（纯结构，可单测）：
 * - 账号与安全：账号总览 / 改密 / 应用锁 / 协议 / 导出 / 设备 / 无障碍手机操控；
 * - 模型与语音：模型设置、语音供应商；
 * - 设备与端侧：手机状态、端侧引擎；
 * - 陪伴与安全：未成年人守护模式（默认关）、新消息提醒、通知中心、减少动效；
 * - 内容与收藏：插件与能力、记忆库、知识库、收藏的消息；
 * - 运行与关于：运行状态、意见反馈、关于、服务器地址。
 * 主题 / 字号为本地显示偏好，在「显示」分组内就地展开选择。
 */

import React, { useEffect, useState } from 'react';
import { Alert, AppState, Pressable, ScrollView, StyleSheet, Text, View } from 'react-native';
import { Ionicons } from '@expo/vector-icons';

import { getBaseUrl } from '../../api/client';
import { getUnreadSummary, unreadTotal } from '../../api/noticeApi';
import { AppBar, Badge, Screen, Toggle } from '../../components/ui';
import { useApp } from '../../store/appStore';
import { useAppNavigate } from '../../navigation/appNavigate';
import { useTheme } from '../../theme/ThemeProvider';
import { radius, rowH, space, touch } from '../../theme/tokens';
import {
  deviceBridgeAvailable,
  deviceIsEnabled,
  deviceOpenSettings,
} from '../../lib/deviceBridgeNative';
import { bridgeStatusModel, bridgeStatusCopy, type BridgeStatus } from './deviceBridgeStatus';
import { buildSettingsSections, type SettingEntry } from './settingsSections';

const THEMES: Array<{ key: 'daylight' | 'paper'; label: string }> = [
  { key: 'daylight', label: '日间' },
  { key: 'paper', label: '纸感' },
];

const FONTS: Array<{ value: number; label: string }> = [
  { value: 0.92, label: '小' },
  { value: 1, label: '标准' },
  { value: 1.08, label: '大' },
];

export default function SettingsScreen({ onBack }: { onBack: () => void }) {
  const { theme, type } = useTheme();
  const settings = useApp((s) => s.settings);
  const features = useApp((s) => s.features);
  const updateSettings = useApp((s) => s.updateSettings);
  const logout = useApp((s) => s.logout);
  const boot = useApp((s) => s.boot);
  const go = useAppNavigate();
  const [openPick, setOpenPick] = useState<'theme' | 'font' | null>(null);
  const [unread, setUnread] = useState(0);
  const [bridgeStatus, setBridgeStatus] = useState<BridgeStatus>('unsupported');

  useEffect(() => {
    let alive = true;
    getUnreadSummary()
      .then((res) => {
        if (alive) setUnread(unreadTotal(res));
      })
      .catch(() => undefined);

    const refreshBridge = async () => {
      const available = deviceBridgeAvailable();
      const enabled = await deviceIsEnabled();
      if (alive) setBridgeStatus(bridgeStatusModel(available, enabled));
    };
    void refreshBridge();

    // 回到前台时回读无障碍服务状态（系统设置里可能刚开过）。
    const onAppState = (state: string) => {
      if (state === 'active') void refreshBridge();
    };
    const sub = AppState.addEventListener('change', onAppState);

    return () => {
      alive = false;
      sub?.remove?.();
    };
  }, []);

  const meName = boot?.user?.display_name || boot?.user?.username || '你';
  const serverUrl = getBaseUrl().replace(/^https?:\/\//, '');
  // 字段沿用旧 `roleplay_mode`：guard / 旧 off = 守护开启；unguarded / 旧 on = 完整模式（默认）。
  // 设置页仅暴露单一「未成年人守护模式」保护开关，默认关闭。
  const guardian = settings.roleplay_mode === 'guard' || settings.roleplay_mode === 'off';

  const sections = buildSettingsSections();

  const confirmLogout = () => {
    Alert.alert('退出登录', '退出后要重新登录才能找到她们。', [
      { text: '再想想', style: 'cancel' },
      {
        text: '退出',
        style: 'destructive',
        onPress: () => {
          void logout();
        },
      },
    ]);
  };

  const renderEntry = (entry: SettingEntry) => {
    if (entry.toggle === 'roleplay_mode') {
      return (
        <ToggleRow
          title={entry.title}
          subtitle={entry.subtitle}
          value={guardian}
          onChange={(v) => updateSettings({ roleplay_mode: v ? 'guard' : 'unguarded' })}
        />
      );
    }
    if (entry.toggle === 'notifications_enabled') {
      return (
        <ToggleRow
          title={entry.title}
          subtitle={features.push ? entry.subtitle : '当前设备暂不支持推送'}
          value={settings.notifications_enabled && features.push}
          disabled={!features.push}
          onChange={(v) => updateSettings({ notifications_enabled: v })}
        />
      );
    }
    if (entry.toggle === 'reduce_motion') {
      return (
        <ToggleRow
          title={entry.title}
          subtitle={entry.subtitle}
          value={settings.reduce_motion}
          onChange={(v) => updateSettings({ reduce_motion: v })}
        />
      );
    }

    const badge = entry.key === 'notify-center' ? unread : undefined;
    return (
      <EntryRow
        icon={entry.icon}
        title={entry.title}
        subtitle={entry.subtitle}
        badge={badge}
        onPress={() => go(entry.route ?? '', () => undefined)}
      />
    );
  };

  return (
    <Screen padded={false}>
      <AppBar title="设置" onBack={onBack} />
      <ScrollView contentContainerStyle={styles.body} showsVerticalScrollIndicator={false}>
        {sections.map((section, sectionIdx) => (
          <View key={section.id}>
            <Section title={section.title} />
            <View style={[styles.card, { backgroundColor: theme.surface, borderColor: theme.line }]}>
              {section.id === 'account' ? (
                <>
                  <View style={styles.row}>
                    <View style={[styles.entryIcon, { backgroundColor: theme.surface2, borderColor: theme.line }]}>
                      <Ionicons name="person-outline" size={20} color={theme.accent} />
                    </View>
                    <View style={styles.entryText}>
                      <Text style={[type.body, { color: theme.text, fontSize: 16 }]} numberOfLines={1}>
                        当前账号
                      </Text>
                      <Text style={[type.meta, { color: theme.text2, marginTop: 2 }]} numberOfLines={1}>
                        {meName}
                      </Text>
                    </View>
                  </View>
                  <Divider />
                </>
              ) : null}

              {section.entries.map((entry, entryIdx) => (
                <View key={entry.key}>
                  {entryIdx > 0 || section.id === 'account' ? <Divider /> : null}
                  {renderEntry(entry)}
                </View>
              ))}

              {section.id === 'account' ? (
                <>
                  <Divider />
                  <BridgeRow status={bridgeStatus} onOpenSettings={() => deviceOpenSettings()} />
                  <Divider />
                  <Pressable
                    onPress={confirmLogout}
                    style={styles.row}
                    accessibilityRole="button"
                    accessibilityLabel="退出登录"
                    hitSlop={{ top: space.sm, bottom: space.sm }}
                  >
                    <Text style={[type.body, { color: theme.danger, fontSize: 16, flexShrink: 1 }]}>
                      退出登录
                    </Text>
                    <Ionicons name="chevron-forward" size={15} color={theme.text3} />
                  </Pressable>
                </>
              ) : null}

              {section.id === 'runtime-about' ? (
                <>
                  <Divider />
                  <View style={styles.row}>
                    <Text style={[type.body, { color: theme.text, fontSize: 16, flexShrink: 1 }]}>服务器</Text>
                    <Text style={[type.meta, { color: theme.text2, flexShrink: 1, minWidth: 0 }]} numberOfLines={1}>
                      {serverUrl}
                    </Text>
                  </View>
                </>
              ) : null}
            </View>
            {sectionIdx === sections.length - 1 ? (
              <Text style={[type.meta, { color: theme.text3, textAlign: 'center', marginTop: space.lg }]}>
                唯一的你 · 把这里当成只属于你的地方
              </Text>
            ) : null}
          </View>
        ))}

        <Section title="显示" />
        <View style={[styles.card, { backgroundColor: theme.surface, borderColor: theme.line }]}>
          <PickGroup
            label="主题"
            value={THEMES.find((t) => t.key === settings.theme)?.label ?? '日间'}
            open={openPick === 'theme'}
            onToggle={() => setOpenPick(openPick === 'theme' ? null : 'theme')}
            options={THEMES.map((t) => ({ key: t.key, label: t.label }))}
            selectedKey={settings.theme}
            onSelect={(k) => {
              updateSettings({ theme: k as 'daylight' | 'paper' });
              setOpenPick(null);
            }}
          />
          <Divider />
          <PickGroup
            label="字号"
            value={FONTS.find((f) => Math.abs(settings.font_scale - f.value) < 0.01)?.label ?? '标准'}
            open={openPick === 'font'}
            onToggle={() => setOpenPick(openPick === 'font' ? null : 'font')}
            options={FONTS.map((f) => ({ key: String(f.value), label: f.label }))}
            selectedKey={String(settings.font_scale)}
            onSelect={(k) => {
              updateSettings({ font_scale: Number(k) });
              setOpenPick(null);
            }}
          />
        </View>
      </ScrollView>
    </Screen>
  );
}

function Section({ title }: { title: string }) {
  const { theme, type } = useTheme();
  return (
    <Text style={[styles.section, type.eyebrow, { color: theme.text2 }]} accessibilityRole="header">
      {title}
    </Text>
  );
}

/**
 * 一行「当前值 + 箭头」，点开就在卡片内展开选项列表（行 → 选项 → 勾选）。
 * 同一时间只展开一组，选完自动收起。
 */
function PickGroup({
  label,
  value,
  open,
  onToggle,
  options,
  selectedKey,
  onSelect,
}: {
  label: string;
  value: string;
  open: boolean;
  onToggle: () => void;
  options: Array<{ key: string; label: string }>;
  selectedKey: string;
  onSelect: (key: string) => void;
}) {
  const { theme, type } = useTheme();
  return (
    <>
      <Pressable
        onPress={onToggle}
        style={styles.row}
        accessibilityRole="button"
        accessibilityLabel={label}
        accessibilityState={{ expanded: open }}
      >
        <Text style={[type.body, { color: theme.text, fontSize: 16, flexShrink: 1 }]}>{label}</Text>
        <View style={styles.valueWrap}>
          <Text style={[type.meta, { color: theme.text2 }]} numberOfLines={1}>
            {value}
          </Text>
          <Ionicons name={open ? 'chevron-up' : 'chevron-forward'} size={15} color={theme.text3} />
        </View>
      </Pressable>
      {open
        ? options.map((o) => {
            const selected = o.key === selectedKey;
            return (
              <Pressable
                key={o.key}
                onPress={() => onSelect(o.key)}
                style={styles.optionRow}
                accessibilityRole="button"
                accessibilityState={{ selected }}
              >
                <Text
                  style={[
                    type.body,
                    { color: selected ? theme.text : theme.text2, fontSize: 15, flex: 1, minWidth: 0 },
                  ]}
                >
                  {o.label}
                </Text>
                {selected ? <Ionicons name="checkmark" size={17} color={theme.her} /> : null}
              </Pressable>
            );
          })
        : null}
    </>
  );
}

function EntryRow({
  icon,
  title,
  subtitle,
  badge,
  onPress,
}: {
  icon: string;
  title: string;
  subtitle: string;
  badge?: number;
  onPress: () => void;
}) {
  const { theme, type } = useTheme();
  return (
    <Pressable
      onPress={onPress}
      style={styles.row}
      accessibilityRole="button"
      accessibilityLabel={title}
    >
      <View style={[styles.entryIcon, { backgroundColor: theme.surface2, borderColor: theme.line }]}>
        <Ionicons name={icon as keyof typeof Ionicons.glyphMap} size={20} color={theme.accent} />
      </View>
      <View style={styles.entryText}>
        <Text style={[type.body, { color: theme.text, fontSize: 16 }]} numberOfLines={1}>
          {title}
        </Text>
        <Text style={[type.meta, { color: theme.text2, marginTop: 2 }]} numberOfLines={2}>
          {subtitle}
        </Text>
      </View>
      {badge ? <Badge count={badge} /> : null}
      <Ionicons name="chevron-forward" size={15} color={theme.text3} />
    </Pressable>
  );
}

function ToggleRow({
  title,
  subtitle,
  value,
  onChange,
  disabled,
}: {
  title: string;
  subtitle: string;
  value: boolean;
  onChange: (v: boolean) => void;
  disabled?: boolean;
}) {
  const { theme, type } = useTheme();
  return (
    <View style={styles.row}>
      <View style={styles.entryText}>
        <Text style={[type.body, { color: theme.text, fontSize: 16 }]} numberOfLines={1}>
          {title}
        </Text>
        <Text style={[type.meta, { color: theme.text2, marginTop: 2 }]} numberOfLines={2}>
          {subtitle}
        </Text>
      </View>
      <Toggle
        value={value}
        onChange={onChange}
        disabled={disabled}
        accessibilityLabel={title}
      />
    </View>
  );
}

/** 无障碍手机操控：桥不可用 / 已开启时不可点，未开启时跳系统设置。 */
function BridgeRow({ status, onOpenSettings }: { status: BridgeStatus; onOpenSettings: () => void }) {
  const { theme, type } = useTheme();
  const copy = bridgeStatusCopy(status);
  const tappable = status === 'disabled';
  return (
    <Pressable
      onPress={() => {
        if (tappable) onOpenSettings();
      }}
      disabled={!tappable}
      style={styles.row}
      accessibilityRole="button"
      accessibilityLabel={copy.title}
      accessibilityState={{ disabled: !tappable, checked: copy.enabled }}
    >
      <View style={[styles.entryIcon, { backgroundColor: theme.surface2, borderColor: theme.line }]}>
        <Ionicons name="accessibility-outline" size={20} color={theme.accent} />
      </View>
      <View style={styles.entryText}>
        <Text style={[type.body, { color: theme.text, fontSize: 16 }]} numberOfLines={1}>
          {copy.title}
        </Text>
        <Text style={[type.meta, { color: theme.text2, marginTop: 2 }]} numberOfLines={2}>
          {copy.hint}
        </Text>
      </View>
      {copy.action ? (
        <Text style={[type.meta, { color: tappable ? theme.accent : theme.text3, flexShrink: 0 }]}>
          {copy.action}
        </Text>
      ) : (
        <Ionicons name="chevron-forward" size={15} color={theme.text3} />
      )}
    </Pressable>
  );
}

function Divider() {
  const { theme } = useTheme();
  return <View style={[styles.divider, { backgroundColor: theme.line }]} />;
}

const styles = StyleSheet.create({
  body: { paddingHorizontal: space.lg, paddingTop: space.md, paddingBottom: 122 },
  section: {
    marginTop: space.lg,
    marginBottom: space.sm,
  },
  card: {
    width: '100%',
    marginBottom: space.sm,
    borderRadius: radius.card,
    borderWidth: StyleSheet.hairlineWidth,
    overflow: 'hidden',
  },
  row: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
    gap: space.md,
    minHeight: rowH.setting,
    paddingHorizontal: space.lg,
    paddingVertical: 10,
  },
  entryText: { flex: 1, minWidth: 0, gap: 2 },
  divider: { height: StyleSheet.hairlineWidth, marginLeft: space.lg },
  entryIcon: {
    width: 36,
    height: 36,
    borderRadius: radius.sm,
    borderWidth: StyleSheet.hairlineWidth,
    alignItems: 'center',
    justifyContent: 'center',
  },
  valueWrap: { flexDirection: 'row', alignItems: 'center', gap: 6, minWidth: 0 },
  optionRow: {
    flexDirection: 'row',
    alignItems: 'center',
    minHeight: touch.min,
    paddingHorizontal: space.lg,
    paddingLeft: space.lg + 8,
    backgroundColor: 'transparent',
  },
});
