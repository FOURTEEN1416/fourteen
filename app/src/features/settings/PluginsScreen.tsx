/**
 * 插件与能力（1.7.0）：真实调用 GET /settings/plugins。
 *
 * - 按 category 分组展示名称 / 描述 / 图标；共享 Toggle 开关真实 PATCH，乐观更新 + 失败回滚。
 * - configurable 且带 config_schema 时渲染真实配置项（文本 / 开关 / 数字 / 下拉），保存 config；
 *   无 schema 不造假配置框。
 * - 有 runtime/engine 信号时标注「云端执行 / 本机执行」中文位置，不暴露英文 runtime 字段。
 * - 下拉刷新 / 错误重试 / 空态 / loading 齐全；头部展示已启用数量。
 */

import React, { useCallback, useEffect, useState } from 'react';
import {
  Alert,
  KeyboardAvoidingView,
  Platform,
  Pressable,
  RefreshControl,
  ScrollView,
  StyleSheet,
  Text,
  TextInput,
  View,
} from 'react-native';
import { Ionicons } from '@expo/vector-icons';

import { getPlugins, patchPlugin } from '../../api/appApi';
import { AppBar, EmptyState, ErrorState, Loading, Screen, Toggle } from '../../components/ui';
import type { PluginConfigSchemaField, PluginItem } from '../../shared/contracts';
import { useTheme } from '../../theme/ThemeProvider';
import { radius, space } from '../../theme/tokens';
import { runtimeLocationLabel } from '../../lib/runtimeLocation';
import { groupPluginsByCategory, pluginIconName } from './lib';

type ConfigDraft = Record<string, unknown>;

function fieldValue(field: PluginConfigSchemaField, config: ConfigDraft): unknown {
  const existing = config[field.key];
  if (existing !== undefined) return existing;
  return field.default;
}

function coerceField(field: PluginConfigSchemaField, raw: unknown): unknown {
  switch (field.type) {
    case 'boolean':
      return Boolean(raw);
    case 'number': {
      const n = Number(raw);
      return Number.isNaN(n) ? 0 : n;
    }
    case 'select':
      return raw === undefined || raw === null ? '' : String(raw);
    default:
      return raw === undefined || raw === null ? '' : String(raw);
  }
}

