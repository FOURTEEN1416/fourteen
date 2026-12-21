/**
 * 「+」附加面板（messages 域）。
 *
 * 4 列网格、每格 72 高（图标 26 + 文字 12.5）；220ms 上滑入场，点遮罩关闭；
 * 「减少动效」开启时动画降为静态。
 *
 * 入口：相册 / 拍摄 / 视频 / 表情 / 通话 / 能力 / 分享。媒体项仅单聊开放，
 * 多人会话点击给提示，不崩。
 */

import React, { useEffect, useRef } from 'react';
import {
  Animated,
  Easing,
  Modal,
  Pressable,
  Share,
  StyleSheet,
  Text,
  View,
} from 'react-native';
import { Ionicons } from '@expo/vector-icons';
import {
  launchCameraAsync,
  launchImageLibraryAsync,
  type ImagePickerAsset,
} from 'expo-image-picker';
import { getDocumentAsync } from 'expo-document-picker';
import { readAsStringAsync, EncodingType } from 'expo-file-system/legacy';

import { useApp } from '../../store/appStore';
import { useTheme } from '../../theme/ThemeProvider';
import { motion, radius, space } from '../../theme/tokens';
import { useSheetBottomPad } from '../../lib/useSheetInset';
import { useSystemReduceMotion } from '../../lib/a11y';
import { light as hapticLight } from '../../lib/haptics';

const IMAGE_MAX_BYTES = 5 * 1024 * 1024;
const VIDEO_MAX_BYTES = 12 * 1024 * 1024;
const FILE_MAX_BYTES = 12 * 1024 * 1024;

/** 允许的文档类型：docx / txt / md / pdf / csv */
const FILE_TYPES = [
  'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
  'text/plain',
  'text/markdown',
  'application/pdf',
  'text/csv',
];

export interface PlusPanelProps {
  /** 面板是否可见。 */
  visible: boolean;
  /** 点遮罩 / 关闭。 */
  onClose: () => void;
  /** 通话入口。 */
  onCall: () => void;
  /** 视频通话入口（仅单聊）。 */
  onOpenVideoCall?: () => void;
  /** 打开能力面板。 */
  onAction?: () => void;
  /** 仅单聊开放媒体；多人会话为 false */
  direct?: boolean;
  /** 选好图片：base64（无 data: 前缀）、mime */
  onPickImage?: (base64: string, mime: string) => void;
  /** 选好视频：base64、mime、时长毫秒 */
  onPickVideo?: (base64: string, mime: string, durationMs: number) => void;
  /** 选好文档：base64、mime、文件名（docx/txt/md/pdf/csv） */
  onPickFile?: (base64: string, mime: string, filename: string) => void;
  /** 点表情包入口：打开表情面板 */
  onEmoji?: () => void;
  /** 媒体选择 / 超限提示 */
  onMediaError?: (message: string) => void;
}

const CELL_HEIGHT = 72;
const SLIDE_OFFSET = 48;

/** 估算资产字节数：优先 fileSize，否则按 base64 长度折算 */
function assetBytes(asset: ImagePickerAsset, base64: string | null): number {
  if (typeof asset.fileSize === 'number' && asset.fileSize > 0) return asset.fileSize;
  return base64 ? Math.floor((base64.length * 3) / 4) : 0;
}

