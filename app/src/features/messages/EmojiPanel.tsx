/**
 * 表情包面板（messages 域，1.8.0 P1-6）。
 *
 * 底部弹层，风格与 PlusPanel 一致；目录来自 GET /stickers，失败回落本地内置 10 格。
 * 本地 require 图优先，缺失时回落服务端 url；点选即回调 onPick(sticker_id) 并关闭。
 *
 * 收藏 / 自定义贴纸（后端无对应端点，已核实 stickers.py / routes_media.py）：
 * - 收藏只落本机（lib/stickerFavorites.ts），收藏项排在全部前面；
 * - 自定义上传只落本机 uri，发送后后端无法识别、仅本机可预览；
 * - 两者不跨端同步，重装 / 清缓存丢失。
 */

import React, { useEffect, useState } from 'react';
import {
  ActivityIndicator,
  Image,
  Modal,
  Pressable,
  StyleSheet,
  Text,
  View,
  type ImageSourcePropType,
} from 'react-native';
import { Ionicons } from '@expo/vector-icons';
import { launchImageLibraryAsync } from 'expo-image-picker';
import { readAsStringAsync, EncodingType } from 'expo-file-system/legacy';

import { getStickers } from '../../api/appApi';
import type { StickerItem } from '../../shared/contracts';
import { useTheme } from '../../theme/ThemeProvider';
import { radius, space } from '../../theme/tokens';
import { useSheetBottomPad } from '../../lib/useSheetInset';
import { stickerSource } from './model';
import {
  addCustomSticker,
  listCustomStickers,
  loadFavoriteIds,
  removeCustomSticker,
  toggleFavoriteId,
  type CustomSticker,
} from '../../lib/stickerFavorites';

/** 目录拉取失败时的本地兜底（id 与契约 08 §2 固定集合一致） */
const FALLBACK_STICKERS: StickerItem[] = [
  { id: 'hug', label: '抱抱', emoji: '🤗' },
  { id: 'happy', label: '开心', emoji: '😊' },
  { id: 'love', label: '比心', emoji: '❤️' },
  { id: 'shy', label: '害羞', emoji: '☺️' },
  { id: 'angry', label: '生气', emoji: '😠' },
  { id: 'sad', label: '难过', emoji: '😢' },
  { id: 'night', label: '晚安', emoji: '🌙' },
  { id: 'eat', label: '吃饭', emoji: '🍚' },
  { id: 'ok', label: '好的', emoji: '👌' },
  { id: 'cheer', label: '加油', emoji: '💪' },
];

const CELL_HEIGHT = 76;

/** 面板统一渲染项：内置 / 自定义同形。 */
export interface PanelSticker {
  key: string;
  id: string;
  label: string;
  source: ImageSourcePropType | null;
  favorite: boolean;
  custom: boolean;
}

/** 排序：收藏内置 → 未收藏内置 → 自定义；同类保持目录原顺序。纯函数，便于测试。 */
export function orderStickers(
  items: StickerItem[],
  favorites: string[],
  customs: CustomSticker[],
): PanelSticker[] {
  const fav = new Set(favorites);
  const builtin: PanelSticker[] = items.map((item) => {
    const local = stickerSource(item.id);
    return {
      key: item.id,
      id: item.id,
      label: item.label,
      source: local != null ? local : item.url ? { uri: item.url } : null,
      favorite: fav.has(item.id),
      custom: false,
    };
  });
  const favorited = builtin.filter((s) => s.favorite);
  const rest = builtin.filter((s) => !s.favorite);
  const customItems: PanelSticker[] = customs.map((c) => ({
    key: c.id,
    id: c.id,
    label: c.label,
    source: { uri: c.uri },
    favorite: false,
    custom: true,
  }));
  return [...favorited, ...rest, ...customItems];
}

export interface EmojiPanelProps {
  visible: boolean;
  onClose: () => void;
  /** 点选表情包：回传 sticker_id（自定义贴纸 id 后端不识别，仅本机预览） */
  onPick: (stickerId: string) => void;
}