export default function PluginsScreen({ onBack }: { onBack: () => void }) {
  const { theme, type } = useTheme();
  const [items, setItems] = useState<PluginItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [savingId, setSavingId] = useState<string | null>(null);
  const [openConfigId, setOpenConfigId] = useState<string | null>(null);
  const [configDraft, setConfigDraft] = useState<ConfigDraft>({});

  const load = useCallback(async (opts: { silent?: boolean } = {}) => {
    if (!opts.silent) setLoading(true);
    setError(null);
    try {
      const res = await getPlugins();
      setItems(res.items ?? []);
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

  const onRefresh = useCallback(() => {
    setRefreshing(true);
    void load({ silent: true });
  }, [load]);

  const applyToggle = useCallback(
    async (plugin: PluginItem, next: boolean) => {
      // 乐观更新：开关手感不等网络；失败回滚到原态。
      setItems((prev) => prev.map((p) => (p.id === plugin.id ? { ...p, enabled: next } : p)));
      setSavingId(plugin.id);
      try {
        const res = await patchPlugin(plugin.id, { enabled: next });
        setItems((prev) => prev.map((p) => (p.id === plugin.id ? res.item : p)));
      } catch (err) {
        setItems((prev) => prev.map((p) => (p.id === plugin.id ? { ...p, enabled: plugin.enabled } : p)));
        Alert.alert('没切换成功', err instanceof Error ? err.message : '再试一次');
      } finally {
        setSavingId(null);
      }
    },
    [],
  );

  const openConfig = useCallback((plugin: PluginItem) => {
    if (openConfigId === plugin.id) {
      setOpenConfigId(null);
      return;
    }
    const draft: ConfigDraft = {};
    for (const field of plugin.config_schema?.fields ?? []) {
      draft[field.key] = fieldValue(field, plugin.config ?? {});
    }
    setConfigDraft(draft);
    setOpenConfigId(plugin.id);
  }, [openConfigId]);

  const saveConfig = useCallback(
    async (plugin: PluginItem) => {
      setSavingId(plugin.id);
      try {
        const res = await patchPlugin(plugin.id, { config: configDraft });
        setItems((prev) => prev.map((p) => (p.id === plugin.id ? res.item : p)));
        setOpenConfigId(null);
      } catch (err) {
        Alert.alert('配置没保存上', err instanceof Error ? err.message : '再试一次');
      } finally {
        setSavingId(null);
      }
    },
    [configDraft],
  );

  const enabledCount = items.filter((p) => p.enabled).length;
  const groups = groupPluginsByCategory(items);

  return (
    <Screen padded={false}>
      <AppBar
        title="插件与能力"
        subtitle={items.length ? `已启用 ${enabledCount} / 共 ${items.length}` : undefined}
        onBack={onBack}
      />
      <KeyboardAvoidingView
        behavior={Platform.OS === 'ios' ? 'padding' : undefined}
        style={{ flex: 1 }}
      >
        {loading ? (
          <Loading label="正在加载能力清单" />
        ) : error ? (
          <ErrorState message={error} onRetry={() => void load()} />
        ) : items.length === 0 ? (
          <EmptyState
            title="还没有可用能力"
            description="天气、搜索、提醒等能力会在这里出现"
            icon={<Ionicons name="apps-outline" size={22} color={theme.her} />}
          />
        ) : (
          <ScrollView
            contentContainerStyle={styles.body}
            keyboardShouldPersistTaps="handled"
            showsVerticalScrollIndicator={false}
            refreshControl={
              <RefreshControl refreshing={refreshing} onRefresh={onRefresh} colors={[theme.accent]} tintColor={theme.accent} />
            }
          >
            {groups.map((group) => (
              <View key={group.category} style={{ marginBottom: space.lg }}>
                <Text style={[styles.groupTitle, type.meta, { color: theme.text3 }]}>{group.category}</Text>
                <View style={[styles.card, { backgroundColor: theme.surface, borderColor: theme.line }]}>
                  {group.items.map((plugin, idx) => (
                    <PluginRow
                      key={plugin.id}
                      plugin={plugin}
                      divider={idx > 0}
                      saving={savingId === plugin.id}
                      openConfig={openConfigId === plugin.id}
                      draft={configDraft}
                      onToggle={(next) => void applyToggle(plugin, next)}
                      onOpenConfig={() => openConfig(plugin)}
                      onDraftChange={(key, value) => setConfigDraft((prev) => ({ ...prev, [key]: value }))}
                      onSaveConfig={() => void saveConfig(plugin)}
                    />
                  ))}
                </View>
              </View>
            ))}
          </ScrollView>
        )}
      </KeyboardAvoidingView>
    </Screen>
  );
}

function PluginRow({
  plugin,
  divider,
  saving,
  openConfig,
  draft,
  onToggle,
  onOpenConfig,
  onDraftChange,
  onSaveConfig,
}: {
  plugin: PluginItem;
  divider: boolean;
  saving: boolean;
  openConfig: boolean;
  draft: ConfigDraft;
  onToggle: (next: boolean) => void;
  onOpenConfig: () => void;
  onDraftChange: (key: string, value: unknown) => void;
  onSaveConfig: () => void;
}) {
  const { theme, type } = useTheme();
  const fields = plugin.config_schema?.fields ?? [];
  const hasConfig = plugin.configurable && fields.length > 0;
  const location = runtimeLocationLabel(plugin);

  return (
    <View>
      {divider ? <Divider /> : null}
      <View style={styles.row}>
        <View style={[styles.iconTile, { backgroundColor: theme.surface2, borderColor: theme.line }]}>
          <Ionicons name={pluginIconName(plugin.icon)} size={18} color={theme.accent} />
        </View>
        <View style={{ flex: 1 }}>
          <Text style={[type.body, { color: theme.text, fontSize: 16 }]} numberOfLines={1}>
            {plugin.name}
          </Text>
          {plugin.description ? (
            <Text style={[type.meta, { color: theme.text3, marginTop: 2 }]} numberOfLines={2}>
              {plugin.description}
            </Text>
          ) : null}
          {location ? (
            <View
              style={[styles.runtimeChip, { backgroundColor: theme.surface2, borderColor: theme.line }]}
            >
              <Text style={[type.meta, { color: theme.text3 }]}>{location}</Text>
            </View>
          ) : null}
        </View>
        <Toggle
          value={plugin.enabled}
          disabled={saving}
          onChange={onToggle}
          accessibilityLabel={`${plugin.name}开关`}
        />
      </View>

      {hasConfig ? (
        <View style={styles.configWrap}>
          <Pressable
            onPress={onOpenConfig}
            style={styles.configToggle}
            accessibilityRole="button"
            accessibilityLabel={openConfig ? `收起 ${plugin.name} 配置` : `展开 ${plugin.name} 配置`}
            accessibilityState={{ expanded: openConfig }}
          >
            <Text style={[type.meta, { color: theme.text2 }]}>配置</Text>
            <Ionicons name={openConfig ? 'chevron-up' : 'chevron-forward'} size={14} color={theme.text3} />
          </Pressable>
          {openConfig
            ? fields.map((field) => (
                <ConfigField
                  key={field.key}
                  field={field}
                  value={draft[field.key]}
                  onChange={(v) => onDraftChange(field.key, v)}
                />
              ))
            : null}
          {openConfig ? (
            <Pressable
              onPress={onSaveConfig}
              disabled={saving}
              style={[styles.saveBtn, { borderColor: theme.accent, backgroundColor: theme.accentSoft, opacity: saving ? 0.5 : 1 }]}
              accessibilityRole="button"
            >
              <Text style={[type.body, { color: theme.text, fontWeight: '600' }]}>保存配置</Text>
            </Pressable>
          ) : null}
        </View>
      ) : null}
    </View>
  );
}

function ConfigField({
  field,
  value,
  onChange,
}: {
  field: PluginConfigSchemaField;
  value: unknown;
  onChange: (v: unknown) => void;
}) {
  const { theme, type } = useTheme();
  const label = field.label || field.key;

  if (field.type === 'boolean') {
    return (
      <View style={styles.fieldRow}>
        <Text style={[type.meta, { color: theme.text2, flex: 1 }]}>{label}</Text>
        <Toggle
          value={Boolean(value)}
          onChange={(v) => onChange(v)}
          accessibilityLabel={`${label}开关`}
        />
      </View>
    );
  }

  if (field.type === 'select' && field.options?.length) {
    return (
      <View style={styles.fieldRow}>
        <Text style={[type.meta, { color: theme.text2, marginBottom: space.xs }]}>{label}</Text>
        <View style={styles.chipRow}>
          {field.options.map((opt) => {
            const active = String(value) === opt.value;
            return (
              <Pressable
                key={opt.value}
                onPress={() => onChange(opt.value)}
                accessibilityRole="button"
                style={[
                  styles.chip,
                  { backgroundColor: active ? theme.accentSoft : theme.surface2, borderColor: active ? theme.accent : theme.line },
                ]}
              >
                <Text style={[type.meta, { color: active ? theme.accent : theme.text2 }]}>{opt.label}</Text>
              </Pressable>
            );
          })}
        </View>
      </View>
    );
  }

  return (
    <View style={styles.fieldRow}>
      <Text style={[type.meta, { color: theme.text2, marginBottom: space.xs }]}>{label}</Text>
      <TextInput
        value={String(value ?? '')}
        onChangeText={(t) => onChange(coerceField(field, t))}
        placeholder={field.placeholder}
        placeholderTextColor={theme.text3}
        keyboardType={field.type === 'number' ? 'numeric' : 'default'}
        autoCapitalize="none"
        style={[
          styles.input,
          { color: theme.text, backgroundColor: theme.surface2, borderColor: theme.line },
        ]}
      />
    </View>
  );
}

function Divider() {
  const { theme } = useTheme();
  return <View style={[styles.divider, { backgroundColor: theme.line }]} />;
}

const styles = StyleSheet.create({
  body: { paddingHorizontal: space.lg, paddingTop: space.md, paddingBottom: 80 },
  groupTitle: { letterSpacing: 0.4, marginBottom: space.sm, marginLeft: space.xs },
  card: { borderRadius: radius.card, borderWidth: StyleSheet.hairlineWidth, overflow: 'hidden' },
  row: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: space.md,
    minHeight: 54,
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
  configWrap: { paddingHorizontal: space.lg, paddingBottom: space.md, gap: space.sm },
  configToggle: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
    paddingVertical: space.xs,
  },
  fieldRow: { paddingVertical: space.sm },
  chipRow: { flexDirection: 'row', flexWrap: 'wrap', gap: space.sm },
  chip: {
    paddingHorizontal: space.md,
    height: 30,
    borderRadius: radius.button,
    borderWidth: StyleSheet.hairlineWidth,
    alignItems: 'center',
    justifyContent: 'center',
  },
  input: {
    borderRadius: radius.input ?? 8,
    borderWidth: StyleSheet.hairlineWidth,
    paddingHorizontal: 12,
    paddingVertical: 10,
    fontSize: 15,
  },
  saveBtn: {
    height: 44,
    borderRadius: radius.button,
    alignItems: 'center',
    justifyContent: 'center',
    borderWidth: 1,
    marginTop: space.sm,
  },
  runtimeChip: {
    alignSelf: 'flex-start',
    marginTop: space.xs,
    paddingHorizontal: space.sm,
    height: 24,
    borderRadius: radius.button,
    borderWidth: StyleSheet.hairlineWidth,
    alignItems: 'center',
    justifyContent: 'center',
  },
});
