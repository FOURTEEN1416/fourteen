/**
 * 全屏「插件与技能市场」。
 *
 *  - 顶部搜索（250ms 防抖 + 过期请求作废防乱序覆盖 + 清空按钮 + 无结果态）+ 7 个分区 chips；
 *  - 统一条目卡片：图标 · 标题 · 版本 · 一句描述 · 作者/来源 · 真实状态徽标 · 操作按钮；
 *  - 详情面板：权限预览 · 能力面 / 触发词 · 来源 · 版本 / 仓库 · 配置入口（接真实 PUT 保存）；
 *  - 安装阶段按接口真实 await 推进（提交注册 → 启用 → 完成），不用假百分比定时器；
 *  - 支持 `initialItemId` 深链直达条目详情；找不到给降级提示；
 *  - 安装 / 启停 / 卸载 / 打开失败均有可见反馈，按钮不锁死，可重试。
 */

import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  ActivityIndicator,
  Alert,
  Image,
  Linking,
  Modal,
  Pressable,
  RefreshControl,
  ScrollView,
  StyleSheet,
  Text,
  TextInput,
  View,
} from 'react-native';
import { Ionicons } from '@expo/vector-icons';

import {
  disablePlugin,
  enablePlugin,
  getCachedMarketIndex,
  getInstalledPlugins,
  installPlugin,
  invalidateMarketIndexCache,
  savePluginConfig,
  uninstallPlugin,
  type InstallPluginPayload,
  type InstalledPlugin,
  type MarketItem,
} from '../../api/marketApi';
import {
  enrichRecentFromIndex,
  forgetRecentApp,
  loadRecentApps,
  recordRecentApp,
  type RecentApp,
} from './recentApps';
import {
  filterMarketItems,
  kindLabel,
  MARKET_CHIPS,
  type MarketChip,
} from './filter';
import { appVisualFor, buildCardVM, launchUriForVM, type CardVM } from './vm';
import {
  AppBar,
  Chip,
  Divider,
  EmptyState,
  ErrorState,
  Screen,
  Skeleton,
} from '../../components/ui';
import { useTheme } from '../../theme/ThemeProvider';
import { radius, space, serifFamily } from '../../theme/tokens';

interface MarketScreenProps {
  onBack: () => void;
  /** 从消息托盘搜索带入的初始关键词。 */
  initialQuery?: string;
  /** 深链直达条目 id：进入即打开该条目详情弹层。 */
  initialItemId?: string;
}

/** 安装阶段：基于真实接口 await 推进，不使用假进度定时器。 */
type InstallPhase = 'submitting' | 'enabling' | 'done';

/** 权限键 → 可读中文标签；未收录的键原样展示。 */
const PERMISSION_LABELS: Record<string, string> = {
  linking: '链接打开',
  notifications: '通知提醒',
  share: '内容分享',
  camera: '相机',
  microphone: '麦克风',
  phone_control: '设备控制',
};

function permLabel(perm: string): string {
  return PERMISSION_LABELS[perm] || perm;
}

/** 安装 / 更新请求体：把市场清单字段一并回写，避免描述、版本、能力面丢失。 */
function buildInstallPayload(vm: CardVM): InstallPluginPayload {
  return {
    id: vm.id,
    kind: vm.kind,
    install_type: vm.install?.type ?? 'builtin',
    source_url: vm.install?.source_url,
    config: vm.install?.config,
    name: vm.title,
    title: vm.title,
    description: vm.summary,
    version: vm.version,
    permissions: vm.permissions,
    install: vm.install,
    expose: vm.expose,
  };
}

type IconName = React.ComponentProps<typeof Ionicons>['name'];

/** 条目图标：有 URL 用 Image，否则回退统一语义桶图标。 */
function CardIcon({ vm, size = 48 }: { vm: CardVM; size?: number }) {
  const { theme } = useTheme();
  if (vm.icon) {
    return <Image source={{ uri: vm.icon }} style={{ width: size, height: size, borderRadius: radius.sm }} />;
  }
  const visual = appVisualFor(vm);
  return (
    <View
      style={[
        styles.cardIconFallback,
        { width: size, height: size, backgroundColor: theme[visual.bg], borderColor: theme.line },
      ]}
    >
      <Ionicons name={visual.icon as IconName} size={size * 0.4} color={theme[visual.tint]} />
    </View>
  );
}