export function EmojiPanel({ visible, onClose, onPick }: EmojiPanelProps) {
  const { theme, type } = useTheme();
  const [items, setItems] = useState<StickerItem[]>(FALLBACK_STICKERS);
  const [favorites, setFavorites] = useState<string[]>([]);
  const [customs, setCustoms] = useState<CustomSticker[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const bottomPad = useSheetBottomPad();

  useEffect(() => {
    if (!visible) return;
    let alive = true;
    setLoading(true);
    setError(null);
    getStickers()
      .then((res) => {
        if (!alive) return;
        setItems(res.items?.length ? res.items : FALLBACK_STICKERS);
      })
      .catch(() => {
        if (!alive) return;
        setItems(FALLBACK_STICKERS);
        setError('目录没连上，先看内置表情');
      })
      .finally(() => {
        if (alive) setLoading(false);
      });
    // 本机收藏与自定义贴纸与目录并行加载。
    void (async () => {
      const [fav, custom] = await Promise.all([loadFavoriteIds(), listCustomStickers()]);
      if (!alive) return;
      setFavorites(fav);
      setCustoms(custom);
    })();
    return () => {
      alive = false;
    };
  }, [visible]);

  const toggleFav = async (id: string) => {
    const next = await toggleFavoriteId(id);
    setFavorites(next);
  };

  const uploadCustom = async () => {
    try {
      const result = await launchImageLibraryAsync({
        mediaTypes: ['images'],
        base64: false,
        quality: 1,
      });
      if (result.canceled) return;
      const asset = result.assets?.[0];
      if (!asset) return;
      const base64 = asset.base64 ?? (await readAsStringAsync(asset.uri, { encoding: EncodingType.Base64 }));
      if (!base64) return;
      const mime = asset.mimeType ?? 'image/png';
      const uri = asset.uri.startsWith('data:') ? asset.uri : `data:${mime};base64,${base64}`;
      const sticker = await addCustomSticker(asset.fileName ?? '自定义', uri);
      setCustoms((list) => [...list, sticker]);
    } catch {
      setError('自定义贴纸没加上，换一张试试');
    }
  };

  const removeCustom = async (id: string) => {
    await removeCustomSticker(id);
    setCustoms((list) => list.filter((c) => c.id !== id));
  };

  const ordered = orderStickers(items, favorites, customs);

  return (
    <Modal transparent visible={visible} animationType="none" onRequestClose={onClose}>
      <Pressable style={[styles.backdrop, { backgroundColor: theme.overlay }]} onPress={onClose}>
        <View
          style={[
            styles.panel,
            { backgroundColor: theme.surface, borderTopColor: theme.line, paddingBottom: bottomPad },
          ]}
        >
          <Text style={[type.title, { color: theme.text, fontSize: 16, marginBottom: space.sm }]}>
            表情包
          </Text>

          {loading ? (
            <View style={styles.center}>
              <ActivityIndicator color={theme.her} />
            </View>
          ) : (
            <View style={styles.grid}>
              {/* 自定义上传入口 */}
              <Pressable
                onPress={() => void uploadCustom()}
                accessibilityRole="button"
                accessibilityLabel="上传自定义贴纸"
                style={({ pressed }) => [styles.cell, { opacity: pressed ? 0.6 : 1 }]}
              >
                <View style={[styles.uploadBox, { borderColor: theme.line }]}>
                  <Ionicons name="add" size={30} color={theme.text3} />
                </View>
                <Text style={[type.meta, { color: theme.text2, fontSize: 11 }]}>自定义</Text>
              </Pressable>

              {ordered.map((item) => (
                <View key={item.key} style={styles.cellWrap}>
                  <Pressable
                    onPress={() => {
                      onClose();
                      onPick(item.id);
                    }}
                    accessibilityRole="button"
                    accessibilityLabel={item.label}
                    style={({ pressed }) => [styles.cell, { opacity: pressed ? 0.6 : 1 }]}
                  >
                    {item.source ? (
                      <Image source={item.source} style={styles.sticker} resizeMode="contain" />
                    ) : (
                      <Ionicons name="happy-outline" size={36} color={theme.text3} />
                    )}
                    <Text style={[type.meta, { color: theme.text2, fontSize: 11 }]} numberOfLines={1}>
                      {item.label}
                    </Text>
                  </Pressable>

                  {/* 收藏星标（仅内置可收藏） */}
                  {!item.custom ? (
                    <Pressable
                      onPress={() => void toggleFav(item.id)}
                      accessibilityRole="button"
                      accessibilityLabel={item.favorite ? '取消收藏' : '收藏'}
                      style={styles.star}
                    >
                      <Ionicons
                        name={item.favorite ? 'star' : 'star-outline'}
                        size={16}
                        color={item.favorite ? theme.her : theme.text3}
                      />
                    </Pressable>
                  ) : (
                    <Pressable
                      onPress={() => void removeCustom(item.id)}
                      accessibilityRole="button"
                      accessibilityLabel="删除自定义贴纸"
                      style={styles.star}
                    >
                      <Ionicons name="trash-outline" size={15} color={theme.text3} />
                    </Pressable>
                  )}
                </View>
              ))}
            </View>
          )}

          <Text style={[type.meta, { color: theme.text3, marginTop: space.sm }]}>
            收藏与自定义贴纸仅保存在本机，不跨端同步
          </Text>
          {error ? (
            <Text style={[type.meta, { color: theme.danger, marginTop: space.xxs }]}>{error}</Text>
          ) : null}
        </View>
      </Pressable>
    </Modal>
  );
}

const styles = StyleSheet.create({
  backdrop: {
    flex: 1,
    justifyContent: 'flex-end',
  },
  panel: {
    borderTopWidth: 0.5,
    borderTopLeftRadius: radius.card,
    borderTopRightRadius: radius.card,
    paddingTop: space.md,
    paddingHorizontal: space.sm,
  },
  grid: {
    flexDirection: 'row',
    flexWrap: 'wrap',
  },
  cellWrap: {
    flexBasis: '20%',
    position: 'relative',
  },
  cell: {
    height: CELL_HEIGHT,
    alignItems: 'center',
    justifyContent: 'center',
    gap: 4,
  },
  uploadBox: {
    width: 48,
    height: 48,
    borderRadius: radius.avatar,
    borderWidth: 0.5,
    borderStyle: 'dashed',
    alignItems: 'center',
    justifyContent: 'center',
  },
  sticker: { width: 48, height: 48 },
  star: {
    position: 'absolute',
    top: 2,
    right: 6,
    width: 24,
    height: 24,
    alignItems: 'center',
    justifyContent: 'center',
  },
  center: { paddingVertical: space.xl, alignItems: 'center' },
});
