/**
 * 设置页（真实生效，不做假开关）。
 *
 * 分区：
 * - 显示：主题（日间 / 纸感，仅浅色）、字号（跟随 ThemeProvider 的 fontScale）。
 * - 动效与提醒：减少动效、新消息提醒（后端推送未开通时禁用并说明）。
 * - 设备感知：手机状态、端侧引擎。
 * - 能力与记忆：插件与能力、记忆库、知识库。
 * - 收藏：收藏的消息。
 * - 守护模式：未成年人守护模式（默认关闭，开启才切守护对话分支）。
 * - 账号与安全：账号总览、改密、应用锁、协议、导出、设备、退出登录。
 * - 通知：通知中心。
 * - 模型与语音：模型设置、语音供应商。
 * - 支持与关于：运行状态、意见反馈、关于、服务器地址。
 */

import React, { useEffect, useState } from 'react';
import { Alert, Pressable, ScrollView, StyleSheet, Switch, Text, View } from 'react-native';
import { Ionicons } from '@expo/vector-icons';
import Constants from 'expo-constants';

import { getBaseUrl } from '../../api/client';
import { getUnreadSummary, unreadTotal } from '../../api/noticeApi';
import { AppBar, Badge, Screen } from '../../components/ui';
import { useApp } from '../../store/appStore';
import { useAppNavigate } from '../../navigation/appNavigate';
import { useTheme } from '../../theme/ThemeProvider';
import { radius, rowH, space } from '../../theme/tokens';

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

  useEffect(() => {
    let alive = true;
    getUnreadSummary()
      .then((res) => {
        if (alive) setUnread(unreadTotal(res));
      })
      .catch(() => undefined);
    return () => {
      alive = false;
    };
  }, []);

  const meName = boot?.user?.display_name || boot?.user?.username || '你';
  const version = Constants.expoConfig?.version ?? '—';
  const serverUrl = getBaseUrl().replace(/^https?:\/\//, '');
  // 字段沿用旧 `roleplay_mode`：guard / 旧 off = 守护开启；unguarded / 旧 on = 完整模式（默认）。
  // 设置页仅暴露单一「未成年人守护模式」保护开关。
  const guardian = settings.roleplay_mode === 'guard' || settings.roleplay_mode === 'off';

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

  return (
    <Screen padded={false}>
      <AppBar title="设置" onBack={onBack} />
      <ScrollView contentContainerStyle={styles.body} showsVerticalScrollIndicator={false}>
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

        <Section title="动效与提醒" />
        <View style={[styles.card, { backgroundColor: theme.surface, borderColor: theme.line }]}>
          <ToggleRow
            title="减少动效"
            subtitle="关闭动画与转圈，保留静态界面"
            value={settings.reduce_motion}
            onChange={(v) => updateSettings({ reduce_motion: v })}
          />
          <Divider />
          <ToggleRow
            title="新消息提醒"
            subtitle={features.push ? '她在想你的时候会提醒你' : '当前设备暂不支持推送'}
            value={settings.notifications_enabled && features.push}
            disabled={!features.push}
            onChange={(v) => updateSettings({ notifications_enabled: v })}
          />
        </View>

        <Section title="设备感知" />
        <View style={[styles.card, { backgroundColor: theme.surface, borderColor: theme.line }]}>
          <EntryRow
            icon="phone-portrait-outline"
            title="手机状态"
            subtitle="电量、位置城市与应用使用摘要"
            onPress={() => go('/settings/device-sense', () => undefined)}
          />
          <Divider />
          <EntryRow
            icon="hardware-chip-outline"
            title="端侧引擎"
            subtitle="本地执行重任务，可审批或取消"
            onPress={() => go('/settings/dsh-engine', () => undefined)}
          />
        </View>

        <Section title="能力与记忆" />
        <View style={[styles.card, { backgroundColor: theme.surface, borderColor: theme.line }]}>
          <EntryRow
            icon="apps-outline"
            title="插件与能力"
            subtitle="天气、搜索、提醒等能力"
            onPress={() => go('/settings/plugins', () => undefined)}
          />
          <Divider />
          <EntryRow
            icon="bookmark-outline"
            title="记忆库"
            subtitle="她记得的事实与经历"
            onPress={() => go('/settings/memories', () => undefined)}
          />
          <Divider />
          <EntryRow
            icon="book-outline"
            title="知识库"
            subtitle="入库资料，回答时会引用"
            onPress={() => go('/settings/knowledge', () => undefined)}
          />
        </View>

        <Section title="收藏" />
        <View style={[styles.card, { backgroundColor: theme.surface, borderColor: theme.line }]}>
          <EntryRow
            icon="star-outline"
            title="收藏的消息"
            subtitle="你收藏过的消息"
            onPress={() => go('/favorites', () => undefined)}
          />
        </View>

        <Section title="守护模式" />
        <View style={[styles.card, { backgroundColor: theme.surface, borderColor: theme.line }]}>
          <ToggleRow
            title="未成年人守护模式"
            subtitle="默认关闭；开启后切换为未成年人守护对话"
            value={guardian}
            onChange={(v) => updateSettings({ roleplay_mode: v ? 'guard' : 'unguarded' })}
          />
        </View>

        <Section title="账号与安全" />
        <View style={[styles.card, { backgroundColor: theme.surface, borderColor: theme.line }]}>
          <View style={styles.row}>
            <View style={[styles.entryIcon, { backgroundColor: theme.surface2, borderColor: theme.line }]}>
              <Ionicons name="person-outline" size={18} color={theme.accent} />
            </View>
            <Text style={[type.body, { color: theme.text, fontSize: 16, flex: 1 }]}>当前账号</Text>
            <Text style={[type.meta, { color: theme.text2 }]} numberOfLines={1}>
              {meName}
            </Text>
          </View>
          <Divider />
          <EntryRow
            icon="person-circle-outline"
            title="账号总览"
            subtitle="账号资料、协议、导出与设备"
            onPress={() => go('/settings/account', () => undefined)}
          />
          <Divider />
          <EntryRow
            icon="key-outline"
            title="修改密码"
            subtitle="定期更换，保障账号安全"
            onPress={() => go('/settings/account/password', () => undefined)}
          />
          <Divider />
          <EntryRow
            icon="lock-closed-outline"
            title="应用锁"
            subtitle="指纹、人脸或 6 位 PIN 解锁"
            onPress={() => go('/settings/app-lock', () => undefined)}
          />
          <Divider />
          <EntryRow
            icon="document-text-outline"
            title="协议与同意"
            subtitle="同意状态、版本与撤回操作"
            onPress={() => go('/settings/account/consent', () => undefined)}
          />
          <Divider />
          <EntryRow
            icon="download-outline"
            title="数据导出"
            subtitle="导出清单与聊天记录"
            onPress={() => go('/settings/account/export', () => undefined)}
          />
          <Divider />
          <EntryRow
            icon="hardware-chip-outline"
            title="已登录设备"
            subtitle="查看并远程退出其他设备"
            onPress={() => go('/settings/account/devices', () => undefined)}
          />
          <Divider />
          <Pressable onPress={confirmLogout} style={styles.row} accessibilityRole="button" accessibilityLabel="退出登录">
            <Text style={[type.body, { color: theme.danger, fontSize: 16 }]}>退出登录</Text>
            <Ionicons name="chevron-forward" size={15} color={theme.text3} />
          </Pressable>
        </View>

        <Section title="通知" />
        <View style={[styles.card, { backgroundColor: theme.surface, borderColor: theme.line }]}>
          <EntryRow
            icon="notifications-outline"
            title="通知中心"
            subtitle="公告、通知与主动搭话"
            badge={unread}
            onPress={() => go('/notices', () => undefined)}
          />
        </View>

        <Section title="模型与语音" />
        <View style={[styles.card, { backgroundColor: theme.surface, borderColor: theme.line }]}>
          <EntryRow
            icon="sparkles-outline"
            title="模型设置"
            subtitle="供应商、模型与自定义密钥"
            onPress={() => go('/settings/ai', () => undefined)}
          />
          <Divider />
          <EntryRow
            icon="mic-outline"
            title="语音供应商"
            subtitle="引擎、地址与音色"
            onPress={() => go('/settings/voice-ai', () => undefined)}
          />
        </View>

        <Section title="支持与关于" />
        <View style={[styles.card, { backgroundColor: theme.surface, borderColor: theme.line }]}>
          <EntryRow
            icon="stats-chart-outline"
            title="运行状态"
            subtitle="服务状态与异常提醒"
            onPress={() => go('/settings/diagnostics', () => undefined)}
          />
          <Divider />
          <EntryRow
            icon="chatbox-ellipses-outline"
            title="意见反馈"
            subtitle="问题报错与建议想法"
            onPress={() => go('/settings/feedback', () => undefined)}
          />
          <Divider />
          <EntryRow
            icon="information-circle-outline"
            title="关于"
            subtitle={`版本 ${version}`}
            onPress={() => go('/settings/about', () => undefined)}
          />
          <Divider />
          <View style={styles.row}>
            <Text style={[type.body, { color: theme.text, fontSize: 16 }]}>服务器</Text>
            <Text style={[type.meta, { color: theme.text2 }]} numberOfLines={1}>
              {serverUrl}
            </Text>
          </View>
        </View>

        <Text style={[type.meta, { color: theme.text3, textAlign: 'center', marginTop: space.lg }]}>
          唯一的你 · 把这里当成只属于你的地方
        </Text>
      </ScrollView>
    </Screen>
  );
}