export default function MarketScreen({ onBack, initialQuery, initialItemId }: MarketScreenProps) {
  const { theme, type } = useTheme();
  const [query, setQuery] = useState(initialQuery ?? '');
  const [debouncedQuery, setDebouncedQuery] = useState(initialQuery ?? '');
  const [chip, setChip] = useState<MarketChip>('app_link');
  const [items, setItems] = useState<MarketItem[]>([]);
  const [installed, setInstalled] = useState<InstalledPlugin[]>([]);
  const [recent, setRecent] = useState<RecentApp[]>([]);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [detailId, setDetailId] = useState<string | null>(null);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [detailError, setDetailError] = useState<string | null>(null);
  const [toast, setToast] = useState<string | null>(null);
  const [phases, setPhases] = useState<Record<string, InstallPhase>>({});
  const [configDraft, setConfigDraft] = useState<Record<string, string>>({});
  const [configSaving, setConfigSaving] = useState(false);
  const toastTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  /** 请求序号：过期响应作废，防止慢请求覆盖新状态。 */
  const seqRef = useRef(0);
  /** 深链直达目标只自动展开一次；用户手动关闭后不得被同一参数重新拉起。 */
  const handledInitialRef = useRef<string | null>(null);

  const showToast = useCallback((message: string) => {
    if (toastTimer.current) clearTimeout(toastTimer.current);
    setToast(message);
    toastTimer.current = setTimeout(() => setToast(null), 1800);
  }, []);

  // 输入防抖：250ms 内连续打字不重复过滤。
  useEffect(() => {
    const timer = setTimeout(() => setDebouncedQuery(query), 250);
    return () => clearTimeout(timer);
  }, [query]);

  const refreshInstalled = useCallback(async () => {
    const res = await getInstalledPlugins();
    setInstalled(res.items ?? []);
  }, []);

  const load = useCallback(
    async (silent = false) => {
      const seq = ++seqRef.current;
      if (!silent) setLoading(true);
      setError(null);
      const [marketRes, installedRes, recentRes] = await Promise.allSettled([
        getCachedMarketIndex(),
        getInstalledPlugins(),
        loadRecentApps(),
      ]);
      if (seq !== seqRef.current) return;
      const marketItems = marketRes.status === 'fulfilled' ? marketRes.value.items ?? [] : [];
      if (marketRes.status === 'fulfilled') setItems(marketItems);
      if (installedRes.status === 'fulfilled') setInstalled(installedRes.value.items ?? []);
      if (recentRes.status === 'fulfilled') {
        setRecent(enrichRecentFromIndex(recentRes.value, marketItems));
      }
      if (marketRes.status === 'rejected' && installedRes.status === 'rejected') {
        setError('市场暂时连不上，稍后再试');
      }
      if (!silent) setLoading(false);
      setRefreshing(false);
    },
    [],
  );

  useEffect(() => {
    void load();
  }, [load]);

  const installedIds = useMemo(() => new Set(installed.map((p) => p.id)), [installed]);
  const recentIds = useMemo(() => new Set(recent.map((r) => r.id)), [recent]);

  /** 合并市场条目、已安装条目、最近使用条目为统一卡片 VM。 */
  const cards = useMemo<CardVM[]>(() => {
    const installedMap = new Map(installed.map((p) => [p.id, p]));
    const recentMap = new Map(recent.map((r) => [r.id, r]));
    const vms: CardVM[] = items.map((item) =>
      buildCardVM(item, installedMap.get(item.id), recentMap.get(item.id)),
    );

    // 已安装但市场索引未带回的条目（如本地内置插件）
    for (const ip of installed) {
      if (vms.some((v) => v.id === ip.id)) continue;
      vms.push(buildCardVM({ id: ip.id, kind: ip.kind, title: ip.name }, ip));
    }

    // 最近使用条目（可能既不在市场索引、也未在安装清单里）
    for (const rp of recent) {
      if (vms.some((v) => v.id === rp.id)) continue;
      vms.push(buildCardVM({ id: rp.id, kind: rp.kind, title: rp.title }, undefined, rp));
    }
    return vms;
  }, [items, installed, recent]);

  /** 详情始终取实时卡片 VM，避免安装/启停后弹层停留在旧快照。 */
  const detail = useMemo(
    () => (detailId ? cards.find((c) => c.id === detailId) ?? null : null),
    [cards, detailId],
  );

  // 深链直达：索引就绪后自动打开目标条目详情（同一 initialItemId 只自动展开一次）；找不到给可见降级提示。
  useEffect(() => {
    if (!initialItemId || handledInitialRef.current === initialItemId) return;
    const card = cards.find((c) => c.id === initialItemId);
    if (card) {
      handledInitialRef.current = initialItemId;
      // 深链详情关掉后停留在该条目所属分区，避免落回默认「小程序 App」看不到刚看的条目。
      const ownerChip = MARKET_CHIPS.find((c) => c.kind === card.kind)?.key;
      if (ownerChip) setChip(ownerChip);
      setDetailError(null);
      setDetailId(initialItemId);
      setConfigDraft(configFromVM(card));
    } else if (!loading) {
      handledInitialRef.current = initialItemId;
      showToast('未找到这个条目，可能已下架');
    }
  }, [cards, initialItemId, loading, showToast]);

  const visible = useMemo(
    () =>
      filterMarketItems({
        items: cards.map((c) => ({
          id: c.id,
          kind: c.kind,
          title: c.title,
          summary: c.summary,
          author: c.author,
          source: c.source,
        })),
        chip,
        query: debouncedQuery,
        installedIds,
        recentIds,
      }),
    [cards, chip, debouncedQuery, installedIds, recentIds],
  );

  const visibleVMs = useMemo(() => {
    const byId = new Map(cards.map((c) => [c.id, c]));
    return visible.map((v) => byId.get(v.id)).filter((v): v is CardVM => Boolean(v));
  }, [visible, cards]);

  const busy = (id: string) => busyId === id;

  /** 统一动作包装：清空详情错误态；失败保留可见提示，按钮不锁死，可重试。 */
  const runAction = useCallback(
    async (id: string, action: () => Promise<void>) => {
      setBusyId(id);
      setDetailError(null);
      try {
        await action();
      } catch (err) {
        const message = err instanceof Error ? err.message : '操作失败，请再试一次';
        setDetailError(message);
        showToast(message);
      } finally {
        setBusyId(null);
      }
    },
    [showToast],
  );

  const setPhase = (id: string, phase: InstallPhase) =>
    setPhases((prev) => ({ ...prev, [id]: phase }));

  const handleInstall = useCallback(
    (vm: CardVM) => {
      void runAction(vm.id, async () => {
        setPhase(vm.id, 'submitting');
        await installPlugin(buildInstallPayload(vm));
        setPhase(vm.id, 'enabling');
        await refreshInstalled();
        // 新装条目若默认停用，补一次启用；失败由上层错误态保留。
        const fresh = (await getInstalledPlugins()).items ?? [];
        const installedNow = fresh.find((p) => p.id === vm.id);
        if (installedNow && !installedNow.enabled) {
          await enablePlugin(vm.id);
          await refreshInstalled();
        }
        invalidateMarketIndexCache();
        setPhase(vm.id, 'done');
        showToast(vm.updateAvailable ? '已更新到最新版本' : '已安装');
      });
    },
    [runAction, refreshInstalled, showToast],
  );

  const handleToggle = useCallback(
    (vm: CardVM, enable: boolean) => {
      void runAction(vm.id, async () => {
        if (enable) await enablePlugin(vm.id);
        else await disablePlugin(vm.id);
        await refreshInstalled();
        invalidateMarketIndexCache();
        showToast(enable ? '已启用' : '已禁用');
      });
    },
    [runAction, refreshInstalled, showToast],
  );

  const handleUninstall = useCallback(
    (vm: CardVM) => {
      Alert.alert(`卸载「${vm.title}」？`, '卸载后需要重新从市场安装。', [
        { text: '取消', style: 'cancel' },
        {
          text: '卸载',
          style: 'destructive',
          onPress: () =>
            void runAction(vm.id, async () => {
              await uninstallPlugin(vm.id);
              await forgetRecentApp(vm.id);
              await refreshInstalled();
              invalidateMarketIndexCache();
              setRecent(await loadRecentApps());
              setDetailId(null);
              showToast('已卸载');
            }),
        },
      ]);
    },
    [runAction, refreshInstalled, showToast],
  );

  const handleOpen = useCallback(
    (vm: CardVM) => {
      const uri = launchUriForVM(vm);
      if (!uri) {
        showToast('这个条目还没有可打开的链接');
        return;
      }
      void (async () => {
        try {
          await Linking.openURL(uri);
          setRecent(
            await recordRecentApp({
              id: vm.id,
              title: vm.title,
              kind: vm.kind,
              icon: vm.icon,
              launch_uri: uri,
            }),
          );
        } catch {
          showToast('未安装对应应用，可在详情里查看下载方式');
        }
      })();
    },
    [showToast],
  );

  const openDetail = useCallback((vm: CardVM) => {
    setDetailId(vm.id);
    setDetailError(null);
    setConfigDraft(configFromVM(vm));
  }, []);

  const handleSaveConfig = useCallback(
    (vm: CardVM) => {
      void (async () => {
        setConfigSaving(true);
        setDetailError(null);
        try {
          const config: Record<string, unknown> = { ...configDraft };
          await savePluginConfig(vm.id, config);
          showToast('配置已保存');
        } catch (err) {
          const message = err instanceof Error ? err.message : '配置保存失败，请再试一次';
          setDetailError(message);
          showToast(message);
        } finally {
          setConfigSaving(false);
        }
      })();
    },
    [configDraft, showToast],
  );

  const isSearching = debouncedQuery.trim().length > 0;

  const emptyState = useMemo(() => {
    if (isSearching) {
      return { title: '没找到相关内容', hint: '换个关键词，或切换上方分类看看' };
    }
    switch (chip) {
      case 'app_link':
        return { title: '暂无可上架的小程序 App', hint: '更多小程序正在接入中，稍后再来看看' };
      case 'installed':
        return { title: '还没有安装的插件', hint: '从市场里挑一个，装好后会出现在这里' };
      case 'recent':
        return { title: '最近使用是空的', hint: '用过的小程序会排在最前面' };
      default:
        return { title: '这个分类还没有条目', hint: '换个分类看看' };
    }
  }, [chip, isSearching]);

  const emptyIcon = useMemo(() => {
    if (chip === 'recent') return 'time-outline';
    if (chip === 'app_link') return 'apps-outline';
    return 'grid-outline';
  }, [chip]);

  return (
    <Screen padded={false} watercolor>
      <AppBar title="插件与技能市场" onBack={onBack} />

      <View style={styles.searchWrap}>
        <View style={[styles.searchBox, { backgroundColor: theme.surface, borderColor: theme.line }]}>
          <Ionicons name="search" size={16} color={theme.text3} />
          <TextInput
            value={query}
            onChangeText={setQuery}
            placeholder="搜索插件、技能、角色包"
            placeholderTextColor={theme.text3}
            style={[styles.searchInput, { color: theme.text }]}
            autoCorrect={false}
            returnKeyType="search"
          />
          {query.length > 0 ? (
            <Pressable
              hitSlop={space.xs}
              onPress={() => setQuery('')}
              accessibilityRole="button"
              accessibilityLabel="清空搜索"
            >
              <Ionicons name="close-circle" size={18} color={theme.text3} />
            </Pressable>
          ) : null}
        </View>
      </View>

      <ScrollView
        horizontal
        showsHorizontalScrollIndicator={false}
        contentContainerStyle={styles.chipRow}
      >
        {MARKET_CHIPS.map((c) => (
          <Chip key={c.key} text={c.label} active={chip === c.key} onPress={() => setChip(c.key)} />
        ))}
      </ScrollView>

      <ScrollView
        style={{ flex: 1 }}
        contentContainerStyle={styles.listBody}
        keyboardShouldPersistTaps="handled"
        showsVerticalScrollIndicator={false}
        refreshControl={
          <RefreshControl
            refreshing={refreshing}
            onRefresh={() => {
              setRefreshing(true);
              invalidateMarketIndexCache();
              void load(true);
            }}
            colors={[theme.accent]}
            tintColor={theme.accent}
          />
        }
      >
        {loading ? (
          <>
            <CardSkeleton />
            <CardSkeleton />
            <CardSkeleton />
          </>
        ) : error ? (
          <ErrorState message={error} onRetry={() => void load()} />
        ) : visibleVMs.length === 0 ? (
          <EmptyState
            title={emptyState.title}
            description={emptyState.hint}
            icon={<Ionicons name={emptyIcon} size={22} color={theme.her} />}
          />
        ) : (
          visibleVMs.map((vm) => (
            <MarketCard
              key={vm.id}
              vm={vm}
              busy={busy(vm.id)}
              phase={phases[vm.id]}
              onOpenDetail={() => openDetail(vm)}
              onInstall={handleInstall}
              onToggle={handleToggle}
            />
          ))
        )}
      </ScrollView>

      {detail ? (
        <DetailModal
          vm={detail}
          busy={busy(detail.id)}
          error={detailError}
          configDraft={configDraft}
          configSaving={configSaving}
          onConfigChange={(key, value) => setConfigDraft((prev) => ({ ...prev, [key]: value }))}
          onSaveConfig={() => handleSaveConfig(detail)}
          onClose={() => {
            setDetailId(null);
            setDetailError(null);
          }}
          onInstall={() => handleInstall(detail)}
          onToggle={() => handleToggle(detail, !detail.enabled)}
          onUninstall={() => handleUninstall(detail)}
          onOpen={() => handleOpen(detail)}
        />
      ) : null}

      {toast ? (
        <View style={[styles.toast, { backgroundColor: theme.surfaceRaised }]}>
          <Text style={[type.meta, { color: theme.text }]}>{toast}</Text>
        </View>
      ) : null}
    </Screen>
  );
}