export function PlusPanel({
  visible,
  onClose,
  onCall,
  onOpenVideoCall,
  onAction,
  direct = true,
  onPickImage,
  onPickVideo,
  onPickFile,
  onEmoji,
  onMediaError,
}: PlusPanelProps) {
  const { theme, type } = useTheme();
  const reduceMotion = useApp((s) => s.settings.reduce_motion) || useSystemReduceMotion();
  const bottomPad = useSheetBottomPad();
  const slide = useRef(new Animated.Value(SLIDE_OFFSET)).current;

  useEffect(() => {
    if (!visible) return;
    if (reduceMotion) {
      slide.setValue(0);
      return;
    }
    slide.setValue(SLIDE_OFFSET);
    Animated.timing(slide, {
      toValue: 0,
      duration: motion.base,
      easing: Easing.out(Easing.cubic),
      useNativeDriver: true,
    }).start();
  }, [visible, reduceMotion, slide]);

  const guardDirect = (): boolean => {
    if (direct) return true;
    onMediaError?.('仅单聊支持发送图片 / 视频 / 表情');
    return false;
  };

  const readBase64 = async (asset: ImagePickerAsset): Promise<string | null> => {
    if (asset.base64) return asset.base64;
    if (!asset.uri) return null;
    return readAsStringAsync(asset.uri, { encoding: EncodingType.Base64 });
  };

  /** 优先用系统给的 mime；缺失时按文件名 / uri 后缀兜底，避免 PNG 被标成 JPEG。 */
  const mimeOf = (asset: ImagePickerAsset): string => {
    if (asset.mimeType) return asset.mimeType;
    const name = `${asset.fileName ?? ''} ${asset.uri ?? ''}`.toLowerCase();
    if (name.includes('.png')) return 'image/png';
    if (name.includes('.webp')) return 'image/webp';
    if (name.includes('.gif')) return 'image/gif';
    return 'image/jpeg';
  };

  const pickImage = async (camera: boolean) => {
    if (!guardDirect()) return;
    try {
      // quality=1：不二次压缩，保留 PNG 透明通道（quality<1 在 Android 会丢 alpha 变黑底）。
      // 相册多选：最多 9 张；拍摄仍单张（相机不支持多选）。
      const result = camera
        ? await launchCameraAsync({ mediaTypes: ['images'], base64: true, quality: 1 })
        : await launchImageLibraryAsync({
            mediaTypes: ['images'],
            base64: true,
            quality: 1,
            allowsMultipleSelection: true,
            selectionLimit: 9,
          });
      if (result.canceled) return;
      const assets = result.assets ?? [];
      if (assets.length === 0) return;

      const picked: Array<{ base64: string; mime: string }> = [];
      const failures: string[] = [];
      for (const asset of assets) {
        const base64 = await readBase64(asset);
        if (!base64) {
          failures.push('一张图片读取失败');
          continue;
        }
        if (assetBytes(asset, base64) > IMAGE_MAX_BYTES) {
          failures.push('一张图片超过 5MB');
          continue;
        }
        picked.push({ base64, mime: mimeOf(asset) });
      }

      if (picked.length === 0) {
        onMediaError?.(failures[0] ?? '图片没选上');
        return;
      }
      onClose();
      // 逐张走既有单图链路：占位 → 上传 → 流式发送；失败条目留在气泡上可重试。
      for (const item of picked) {
        onPickImage?.(item.base64, item.mime);
      }
      if (failures.length > 0) {
        onMediaError?.(`${failures[0]}，其余 ${picked.length} 张已发送`);
      }
    } catch (err) {
      onMediaError?.(err instanceof Error ? err.message : '图片没选上');
    }
  };

  /** 文档 mime 兜底：选择器缺 mimeType 时按文件名后缀判定 */
  const fileMime = (name: string, fallback?: string): string => {
    if (fallback) return fallback;
    const lower = name.toLowerCase();
    if (lower.endsWith('.pdf')) return 'application/pdf';
    if (lower.endsWith('.md')) return 'text/markdown';
    if (lower.endsWith('.csv')) return 'text/csv';
    if (lower.endsWith('.docx'))
      return 'application/vnd.openxmlformats-officedocument.wordprocessingml.document';
    return 'text/plain';
  };

  const pickFile = async () => {
    if (!guardDirect()) return;
    try {
      const result = await getDocumentAsync({ type: FILE_TYPES, copyToCacheDirectory: true });
      if (result.canceled) return;
      const asset = result.assets?.[0];
      if (!asset?.uri) {
        onMediaError?.('文档没选上');
        return;
      }
      const name = asset.name || '文档';
      if (typeof asset.size === 'number' && asset.size > FILE_MAX_BYTES) {
        onMediaError?.('文档超过 12MB，选小一点的');
        return;
      }
      const base64 = await readAsStringAsync(asset.uri, { encoding: EncodingType.Base64 });
      if (!base64) {
        onMediaError?.('文档读取失败，换一个试试');
        return;
      }
      const bytes = Math.floor((base64.length * 3) / 4);
      if (bytes > FILE_MAX_BYTES) {
        onMediaError?.('文档超过 12MB，选小一点的');
        return;
      }
      onClose();
      onPickFile?.(base64, fileMime(name, asset.mimeType), name);
    } catch (err) {
      onMediaError?.(err instanceof Error ? err.message : '文档没选上');
    }
  };

  const pickVideo = async () => {
    if (!guardDirect()) return;
    try {
      const result = await launchImageLibraryAsync({
        mediaTypes: ['videos'],
        videoMaxDuration: 30,
        base64: false,
      });
      if (result.canceled) return;
      const asset = result.assets?.[0];
      if (!asset) return;
      const base64 = await readBase64(asset);
      if (!base64) {
        onMediaError?.('视频读取失败，换一个试试');
        return;
      }
      if (assetBytes(asset, base64) > VIDEO_MAX_BYTES) {
        onMediaError?.('视频超过 12MB，选短一点的');
        return;
      }
      onClose();
      onPickVideo?.(base64, asset.mimeType ?? 'video/mp4', asset.duration ?? 0);
    } catch (err) {
      onMediaError?.(err instanceof Error ? err.message : '视频没选上');
    }
  };

  // 分享当前会话的一句话；系统分享面板取消 / 失败静默处理。
  const handleShare = async () => {
    onClose();
    try {
      await Share.share({ message: '来看看我和她的聊天。' });
    } catch {
      /* 用户取消或系统不可用，不打断对话 */
    }
  };

  const items: Array<{
    key: string;
    label: string;
    icon: keyof typeof Ionicons.glyphMap;
    onPress: () => void;
  }> = [
    { key: 'album', label: '相册', icon: 'image-outline', onPress: () => void pickImage(false) },
    { key: 'camera', label: '拍摄', icon: 'camera-outline', onPress: () => void pickImage(true) },
    { key: 'video', label: '视频', icon: 'videocam-outline', onPress: () => void pickVideo() },
    {
      key: 'file',
      label: '文件',
      icon: 'document-outline',
      onPress: () => void pickFile(),
    },
    {
      key: 'sticker',
      label: '表情',
      icon: 'happy-outline',
      onPress: () => {
        if (!guardDirect()) return;
        onClose();
        onEmoji?.();
      },
    },
    { key: 'call', label: '通话', icon: 'call-outline', onPress: () => { onClose(); onCall(); } },
    {
      key: 'video-call',
      label: '视频通话',
      icon: 'videocam-outline',
      onPress: () => {
        if (!guardDirect()) return;
        onClose();
        onOpenVideoCall?.();
      },
    },
    ...(onAction
      ? [{ key: 'action', label: '能力', icon: 'sparkles-outline' as const, onPress: () => { onClose(); onAction(); } }]
      : []),
    { key: 'share', label: '分享', icon: 'share-outline', onPress: () => void handleShare() },
  ];

  return (
    <Modal transparent visible={visible} animationType="none" onRequestClose={onClose}>
      <Pressable
        style={[styles.backdrop, { backgroundColor: theme.overlay }]}
        onPress={onClose}
      >
        <Animated.View
          style={[
            styles.panel,
            { backgroundColor: theme.surface, borderTopColor: theme.line, paddingBottom: bottomPad },
            { transform: [{ translateY: slide }] },
          ]}
        >
          <View style={styles.grid}>
            {items.map((item) => (
              <Pressable
                key={item.key}
                onPress={() => {
                  void hapticLight();
                  item.onPress();
                }}
                accessibilityRole="button"
                accessibilityLabel={item.label}
                style={({ pressed }) => [
                  styles.cell,
                  { opacity: pressed ? 0.6 : 1 },
                ]}
              >
                <Ionicons name={item.icon} size={26} color={theme.text} />
                <Text style={[type.meta, { color: theme.text2, marginTop: space.xs }]}>
                  {item.label}
                </Text>
              </Pressable>
            ))}
          </View>
        </Animated.View>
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
    alignItems: 'center',
    flexWrap: 'wrap',
  },
  cell: {
    flexBasis: '25%',
    height: CELL_HEIGHT,
    alignItems: 'center',
    justifyContent: 'center',
    gap: space.xs,
  },
});