function Section({ title }: { title: string }) {
  const { theme, type } = useTheme();
  return (
    <Text style={[styles.section, type.eyebrow, { color: theme.text2 }]}>{title}</Text>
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
        accessibilityState={{ expanded: open }}
      >
        <Text style={[type.body, { color: theme.text, fontSize: 16 }]}>{label}</Text>
        <View style={styles.valueWrap}>
          <Text style={[type.meta, { color: theme.text2 }]}>{value}</Text>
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
                    { color: selected ? theme.text : theme.text2, fontSize: 15, flex: 1 },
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
  icon: keyof typeof Ionicons.glyphMap;
  title: string;
  subtitle: string;
  badge?: number;
  onPress: () => void;
}) {
  const { theme, type } = useTheme();
  return (
    <Pressable onPress={onPress} style={styles.row} accessibilityRole="button" accessibilityLabel={title}>
      <View style={[styles.entryIcon, { backgroundColor: theme.surface2, borderColor: theme.line }]}>
        <Ionicons name={icon} size={18} color={theme.accent} />
      </View>
      <View style={{ flex: 1 }}>
        <Text style={[type.body, { color: theme.text, fontSize: 16 }]} numberOfLines={1}>
          {title}
        </Text>
        <Text style={[type.meta, { color: theme.text3, marginTop: 2 }]} numberOfLines={1}>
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
      <View style={{ flex: 1 }}>
        <Text style={[type.body, { color: theme.text, fontSize: 16 }]} numberOfLines={1}>
          {title}
        </Text>
        <Text style={[type.meta, { color: theme.text3, marginTop: 2 }]} numberOfLines={1}>
          {subtitle}
        </Text>
      </View>
      <Switch
        value={value}
        onValueChange={onChange}
        disabled={disabled}
        trackColor={{ true: theme.accent, false: theme.line }}
        thumbColor={theme.switchThumb}
      />
    </View>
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
  divider: { height: StyleSheet.hairlineWidth, marginLeft: space.lg },
  entryIcon: {
    width: 36,
    height: 36,
    borderRadius: radius.sm,
    borderWidth: StyleSheet.hairlineWidth,
    alignItems: 'center',
    justifyContent: 'center',
  },
  valueWrap: { flexDirection: 'row', alignItems: 'center', gap: 6 },
  optionRow: {
    flexDirection: 'row',
    alignItems: 'center',
    minHeight: 48,
    paddingHorizontal: space.lg,
    paddingLeft: space.lg + 8,
    backgroundColor: 'transparent',
  },
});