/** 从卡片既有配置初始化草稿（纯函数）。 */
function configFromVM(vm: CardVM): Record<string, string> {
  const source = vm.install?.config;
  if (!source || typeof source !== 'object') return {};
  return Object.fromEntries(
    Object.entries(source).map(([k, v]) => [k, typeof v === 'string' ? v : JSON.stringify(v)]),
  );
}

// ── 列表卡片 ──────────────────────────────────────────────────────────────

function CardSkeleton() {
  const { theme } = useTheme();
  return (
    <View style={[styles.card, { backgroundColor: theme.surface, borderColor: theme.line }]}>
      <Skeleton width={48} height={48} style={{ borderRadius: radius.sm }} />
      <View style={{ flex: 1, gap: space.sm, paddingVertical: space.xs }}>
        <Skeleton height={16} width="62%" />
        <Skeleton height={12} width="92%" />
      </View>
    </View>
  );
}

interface MarketCardProps {
  vm: CardVM;
  busy: boolean;
  phase?: InstallPhase;
  onOpenDetail: () => void;
  onInstall: (vm: CardVM) => void;
  onToggle: (vm: CardVM, enable: boolean) => void;
}

function MarketCard({ vm, busy, phase, onOpenDetail, onInstall, onToggle }: MarketCardProps) {
  const { theme, type } = useTheme();

  return (
    <Pressable
      accessibilityRole="button"
      accessibilityLabel={vm.title}
      onPress={onOpenDetail}
      style={[styles.card, { backgroundColor: theme.surface, borderColor: theme.line }]}
    >
      <CardIcon vm={vm} />
      <View style={styles.cardBody}>
        <View style={styles.cardTop}>
          <Text style={[type.body, styles.cardTitle, { color: theme.text }]} numberOfLines={1}>
            {vm.title}
          </Text>
          {vm.version ? (
            <Text style={[type.meta, styles.cardVersion, { color: theme.text3 }]}>v{vm.version}</Text>
          ) : null}
        </View>
        {vm.summary ? (
          <Text style={[type.body, styles.cardSummary, { color: theme.text2 }]} numberOfLines={2}>
            {vm.summary}
          </Text>
        ) : null}
        <View style={styles.cardMeta}>
          <Text style={[type.meta, styles.cardAuthor, { color: theme.text3 }]} numberOfLines={1}>
            {vm.author || kindLabel(vm.kind)}
          </Text>
          <CardStatus vm={vm} busy={busy} phase={phase} onInstall={onInstall} onToggle={onToggle} />
        </View>
      </View>
    </Pressable>
  );
}

