/**
 * 表情包面板（messages 域）。
 *
 * 底部弹层，风格与 PlusPanel 一致；目录来自 GET /stickers，失败回落本地内置 10 格。
 * 本地 require 图优先，缺失时回落服务端 url；点选即回调 onPick(sticker_id) 并关闭。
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
} from 'react-native';
import { Ionicons } from '@expo/vector-icons';

import { getStickers } from '../../api/appApi';
import type { StickerItem } from '../../shared/contracts';
import { useTheme } from '../../theme/ThemeProvider';
import { radius, space } from '../../theme/tokens';
import { stickerSource } from './model';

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

export interface EmojiPanelProps {
  visible: boolean;
  onClose: () => void;
  /** 点选表情包：回传 sticker_id */
  onPick: (stickerId: string) => void;
}

export function EmojiPanel({ visible, onClose, onPick }: EmojiPanelProps) {
  const { theme, type } = useTheme();
  const [items, setItems] = useState<StickerItem[] | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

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
    return () => {
      alive = false;
    };
  }, [visible]);

  const resolveSource = (item: StickerItem) => {
    const local = stickerSource(item.id);
    if (local != null) return local;
    return item.url ? { uri: item.url } : null;
  };

  return (
    <Modal transparent visible={visible} animationType="none" onRequestClose={onClose}>
      <Pressable style={[styles.backdrop, { backgroundColor: theme.overlay }]} onPress={onClose}>
        <View
          style={[
            styles.panel,
            { backgroundColor: theme.surface, borderTopColor: theme.line },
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
              {(items ?? FALLBACK_STICKERS).map((item) => {
                const source = resolveSource(item);
                return (
                  <Pressable
                    key={item.id}
                    onPress={() => {
                      onClose();
                      onPick(item.id);
                    }}
                    accessibilityRole="button"
                    accessibilityLabel={item.label}
                    style={({ pressed }) => [styles.cell, { opacity: pressed ? 0.6 : 1 }]}
                  >
                    {source ? (
                      <Image source={source} style={styles.sticker} resizeMode="contain" />
                    ) : (
                      <Ionicons name="happy-outline" size={36} color={theme.text3} />
                    )}
                    <Text style={[type.meta, { color: theme.text2, fontSize: 11 }]} numberOfLines={1}>
                      {item.label}
                    </Text>
                  </Pressable>
                );
              })}
            </View>
          )}

          {error ? (
            <Text style={[type.meta, { color: theme.text3, marginTop: space.sm }]}>{error}</Text>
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
    paddingBottom: space.lg,
    paddingHorizontal: space.sm,
  },
  grid: {
    flexDirection: 'row',
    flexWrap: 'wrap',
  },
  cell: {
    flexBasis: '20%',
    height: CELL_HEIGHT,
    alignItems: 'center',
    justifyContent: 'center',
    gap: 4,
  },
  sticker: { width: 48, height: 48 },
  center: { paddingVertical: space.xl, alignItems: 'center' },
});
