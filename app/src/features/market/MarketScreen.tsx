/**
 * 全屏「插件与技能市场」（指南 §4.1 / §4.2 / §4.3，W3）。
 *
 *  - 顶部搜索 + 7 个分区 chips：小程序 App / 插件 / 技能 / MCP / 角色包 / 已安装 / 最近使用；
 *  - 统一条目卡片：icon · 标题 · 一句描述 · 作者 · 版本 · 状态按钮；
 *  - 详情页：权限预览 · 能做什么（tools / 技能触发词）· 来源 · 版本 / 许可 / 仓库 · 安装 / 启用 / 禁用 / 卸载；
 *  - 「小程序 App」分区仅展示索引返回的测试条目，无条目时给空态；不预置任何具体应用。
 *
 * 后端不可用时按失败降级：错误态 + 重试，不崩；「最近使用」读本地记录。
 */

import React, { useCallback, useEffect, useMemo, useState } from 'react';
import {
  Image,
  Linking,
  Modal,
  Pressable,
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
  getInstalledPlugins,
  getMarketIndex,
  installPlugin,
  uninstallPlugin,
  type InstalledPlugin,
  type MarketItem,
} from '../../api/marketApi';
import {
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
import { buildCardVM, type CardVM } from './vm';
import { AppBar, Chip, Divider, EmptyState, ErrorState, Loading, Screen } from '../../components/ui';
import { useTheme } from '../../theme/ThemeProvider';
import { radius, space, serifFamily } from '../../theme/tokens';

interface MarketScreenProps {
  onBack: () => void;
  /** 从消息托盘搜索带入的初始关键词。 */
  initialQuery?: string;
}

/** 条目图标：有 URL 用 Image，否则回退网格图标。 */
function CardIcon({ icon, kind }: { icon?: string; kind: string }) {
  const { theme, type } = useTheme();
  if (icon) {
    return <Image source={{ uri: icon }} style={styles.cardIcon} />;
  }
  return (
    <View style={[styles.cardIconFallback, { backgroundColor: theme.accentSoft, borderColor: theme.line }]}>
      <Ionicons name="grid-outline" size={18} color={theme.accent} />
      {kind ? <Text style={[type.meta, styles.cardIconKind]}>{kindLabel(kind)}</Text> : null}
    </View>
  );
}

export default function MarketScreen({ onBack, initialQuery }: MarketScreenProps) {
  const { theme, type } = useTheme();
  const [query, setQuery] = useState(initialQuery ?? '');
  const [chip, setChip] = useState<MarketChip>('app_link');
  const [items, setItems] = useState<MarketItem[]>([]);
  const [installed, setInstalled] = useState<InstalledPlugin[]>([]);
  const [recent, setRecent] = useState<RecentApp[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [detail, setDetail] = useState<CardVM | null>(null);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [toast, setToast] = useState<string | null>(null);

  const showToast = useCallback((message: string) => {
    setToast(message);
    setTimeout(() => setToast(null), 1800);
  }, []);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    const [marketRes, installedRes, recentRes] = await Promise.allSettled([
      getMarketIndex(),
      getInstalledPlugins(),
      loadRecentApps(),
    ]);
    if (marketRes.status === 'fulfilled') setItems(marketRes.value.items ?? []);
    if (installedRes.status === 'fulfilled') setInstalled(installedRes.value.items ?? []);
    if (recentRes.status === 'fulfilled') setRecent(recentRes.value);
    if (marketRes.status === 'rejected' && installedRes.status === 'rejected') {
      setError('市场暂时连不上，稍后再试');
    }
    setLoading(false);
  }, []);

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

  const visible = useMemo(
    () => filterMarketItems({ items: cards.map((c) => ({ id: c.id, kind: c.kind, title: c.title, summary: c.summary, author: c.author, source: c.source })), chip, query, installedIds, recentIds }),
    // 由 cards 派生的可见列表：上面过滤完再按 VM 取回
    [cards, chip, query, installedIds, recentIds],
  );

  const visibleVMs = useMemo(() => {
    const byId = new Map(cards.map((c) => [c.id, c]));
    return visible.map((v) => byId.get(v.id)).filter((v): v is CardVM => Boolean(v));
  }, [visible, cards]);

  /** 深链地址：优先 install.scheme://host；缺省回退空串。 */
  const linkUri = (vm: CardVM): string => {
    const install = vm.install;
    if (!install?.scheme) return '';
    const host = install.host || 'open';
    return `${install.scheme}://${host}`;
  };

  const busy = (id: string) => busyId === id;

  const refreshInstalled = useCallback(async () => {
    const res = await getInstalledPlugins();
    setInstalled(res.items ?? []);
  }, []);

  const handleInstall = async (vm: CardVM) => {
    setBusyId(vm.id);
    try {
      await installPlugin({
        id: vm.id,
        kind: vm.kind,
        install_type: vm.install?.type ?? 'builtin',
        source_url: vm.install?.source_url,
        config: vm.install?.config,
      });
      await refreshInstalled();
      showToast('已安装');
    } catch (err) {
      showToast(err instanceof Error ? err.message : '安装失败');
    } finally {
      setBusyId(null);
    }
  };

  const handleToggle = async (vm: CardVM, enable: boolean) => {
    setBusyId(vm.id);
    try {
      if (enable) await enablePlugin(vm.id);
      else await disablePlugin(vm.id);
      await refreshInstalled();
      showToast(enable ? '已启用' : '已禁用');
    } catch (err) {
      showToast(err instanceof Error ? err.message : '操作失败');
    } finally {
      setBusyId(null);
    }
  };

  const handleUninstall = async (vm: CardVM) => {
    setBusyId(vm.id);
    try {
      await uninstallPlugin(vm.id);
      await forgetRecentApp(vm.id);
      await refreshInstalled();
      setRecent(await loadRecentApps());
      setDetail(null);
      showToast('已卸载');
    } catch (err) {
      showToast(err instanceof Error ? err.message : '卸载失败');
    } finally {
      setBusyId(null);
    }
  };

  const handleOpen = async (vm: CardVM) => {
    const uri = linkUri(vm);
    if (!uri) {
      showToast('这个条目还没有可打开的链接');
      return;
    }
    try {
      await Linking.openURL(uri);
      await recordRecentApp({
        id: vm.id,
        title: vm.title,
        kind: vm.kind,
        icon: vm.icon,
        launch_uri: uri,
      });
      setRecent(await loadRecentApps());
    } catch {
      showToast('未安装对应应用，可通过详情里的下载链接安装');
    }
  };

  const chipEmptyHint = (): string => {
    switch (chip) {
      case 'app_link':
        return '暂无可上架的小程序 App';
      case 'installed':
        return '还没有安装的插件';
      case 'recent':
        return '还没有最近使用的小程序';
      default:
        return '没有匹配的内容';
    }
  };

  const statusLabel = (vm: CardVM): string => {
    if (!vm.installed) return '安装';
    return vm.enabled ? '禁用' : '启用';
  };

  const renderCard = (vm: CardVM) => (
    <Pressable
      key={vm.id}
      accessibilityRole="button"
      accessibilityLabel={vm.title}
      onPress={() => setDetail(vm)}
      style={[styles.card, { backgroundColor: theme.surface, borderColor: theme.line }]}
    >
      <CardIcon icon={vm.icon} kind={vm.kind} />
      <View style={styles.cardBody}>
        <View style={styles.cardTop}>
          <Text style={[type.body, styles.cardTitle, { color: theme.text }]} numberOfLines={1}>
            {vm.title}
          </Text>
          {vm.version ? (
            <Text style={[type.meta, styles.cardVersion, { color: theme.text3 }]}>{vm.version}</Text>
          ) : null}
        </View>
        {vm.summary ? (
          <Text style={[type.body, styles.cardSummary, { color: theme.text2 }]} numberOfLines={2}>
            {vm.summary}
          </Text>
        ) : null}
        <View style={styles.cardMeta}>
          {vm.author ? <Text style={[type.meta, styles.cardAuthor, { color: theme.text3 }]}>{vm.author}</Text> : null}
          <Pressable
            disabled={busy(vm.id)}
            onPress={() => (vm.installed ? handleToggle(vm, !vm.enabled) : handleInstall(vm))}
            accessibilityRole="button"
            style={[
              styles.statusBtn,
              { borderColor: theme.accent, backgroundColor: vm.installed ? theme.surface : theme.accentSoft },
            ]}
          >
            <Text style={[type.meta, styles.statusBtnText, { color: theme.accent }]}>
              {busy(vm.id) ? '…' : statusLabel(vm)}
            </Text>
          </Pressable>
        </View>
      </View>
    </Pressable>
  );

  return (
    <Screen padded={false} watercolor>
      <AppBar title="插件与技能市场" onBack={onBack} />

      <View style={styles.searchWrap}>
        <View style={[styles.searchBox, { backgroundColor: theme.surface, borderColor: theme.line }]}>
          <Ionicons name="search" size={15} color={theme.text3} />
          <TextInput
            value={query}
            onChangeText={setQuery}
            placeholder="搜索插件、技能、角色包"
            placeholderTextColor={theme.text3}
            style={[styles.searchInput, { color: theme.text }]}
            autoCorrect={false}
            returnKeyType="search"
          />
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
      >
        {loading ? (
          <Loading label="正在加载市场…" />
        ) : error ? (
          <ErrorState message={error} onRetry={() => void load()} />
        ) : visibleVMs.length === 0 ? (
          <EmptyState title={chipEmptyHint()} />
        ) : (
          visibleVMs.map(renderCard)
        )}
      </ScrollView>

      {detail ? (
        <DetailModal
          vm={detail}
          busy={busy(detail.id)}
          onClose={() => setDetail(null)}
          onInstall={() => void handleInstall(detail)}
          onToggle={() => void handleToggle(detail, !detail.enabled)}
          onUninstall={() => void handleUninstall(detail)}
          onOpen={() => void handleOpen(detail)}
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

// ── 详情弹层 ──────────────────────────────────────────────────────────────

interface DetailModalProps {
  vm: CardVM;
  busy: boolean;
  onClose: () => void;
  onInstall: () => void;
  onToggle: () => void;
  onUninstall: () => void;
  onOpen: () => void;
}

function DetailModal({ vm, busy, onClose, onInstall, onToggle, onUninstall, onOpen }: DetailModalProps) {
  const { theme, type } = useTheme();
  const tools = vm.expose?.tools ?? [];
  const instructions = vm.instructions ?? [];
  const canOpen = Boolean(vm.install?.scheme);

  return (
    <Modal visible transparent animationType="fade" onRequestClose={onClose}>
      <Pressable style={styles.overlay} onPress={onClose}>
        <Pressable
          onPress={() => undefined}
          style={[styles.panel, { backgroundColor: theme.surfaceRaised, borderColor: theme.line }]}
        >
          <View style={styles.panelHead}>
            <CardIcon icon={vm.icon} kind={vm.kind} />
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

          {vm.summary ? <Text style={[type.body, styles.panelSummary, { color: theme.text2 }]}>{vm.summary}</Text> : null}

          <Divider inset />

          <Text style={[type.meta, styles.sectionLabel, { color: theme.text3 }]}>权限预览</Text>
          <View style={styles.permRow}>
            {vm.permissions && vm.permissions.length > 0 ? (
              vm.permissions.map((p) => (
                <View key={p} style={[styles.permChip, { borderColor: theme.line, backgroundColor: theme.surface }]}>
                  <Text style={[type.meta, { color: theme.text2 }]}>{p}</Text>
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
            {vm.license ? <MetaLine label="许可" value={vm.license} /> : null}
            {vm.repository?.url ? <MetaLine label="仓库" value={vm.repository.url} /> : null}
            {vm.homepage ? <MetaLine label="主页" value={vm.homepage} /> : null}
          </View>

          <View style={styles.actions}>
            {!vm.installed ? (
              <Pressable
                disabled={busy}
                onPress={onInstall}
                accessibilityRole="button"
                style={[styles.primaryBtn, { backgroundColor: theme.accent, opacity: busy ? 0.6 : 1 }]}
              >
                <Text style={[type.meta, styles.primaryBtnText, { color: theme.onAccent }]}>
                  {busy ? '安装中…' : '安装'}
                </Text>
              </Pressable>
            ) : (
              <>
                <Pressable
                  disabled={busy}
                  onPress={onToggle}
                  accessibilityRole="button"
                  style={[styles.primaryBtn, { backgroundColor: theme.accentSoft, opacity: busy ? 0.6 : 1 }]}
                >
                  <Text style={[type.meta, styles.primaryBtnText, { color: theme.accent }]}>
                    {vm.enabled ? '禁用' : '启用'}
                  </Text>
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
    height: 34,
    borderRadius: 6,
    borderWidth: StyleSheet.hairlineWidth,
    flexDirection: 'row',
    alignItems: 'center',
    gap: 6,
    paddingHorizontal: 10,
  },
  searchInput: { flex: 1, fontSize: 14.5, paddingVertical: 0 },

  chipRow: { paddingHorizontal: space.sm, gap: space.sm, paddingBottom: space.sm },
  listBody: { paddingHorizontal: space.sm, paddingBottom: space.huge, gap: space.sm },

  card: {
    flexDirection: 'row',
    gap: space.md,
    padding: space.md,
    borderRadius: radius.card,
    borderWidth: StyleSheet.hairlineWidth,
  },
  cardIcon: { width: 44, height: 44, borderRadius: radius.sm },
  cardIconFallback: {
    width: 44,
    height: 44,
    borderRadius: radius.sm,
    borderWidth: StyleSheet.hairlineWidth,
    alignItems: 'center',
    justifyContent: 'center',
    gap: 2,
  },
  cardIconKind: { fontSize: 9, letterSpacing: 0.4 },
  cardBody: { flex: 1, minWidth: 0, gap: 4 },
  cardTop: { flexDirection: 'row', alignItems: 'center', gap: space.sm },
  cardTitle: { flex: 1, fontSize: 16, fontWeight: '600', fontFamily: serifFamily, letterSpacing: 0.4 },
  cardVersion: { fontSize: 11 },
  cardSummary: { fontSize: 13.5, lineHeight: 19 },
  cardMeta: { flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between', marginTop: 2 },
  cardAuthor: { fontSize: 11.5 },
  statusBtn: {
    paddingHorizontal: 12,
    paddingVertical: 6,
    borderRadius: radius.sm,
    borderWidth: StyleSheet.hairlineWidth,
  },
  statusBtnText: { fontSize: 12, fontWeight: '600' },

  overlay: { flex: 1, backgroundColor: 'rgba(0,0,0,0.35)', justifyContent: 'flex-end' },
  panel: {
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
  sectionLabel: { marginTop: space.sm, fontSize: 12, letterSpacing: 0.6 },
  permRow: { flexDirection: 'row', flexWrap: 'wrap', gap: space.sm, marginTop: space.xs },
  permChip: { paddingHorizontal: 10, paddingVertical: 5, borderRadius: radius.pill, borderWidth: StyleSheet.hairlineWidth },
  instructionLine: { fontSize: 12.5, marginTop: 4 },
  detailMeta: { gap: space.sm },
  metaLine: { flexDirection: 'row', gap: space.md },
  metaLabel: { width: 44 },
  metaValue: { flex: 1 },
  actions: { flexDirection: 'row', flexWrap: 'wrap', gap: space.sm, marginTop: space.sm },
  primaryBtn: { flexGrow: 1, minWidth: 120, paddingVertical: 11, borderRadius: radius.button, alignItems: 'center' },
  primaryBtnText: { fontSize: 13.5, fontWeight: '600' },
  secondaryBtn: { paddingVertical: 11, paddingHorizontal: 16, borderRadius: radius.button, borderWidth: StyleSheet.hairlineWidth },
  dangerBtn: { paddingVertical: 11, paddingHorizontal: 16, borderRadius: radius.button, borderWidth: StyleSheet.hairlineWidth },

  toast: {
    position: 'absolute',
    bottom: space.huge,
    alignSelf: 'center',
    paddingHorizontal: space.md,
    paddingVertical: space.sm,
    borderRadius: radius.pill,
  },
});