function StatusBadge({ vm }: { vm: CardVM }) {
  const { theme, type } = useTheme();
  if (vm.updateAvailable) {
    return (
      <View style={[styles.badge, { borderColor: theme.accent, backgroundColor: theme.accentSoft }]}>
        <Text style={[type.meta, styles.badgeText, { color: theme.accent }]}>可更新</Text>
      </View>
    );
  }
  if (vm.enabled) {
    return (
      <View style={[styles.badge, { borderColor: theme.line, backgroundColor: theme.surface2 }]}>
        <Text style={[type.meta, styles.badgeText, { color: theme.success }]}>已安装·启用中</Text>
      </View>
    );
  }
  return (
    <View style={[styles.badge, { borderColor: theme.line, backgroundColor: theme.surface2 }]}>
      <Text style={[type.meta, styles.badgeText, { color: theme.text3 }]}>已安装·停用</Text>
    </View>
  );
}

interface CardStatusProps {
  vm: CardVM;
  busy: boolean;
  phase?: InstallPhase;
  onInstall: (vm: CardVM) => void;
  onToggle: (vm: CardVM, enable: boolean) => void;
}

function phaseLabel(phase?: InstallPhase): string {
  switch (phase) {
    case 'submitting':
      return '安装中…';
    case 'enabling':
      return '启用中…';
    case 'done':
      return '已安装';
    default:
      return '安装';
  }
}

function CardStatus({ vm, busy, phase, onInstall, onToggle }: CardStatusProps) {
  const { theme, type } = useTheme();

  if (!vm.installed) {
    return (
      <Pressable
        disabled={busy}
        onPress={() => onInstall(vm)}
        accessibilityRole="button"
        accessibilityState={{ disabled: busy }}
        style={[
          styles.statusBtn,
          { borderColor: theme.accent, backgroundColor: theme.accentSoft, opacity: busy ? 0.5 : 1 },
        ]}
      >
        {busy ? (
          <ActivityIndicator size="small" color={theme.accent} />
        ) : (
          <Text style={[type.meta, styles.statusBtnText, { color: theme.accent }]}>
            {phaseLabel(phase)}
          </Text>
        )}
      </Pressable>
    );
  }

  return (
    <View style={styles.statusRow}>
      <StatusBadge vm={vm} />
      <Pressable
        disabled={busy}
        onPress={() => onToggle(vm, !vm.enabled)}
        accessibilityRole="button"
        accessibilityState={{ disabled: busy }}
        style={[
          styles.statusBtn,
          { borderColor: theme.line, backgroundColor: theme.surface, opacity: busy ? 0.5 : 1 },
        ]}
      >
        {busy ? (
          <ActivityIndicator size="small" color={theme.accent} />
        ) : (
          <Text style={[type.meta, styles.statusBtnText, { color: theme.text2 }]}>
            {vm.enabled ? '禁用' : '启用'}
          </Text>
        )}
      </Pressable>
    </View>
  );
}

// ── 详情弹层 ──────────────────────────────────────────────────────────────

interface DetailModalProps {
  vm: CardVM;
  busy: boolean;
  error: string | null;
  configDraft: Record<string, string>;
  configSaving: boolean;
  onConfigChange: (key: string, value: string) => void;
  onSaveConfig: () => void;
  onClose: () => void;
  onInstall: () => void;
  onToggle: () => void;
  onUninstall: () => void;
  onOpen: () => void;
}

function DetailModal({
  vm,
  busy,
  error,
  configDraft,
  configSaving,
  onConfigChange,
  onSaveConfig,
  onClose,
  onInstall,
  onToggle,
  onUninstall,
  onOpen,
}: DetailModalProps) {
  const { theme, type } = useTheme();
  const tools = vm.expose?.tools ?? [];
  const instructions = vm.instructions ?? [];
  const canOpen = Boolean(launchUriForVM(vm));
  const configEntries = Object.entries(configDraft);
  const hasConfig = vm.install?.config && Object.keys(vm.install.config).length > 0;

  return (
    <Modal visible transparent animationType="fade" onRequestClose={onClose}>
      <Pressable style={[styles.overlay, { backgroundColor: theme.overlay }]} onPress={onClose}>
        <Pressable
          onPress={() => undefined}
          style={[styles.panel, { backgroundColor: theme.surfaceRaised, borderColor: theme.line }]}
        >
          <ScrollView keyboardShouldPersistTaps="handled" showsVerticalScrollIndicator={false}>
            <View style={styles.panelHead}>
              <CardIcon vm={vm} size={48} />
              <View style={styles.panelTitleWrap}>
                <Text style={[type.body, styles.panelTitle, { color: theme.text }]} numberOfLines={1}>
                  {vm.title}
                </Text>
                <Text style={[type.meta, { color: theme.text3 }]} numberOfLines={1}>
                  {kindLabel(vm.kind)}
                  {vm.version ? ` · v${vm.version}` : ''}
                </Text>
              </View>
              <Pressable hitSlop={space.sm} onPress={onClose} accessibilityRole="button" accessibilityLabel="关闭">
                <Ionicons name="close" size={22} color={theme.text3} />
              </Pressable>
            </View>

            {vm.installed ? (
              <View style={styles.detailBadgeRow}>
                <StatusBadge vm={vm} />
              </View>
            ) : null}

            {vm.summary ? (
              <Text style={[type.body, styles.panelSummary, { color: theme.text2 }]}>{vm.summary}</Text>
            ) : null}

            <Divider inset />

            <Text style={[type.meta, styles.sectionLabel, { color: theme.text3 }]}>权限预览</Text>
            <View style={styles.permRow}>
              {vm.permissions && vm.permissions.length > 0 ? (
                vm.permissions.map((p) => (
                  <View key={p} style={[styles.permChip, { borderColor: theme.line, backgroundColor: theme.surface }]}>
                    <Text style={[type.meta, { color: theme.text2 }]}>{permLabel(p)}</Text>
                  </View>
                ))
              ) : (
                <Text style={[type.meta, { color: theme.text3 }]}>无额外权限</Text>
              )}
            </View>

            {tools.length > 0 ? (
              <>
                <Text style={[type.meta, styles.sectionLabel, { color: theme.text3 }]}>能做什么</Text>
                <View style={styles.permRow}>
                  {tools.map((t) => (
                    <View key={t} style={[styles.permChip, { borderColor: theme.line, backgroundColor: theme.surface }]}>
                      <Text style={[type.meta, { color: theme.text2 }]}>{t}</Text>
                    </View>
                  ))}
                </View>
              </>
            ) : null}

            {instructions.length > 0 ? (
              <>
                <Text style={[type.meta, styles.sectionLabel, { color: theme.text3 }]}>触发词</Text>
                {instructions.map((ins, i) => (
                  <Text key={i} style={[type.meta, styles.instructionLine, { color: theme.text2 }]}>
                    {ins.description || ins.pattern || ''}
                  </Text>
                ))}
              </>
            ) : null}

            <Divider inset />

            <View style={styles.detailMeta}>
              {vm.author ? <MetaLine label="作者" value={vm.author} /> : null}
              {vm.source ? <MetaLine label="来源" value={vm.source} /> : null}
              {vm.repository?.url ? <MetaLine label="仓库" value={vm.repository.url} /> : null}
              {vm.homepage ? <MetaLine label="主页" value={vm.homepage} /> : null}
            </View>

            {hasConfig ? (
              <>
                <Divider inset />
                <Text style={[type.meta, styles.sectionLabel, { color: theme.text3 }]}>配置</Text>
                {configEntries.map(([key, value]) => (
                  <View key={key} style={styles.configRow}>
                    <Text style={[type.meta, styles.configKey, { color: theme.text3 }]}>{key}</Text>
                    <TextInput
                      value={value}
                      onChangeText={(v) => onConfigChange(key, v)}
                      placeholder="配置值"
                      placeholderTextColor={theme.text3}
                      style={[styles.configInput, { color: theme.text, borderColor: theme.line }]}
                      autoCorrect={false}
                    />
                  </View>
                ))}
                <Pressable
                  disabled={configSaving}
                  onPress={onSaveConfig}
                  accessibilityRole="button"
                  style={[styles.secondaryBtn, { borderColor: theme.line, opacity: configSaving ? 0.6 : 1 }]}
                >
                  {configSaving ? (
                    <ActivityIndicator size="small" color={theme.accent} />
                  ) : (
                    <Text style={[type.meta, { color: theme.text2 }]}>保存配置</Text>
                  )}
                </Pressable>
              </>
            ) : null}

            {error ? (
              <Text style={[type.meta, styles.errorLine, { color: theme.danger }]}>{error}</Text>
            ) : null}

            <View style={styles.actions}>
              {!vm.installed ? (
                <Pressable
                  disabled={busy}
                  onPress={onInstall}
                  accessibilityRole="button"
                  style={[styles.primaryBtn, { backgroundColor: theme.accent, opacity: busy ? 0.6 : 1 }]}
                >
                  {busy ? (
                    <ActivityIndicator size="small" color={theme.onAccent} />
                  ) : (
                    <Text style={[type.meta, styles.primaryBtnText, { color: theme.onAccent }]}>安装</Text>
                  )}
                </Pressable>
              ) : (
                <>
                  {vm.updateAvailable ? (
                    <Pressable
                      disabled={busy}
                      onPress={onInstall}
                      accessibilityRole="button"
                      style={[styles.primaryBtn, { backgroundColor: theme.accent, opacity: busy ? 0.6 : 1 }]}
                    >
                      {busy ? (
                        <ActivityIndicator size="small" color={theme.onAccent} />
                      ) : (
                        <Text style={[type.meta, styles.primaryBtnText, { color: theme.onAccent }]}>更新</Text>
                      )}
                    </Pressable>
                  ) : null}
                  <Pressable
                    disabled={busy}
                    onPress={onToggle}
                    accessibilityRole="button"
                    style={[styles.primaryBtn, { backgroundColor: theme.accentSoft, opacity: busy ? 0.6 : 1 }]}
                  >
                    {busy ? (
                      <ActivityIndicator size="small" color={theme.accent} />
                    ) : (
                      <Text style={[type.meta, styles.primaryBtnText, { color: theme.accent }]}>
                        {vm.enabled ? '禁用' : '启用'}
                      </Text>
                    )}
                  </Pressable>
                  {canOpen ? (
                    <Pressable
                      disabled={busy}
                      onPress={onOpen}
                      accessibilityRole="button"
                      style={[styles.secondaryBtn, { borderColor: theme.line }]}
                    >
                      <Text style={[type.meta, { color: theme.text2 }]}>打开</Text>
                    </Pressable>
                  ) : null}
                  <Pressable
                    disabled={busy}
                    onPress={onUninstall}
                    accessibilityRole="button"
                    style={[styles.dangerBtn, { borderColor: theme.danger }]}
                  >
                    <Text style={[type.meta, { color: theme.danger }]}>卸载</Text>
                  </Pressable>
                </>
              )}
            </View>
          </ScrollView>
        </Pressable>
      </Pressable>
    </Modal>
  );
}

function MetaLine({ label, value }: { label: string; value: string }) {
  const { theme, type } = useTheme();
  return (
    <View style={styles.metaLine}>
      <Text style={[type.meta, styles.metaLabel, { color: theme.text3 }]}>{label}</Text>
      <Text style={[type.meta, styles.metaValue, { color: theme.text2 }]} numberOfLines={2}>
        {value}
      </Text>
    </View>
  );
}

const styles = StyleSheet.create({
  searchWrap: { paddingHorizontal: space.sm, paddingBottom: space.sm },
  searchBox: {
    height: 44,
    borderRadius: radius.input,
    borderWidth: StyleSheet.hairlineWidth,
    flexDirection: 'row',
    alignItems: 'center',
    gap: space.sm2,
    paddingHorizontal: space.md,
  },
  searchInput: { flex: 1, fontSize: 15, paddingVertical: 0 },

  chipRow: { paddingHorizontal: space.sm, gap: space.sm, paddingBottom: space.sm },
  listBody: { paddingHorizontal: space.sm, paddingBottom: space.huge, gap: space.sm },

  card: {
    flexDirection: 'row',
    gap: space.md,
    padding: space.md,
    borderRadius: radius.card,
    borderWidth: StyleSheet.hairlineWidth,
  },
  cardIconFallback: {
    borderRadius: radius.sm,
    borderWidth: StyleSheet.hairlineWidth,
    alignItems: 'center',
    justifyContent: 'center',
    gap: 2,
  },
  cardBody: { flex: 1, minWidth: 0, gap: space.xs },
  cardTop: { flexDirection: 'row', alignItems: 'center', gap: space.sm },
  cardTitle: { flex: 1, fontSize: 16, fontWeight: '600', fontFamily: serifFamily, letterSpacing: 0.4 },
  cardVersion: { fontSize: 11 },
  cardSummary: { fontSize: 13.5, lineHeight: 19 },
  cardMeta: { flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between', marginTop: 2 },
  cardAuthor: { fontSize: 11.5, flex: 1, marginRight: space.sm },
  statusRow: { flexDirection: 'row', alignItems: 'center', gap: space.xs },
  statusBtn: {
    paddingHorizontal: space.md,
    paddingVertical: space.sm,
    borderRadius: radius.sm,
    borderWidth: StyleSheet.hairlineWidth,
    minHeight: 32,
    alignItems: 'center',
    justifyContent: 'center',
  },
  statusBtnText: { fontSize: 12, fontWeight: '600' },
  badge: {
    paddingHorizontal: space.sm,
    height: 24,
    borderRadius: radius.pill,
    borderWidth: StyleSheet.hairlineWidth,
    alignItems: 'center',
    justifyContent: 'center',
  },
  badgeText: { fontSize: 11, fontWeight: '600' },

  overlay: { flex: 1, justifyContent: 'flex-end' },
  panel: {
    maxHeight: '74%',
    borderTopWidth: StyleSheet.hairlineWidth,
    borderTopLeftRadius: radius.card,
    borderTopRightRadius: radius.card,
    padding: space.lg,
    gap: space.sm,
  },
  panelHead: { flexDirection: 'row', alignItems: 'center', gap: space.md },
  panelTitleWrap: { flex: 1, minWidth: 0, gap: 2 },
  panelTitle: { fontSize: 17, fontWeight: '600', fontFamily: serifFamily },
  panelSummary: { fontSize: 13.5, lineHeight: 19 },
  detailBadgeRow: { flexDirection: 'row', gap: space.xs },
  sectionLabel: { marginTop: space.sm, fontSize: 12, letterSpacing: 0.6 },
  permRow: { flexDirection: 'row', flexWrap: 'wrap', gap: space.sm, marginTop: space.xs },
  permChip: { paddingHorizontal: space.md, paddingVertical: space.sm, borderRadius: radius.pill, borderWidth: StyleSheet.hairlineWidth },
  instructionLine: { fontSize: 12.5, marginTop: space.xs },
  detailMeta: { gap: space.sm },
  metaLine: { flexDirection: 'row', gap: space.md },
  metaLabel: { width: 44 },
  metaValue: { flex: 1 },
  configRow: { flexDirection: 'row', alignItems: 'center', gap: space.sm, marginTop: space.xs },
  configKey: { width: 96 },
  configInput: {
    flex: 1,
    height: 36,
    borderWidth: StyleSheet.hairlineWidth,
    borderRadius: radius.sm,
    paddingHorizontal: space.sm,
    fontSize: 13,
  },
  errorLine: { marginTop: space.sm, fontSize: 12.5, lineHeight: 18 },
  actions: { flexDirection: 'row', flexWrap: 'wrap', gap: space.sm, marginTop: space.sm },
  primaryBtn: { flexGrow: 1, minWidth: 120, paddingVertical: 11, borderRadius: radius.button, alignItems: 'center' },
  primaryBtnText: { fontSize: 13.5, fontWeight: '600' },
  secondaryBtn: { paddingVertical: 11, paddingHorizontal: space.lg, borderRadius: radius.button, borderWidth: StyleSheet.hairlineWidth },
  dangerBtn: { paddingVertical: 11, paddingHorizontal: space.lg, borderRadius: radius.button, borderWidth: StyleSheet.hairlineWidth },

  toast: {
    position: 'absolute',
    bottom: space.huge,
    alignSelf: 'center',
    paddingHorizontal: space.md,
    paddingVertical: space.sm,
    borderRadius: radius.pill,
  },
});
