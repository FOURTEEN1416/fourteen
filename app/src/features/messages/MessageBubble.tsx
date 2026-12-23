/**
 * 统一消息气泡（单聊 / 多人共用）。
 *
 * - 自己 / 对方两态；multi 时对方气泡额外显示名字 + 头像，单聊不显示；
 * - 支持 replySnippet（气泡内引用块）、recalled（墓碑）、status（pending / streaming /
 *   failed）、tail（同组末条带小尾巴）；
 * - 媒体类型（契约 08 §6）：image 圆角图片气泡 + 全屏预览；sticker 无气泡底 120×120；
 *   voice 语音条 + 转写文本；video 缩略占位 + 弹层播放；text 保持纸间皮肤。
 *
 * 头像口径：左侧 assistant 与右侧 user 的每一条消息、每一段气泡都渲染头像，
 * 不再按分组 / 连续消息隐藏；`showAvatar` 仅为兼容调用方保留，不再参与显隐判定。
 */

import React, { useEffect, useRef, useState } from 'react';
import {
  ActivityIndicator,
  Image,
  Linking,
  Modal,
  Pressable,
  ScrollView,
  Share,
  StyleSheet,
  Text,
  View,
} from 'react-native';
import { Ionicons } from '@expo/vector-icons';
import { useVideoPlayer, VideoView, type VideoPlayer } from 'expo-video';
import type { AudioPlayer } from 'expo-audio';

import { mediaUrl } from '../../api/appApi';
import { authHeaders } from '../../api/client';
import { playUrl, stopPlayback } from '../../api/audio';
import type { SourceRef, VoiceSegment } from '../../shared/contracts';
import type { ChatMessage } from './model';
import { bodyText, isRecalled, isTextFile, stickerSource } from './model';
import { copyText } from './MessageActions';
import { queueStatusLabel } from './offlineSendState';
import { AppLinkCard, AppLinkTransition, parseAppLinkCard } from '../chat/AppLinkCard';
import { executeClientTool } from '../chat/agentClientTools';
import { ME_AVATAR } from '../../lib/meAvatar';
import { PortraitAvatar } from './PortraitAvatar';
import { useTheme } from '../../theme/ThemeProvider';
import { cover, radius, serifFamily, space } from '../../theme/tokens';
import { PaperBackdrop } from '../../components/PaperBackdrop';

interface MediaSource {
  uri: string;
  headers?: Record<string, string>;
}

interface MessageBubbleProps {
  kind: 'direct' | 'multi';
  msg: ChatMessage;
  /** 兼容调用方保留：头像始终渲染，该字段不再控制显隐。 */
  showAvatar: boolean;
  showName: boolean;
  /** 同组最后一条（控制尾巴与间距） */
  tail: boolean;
  /** 多选态：该消息是否被选中。 */
  selected?: boolean;
  /** 多选态点按切换选中（非多选态不调用）；入参为消息行 id。 */
  onToggleSelect?: (id: string) => void;
  onLongPress: (msg: ChatMessage) => void;
  onRetry: (msg: ChatMessage) => void;
}

/** 语音条静态声波高度（0–1） */
const VOICE_BARS = [0.5, 0.9, 0.7, 1, 0.6, 0.8, 0.4];

/** 文件类型标签（按 mime 兜底文件名后缀） */
function fileKindLabel(mime: string, filename: string): string {
  const lower = `${mime} ${filename}`.toLowerCase();
  if (lower.includes('pdf')) return 'PDF';
  if (lower.includes('wordprocessingml') || lower.endsWith('.docx')) return 'Word 文档';
  if (lower.includes('markdown') || lower.endsWith('.md')) return 'Markdown';
  if (lower.includes('csv') || lower.endsWith('.csv')) return 'CSV 表格';
  return '文本文件';
}

function formatDuration(durationMs: number): string {
  const sec = Math.max(1, Math.round((durationMs || 0) / 1000));
  return `${sec}″`;
}

function MessageBubbleImpl({
  kind,
  msg,
  showName,
  tail,
  selected = false,
  onToggleSelect,
  onLongPress,
  onRetry,
}: MessageBubbleProps) {
  const { theme, type } = useTheme();
  const mine = msg.sender === 'user';
  const selectable = Boolean(onToggleSelect);
  const rowId = msg.messageId ?? msg.key;

  // 读屏可达入口：复制正文 / 打开长按菜单（引用、撤回、删除等仍在既有菜单内）。
  const body = bodyText(msg);
  const bubbleActions = [
    ...(body ? [{ name: 'copy', label: '复制' }] : []),
    { name: 'more', label: '更多操作' },
  ];
  const onBubbleAction = (event: { nativeEvent: { actionName: string } }) => {
    const name = event.nativeEvent.actionName;
    if (name === 'copy') {
      void copyText(body);
    } else if (name === 'more') {
      onLongPress(msg);
    }
  };

  /** 多选态勾选圈：叠在气泡角上，不挪动头像与气泡位置。 */
  const renderSelectBadge = () =>
    selected ? (
      <View style={[styles.selectBadge, { backgroundColor: theme.accent, borderColor: theme.surface }]}>
        <Ionicons name="checkmark" size={13} color={theme.onAccent} />
      </View>
    ) : null;

  const [playing, setPlaying] = useState(false);
  const [imagePreview, setImagePreview] = useState<MediaSource | null>(null);
  const [videoMediaId, setVideoMediaId] = useState<string | null>(null);
  const [filePreview, setFilePreview] = useState<{
    filename: string;
    content: string;
    loading: boolean;
    error: string | null;
  } | null>(null);
  const [transitionVisible, setTransitionVisible] = useState(false);
  const [fallback, setFallback] = useState<{ label: string; fallback_url?: string } | null>(null);
  const playerRef = useRef<AudioPlayer | null>(null);

  /** 拉取文本类文件正文；非文本 / 无 mediaId 不动作；加载失败给轻提示，不崩溃。 */
  const openFilePreview = async (msg: ChatMessage) => {
    if (!msg.mediaId || !isTextFile(msg.mediaMime, msg.mediaFilename)) return;
    const filename = msg.mediaFilename || msg.voiceText || '文档';
    setFilePreview({ filename, content: '', loading: true, error: null });
    try {
      const res = await fetch(mediaUrl(msg.mediaId), { headers: authHeaders() });
      const content = await res.text();
      setFilePreview({ filename, content, loading: false, error: null });
    } catch (err) {
      setFilePreview({
        filename,
        content: '',
        loading: false,
        error: err instanceof Error ? err.message : '读取失败',
      });
    }
  };

  // 离开消息时停掉本条语音；播放器由 audio 模块单例回收。
  useEffect(() => {
    return () => {
      if (playerRef.current) {
        stopPlayback();
        playerRef.current = null;
      }
    };
  }, []);

  // ── 墓碑：不显示原始正文，重启后走服务端 recalled_at 仍在 ──
  if (isRecalled(msg)) {
    return (
      <View style={styles.tombRow}>
        <Text style={[type.meta, { color: theme.text3, fontSize: 12 }]}>
          {msg.recalledBy === 'user' || mine ? '你撤回了一条消息' : '她撤回了一条消息'}
        </Text>
      </View>
    );
  }

  if (msg.sender === 'system') {
    return (
      <View style={styles.systemRow}>
        <Text style={[type.meta, { color: theme.text3, textAlign: 'center' }]} numberOfLines={2}>
          {bodyText(msg)}
        </Text>
      </View>
    );
  }

  // 语音媒体：优先她的 voice 对象，否则取本人上传的 mediaId
  const voiceMedia =
    msg.voice ??
    (msg.mediaId
      ? { media_id: msg.mediaId, mime: msg.mediaMime, duration_ms: msg.mediaDurationMs }
      : null);

  // 多段短语音：1.6.0 起一条长回复拆成多条语音条顺序播放
  const segments = msg.voice?.segments ?? [];

  const resolveImageSource = (): MediaSource | null => {
    if (msg.localBase64) return { uri: msg.localBase64 };
    if (msg.localUri) return { uri: msg.localUri };
    if (msg.mediaId) return { uri: mediaUrl(msg.mediaId), headers: authHeaders() };
    return null;
  };

  const toggleVoice = () => {
    if (playing) {
      stopPlayback();
      playerRef.current = null;
      setPlaying(false);
      return;
    }
    // 优先直放 SSE 下发的 audio_base64；否则按 media_id 走 /media/{id}
    const sourceUri = msg.localBase64 ?? (voiceMedia ? mediaUrl(voiceMedia.media_id) : null);
    if (!sourceUri) return;
    const player = playUrl(sourceUri, msg.localBase64 ? undefined : authHeaders());
    playerRef.current = player;
    player.addListener('playbackStatusUpdate', (status) => {
      if (status.didJustFinish) {
        setPlaying(false);
        playerRef.current = null;
      }
    });
    setPlaying(true);
  };

  const bubbles = msg.bubbles.length > 0 ? msg.bubbles : ['…'];
  const lastIndex = bubbles.length - 1;

  const renderQuote = () =>
    msg.replySnippet && (msg.replySnippet.text || msg.replySnippet.sender) ? (
      <View style={[styles.quote, { borderColor: theme.line, backgroundColor: theme.surface2 }]}>
        <View style={[styles.quoteBar, { backgroundColor: theme.her }]} />
        <View style={styles.quoteBody}>
          <Text
            style={[type.meta, { color: theme.her, fontSize: 11.5, flexShrink: 1, minWidth: 0 }]}
            numberOfLines={1}
          >
            {msg.replySnippet.sender}
          </Text>
          <Text
            style={[type.meta, { color: theme.text2, fontSize: 12, flexShrink: 1, minWidth: 0 }]}
            numberOfLines={1}
          >
            {msg.replySnippet.text}
          </Text>
        </View>
      </View>
    ) : null;

  const renderMentions = () =>
    msg.mentions.length > 0 ? (
      <View style={styles.mentionRow}>
        {msg.mentions.map((mention) => (
          <Text key={mention} style={[type.meta, { color: theme.her, fontWeight: '700' }]}>
            @{mention}
          </Text>
        ))}
      </View>
    ) : null;

  const renderStatus = () => {
    // 离线队列条目（pending / failed）优先：待发送 → 待发送；满 3 次仍失败 → 发送失败，点此重试
    if (msg.offline && (msg.status === 'pending' || msg.status === 'failed')) {
      const qStatus = msg.status === 'failed' ? 'failed' : 'pending';
      return (
        <View style={[styles.metaRow, { alignSelf: mine ? 'flex-end' : 'flex-start' }]}>
          <Pressable
            onPress={() => onRetry(msg)}
            hitSlop={8}
            accessibilityRole="button"
            accessibilityLabel="重试发送"
            style={styles.metaAction}
          >
            <Text
              style={[
                type.meta,
                { color: msg.status === 'failed' ? theme.danger : theme.text3, fontSize: 11 },
              ]}
            >
              {queueStatusLabel(qStatus)}
            </Text>
          </Pressable>
        </View>
      );
    }
    if (msg.status === 'failed') {
      return (
        <View style={[styles.metaRow, { alignSelf: mine ? 'flex-end' : 'flex-start' }]}>
          <Pressable
            onPress={() => onRetry(msg)}
            hitSlop={8}
            accessibilityRole="button"
            accessibilityLabel="重发"
            style={styles.metaAction}
          >
            <Ionicons name="refresh" size={13} color={theme.danger} />
            <Text style={[type.meta, { color: theme.danger, fontSize: 11 }]}>重发</Text>
          </Pressable>
        </View>
      );
    }
    return null;
  };

  // ── 表情包：无气泡底，120×120，长按仍可撤回 ──
  if (msg.messageType === 'sticker') {
    const local = stickerSource(msg.stickerId);
    const stickerImg = local != null ? local : msg.localUri ? { uri: msg.localUri } : null;
    return (
      <View
        style={[
          styles.row,
          { justifyContent: mine ? 'flex-end' : 'flex-start', marginTop: tail ? 10 : 3 },
        ]}
      >
        {!mine ? (
          <View style={styles.avatarCol}>
            <PortraitAvatar cid={msg.characterId} name={msg.name} size={40} />
          </View>
        ) : null}
        <View style={[styles.bubbleCol, { alignItems: mine ? 'flex-end' : 'flex-start' }]}>
          {renderQuote()}
          <Pressable
            onLongPress={() => onLongPress(msg)}
            onPress={() => onToggleSelect?.(rowId)}
            delayLongPress={280}
            hitSlop={8}
            accessibilityRole="button"
            accessibilityLabel="表情包"
            accessibilityState={{ selected }}
            accessibilityActions={bubbleActions}
            onAccessibilityAction={onBubbleAction}
          >
            {stickerImg ? (
              <Image source={stickerImg} style={styles.sticker} resizeMode="contain" />
            ) : (
              <Ionicons name="happy-outline" size={48} color={theme.text3} />
            )}
          </Pressable>
          {renderSelectBadge()}
          {renderMentions()}
          {renderStatus()}
        </View>
        {mine ? (
          <View style={styles.avatarCol}>
            <Image source={ME_AVATAR} style={styles.meAvatar} />
          </View>
        ) : null}
      </View>
    );
  }

  // ── 图片：圆角 4，最大 220×260，点击全屏预览 ──
  if (msg.messageType === 'image') {
    const source = resolveImageSource();
    return (
      <View
        style={[
          styles.row,
          { justifyContent: mine ? 'flex-end' : 'flex-start', marginTop: tail ? 10 : 3 },
        ]}
      >
        {!mine ? (
          <View style={styles.avatarCol}>
            <PortraitAvatar cid={msg.characterId} name={msg.name} size={40} />
          </View>
        ) : null}
        <View style={[styles.bubbleCol, { alignItems: mine ? 'flex-end' : 'flex-start' }]}>
          {renderQuote()}
          <Pressable
            onLongPress={() => onLongPress(msg)}
            onPress={() => {
              if (selectable) onToggleSelect?.(rowId);
              else if (source) setImagePreview(source);
            }}
            delayLongPress={280}
            hitSlop={8}
            accessibilityRole="button"
            accessibilityLabel="图片"
            accessibilityState={{ selected }}
            accessibilityActions={bubbleActions}
            onAccessibilityAction={onBubbleAction}
          >
            {source ? (
              <Image source={source} style={styles.image} resizeMode="cover" />
            ) : (
              <View style={[styles.imagePlaceholder, { backgroundColor: theme.surface2 }]}>
                <Ionicons name="image-outline" size={28} color={theme.text3} />
              </View>
            )}
          </Pressable>
          {renderSelectBadge()}
          {imagePreview ? (
            <ImagePreviewModal source={imagePreview} onClose={() => setImagePreview(null)} />
          ) : null}
          {msg.voiceText ? (
            <Text style={[type.meta, styles.mediaCaption, { color: theme.text2 }]} numberOfLines={2}>
              {msg.voiceText}
            </Text>
          ) : null}
          {renderMentions()}
          {renderStatus()}
        </View>
        {mine ? (
          <View style={styles.avatarCol}>
            <Image source={ME_AVATAR} style={styles.meAvatar} />
          </View>
        ) : null}
      </View>
    );
  }

  // ── 语音：播放 / 暂停 + 声波 + 时长，下方转写文本 ──
  if (msg.messageType === 'voice') {
    return (
      <View
        style={[
          styles.row,
          { justifyContent: mine ? 'flex-end' : 'flex-start', marginTop: tail ? 10 : 3 },
        ]}
      >
        {!mine ? (
          <View style={styles.avatarCol}>
            <PortraitAvatar cid={msg.characterId} name={msg.name} size={40} />
          </View>
        ) : null}
        <View style={[styles.bubbleCol, { alignItems: mine ? 'flex-end' : 'flex-start' }]}>
          {renderQuote()}
          <Pressable
            onLongPress={() => onLongPress(msg)}
            onPress={() => {
              if (selectable) onToggleSelect?.(rowId);
              else toggleVoice();
            }}
            delayLongPress={280}
            hitSlop={8}
            accessibilityRole="button"
            accessibilityLabel="语音"
            accessibilityState={{ selected }}
            accessibilityActions={bubbleActions}
            onAccessibilityAction={onBubbleAction}
            style={[
              styles.voiceBubble,
              mine
                ? { backgroundColor: theme.bubbleMe, borderColor: theme.bubbleMeBorder }
                : { backgroundColor: theme.bubbleThem, borderColor: theme.bubbleThemBorder },
              selected ? { backgroundColor: theme.accentSoft, borderColor: theme.accent } : null,
            ]}
          >
            <Ionicons
              name={playing ? 'pause' : 'volume-high'}
              size={20}
              color={mine ? theme.bubbleMeText : theme.bubbleThemText}
            />
            <View style={styles.waveBars}>
              {VOICE_BARS.map((h, i) => (
                <View
                  key={i}
                  style={[
                    styles.waveBar,
                    {
                      height: 18 * h,
                      backgroundColor: mine ? theme.bubbleMeText : theme.bubbleThemText,
                    },
                  ]}
                />
              ))}
            </View>
            <Text
              style={[type.meta, styles.voiceDur, { color: mine ? theme.bubbleMeText : theme.bubbleThemText }]}
            >
              {formatDuration(voiceMedia?.duration_ms ?? msg.mediaDurationMs)}
            </Text>
          </Pressable>
          {renderSelectBadge()}
          {msg.voiceText ? (
            <Text style={[type.meta, styles.mediaCaption, { color: theme.text2 }]} numberOfLines={2}>
              {msg.voiceText}
            </Text>
          ) : null}
          {renderMentions()}
          {renderStatus()}
        </View>
        {mine ? (
          <View style={styles.avatarCol}>
            <Image source={ME_AVATAR} style={styles.meAvatar} />
          </View>
        ) : null}
      </View>
    );
  }

  // ── 视频：缩略占位 + 播放按钮 + 时长，点击弹层用 expo-video 播放 ──
  if (msg.messageType === 'video') {
    return (
      <View
        style={[
          styles.row,
          { justifyContent: mine ? 'flex-end' : 'flex-start', marginTop: tail ? 10 : 3 },
        ]}
      >
        {!mine ? (
          <View style={styles.avatarCol}>
            <PortraitAvatar cid={msg.characterId} name={msg.name} size={40} />
          </View>
        ) : null}
        <View style={[styles.bubbleCol, { alignItems: mine ? 'flex-end' : 'flex-start' }]}>
          {renderQuote()}
          <Pressable
            onLongPress={() => onLongPress(msg)}
            onPress={() => {
              if (selectable) onToggleSelect?.(rowId);
              else if (msg.mediaId) setVideoMediaId(msg.mediaId);
            }}
            delayLongPress={280}
            hitSlop={8}
            accessibilityRole="button"
            accessibilityLabel="视频"
            accessibilityState={{ selected }}
            accessibilityActions={bubbleActions}
            onAccessibilityAction={onBubbleAction}
          >
            <View style={[styles.videoThumb, { backgroundColor: theme.surface2, borderColor: theme.line }, selected ? { backgroundColor: theme.accentSoft, borderColor: theme.accent } : null]}>
              <Ionicons name="play-circle" size={40} color={theme.her} />
              {msg.mediaDurationMs > 0 ? (
                <Text style={[styles.videoDur, { color: theme.text2 }]}>
                  {formatDuration(msg.mediaDurationMs)}
                </Text>
              ) : null}
            </View>
          </Pressable>
          {renderSelectBadge()}
          {videoMediaId ? (
            <VideoPlayerModal mediaId={videoMediaId} onClose={() => setVideoMediaId(null)} />
          ) : null}
          {msg.voiceText ? (
            <Text style={[type.meta, styles.mediaCaption, { color: theme.text2 }]} numberOfLines={2}>
              {msg.voiceText}
            </Text>
          ) : null}
          {renderMentions()}
          {renderStatus()}
        </View>
        {mine ? (
          <View style={styles.avatarCol}>
            <Image source={ME_AVATAR} style={styles.meAvatar} />
          </View>
        ) : null}
      </View>
    );
  }

  // ── 文件：浅色纸感卡片（文档图标 + 文件名 + 类型），不套气泡底 ──
  if (msg.messageType === 'file') {
    const filename = msg.mediaFilename || msg.voiceText || '文档';
    return (
      <View
        style={[
          styles.row,
          { justifyContent: mine ? 'flex-end' : 'flex-start', marginTop: tail ? 10 : 3 },
        ]}
      >
        {!mine ? (
          <View style={styles.avatarCol}>
            <PortraitAvatar cid={msg.characterId} name={msg.name} size={40} />
          </View>
        ) : null}
        <View style={[styles.bubbleCol, { alignItems: mine ? 'flex-end' : 'flex-start' }]}>
          {renderQuote()}
          <Pressable
            onLongPress={() => onLongPress(msg)}
            onPress={() => {
              if (selectable) onToggleSelect?.(rowId);
              else void openFilePreview(msg);
            }}
            delayLongPress={280}
            hitSlop={8}
            accessibilityRole="button"
            accessibilityLabel="文件"
            accessibilityState={{ selected }}
            accessibilityActions={bubbleActions}
            onAccessibilityAction={onBubbleAction}
            style={[
              styles.fileCard,
              { backgroundColor: theme.surface2, borderColor: theme.line },
              selected ? { backgroundColor: theme.accentSoft, borderColor: theme.accent } : null,
            ]}
          >
            <View style={[styles.fileIcon, { backgroundColor: theme.surface, borderColor: theme.line }]}>
              <Ionicons name="document-outline" size={20} color={theme.text2} />
            </View>
            <View style={styles.fileBody}>
              <Text style={[type.meta, styles.fileName, { color: theme.text }]} numberOfLines={2}>
                {filename}
              </Text>
              <Text style={[type.meta, styles.fileMeta, { color: theme.text3 }]} numberOfLines={1}>
                {fileKindLabel(msg.mediaMime, filename)}
              </Text>
            </View>
          </Pressable>
          {renderSelectBadge()}
          {filePreview ? (
            <FilePreviewModal preview={filePreview} onClose={() => setFilePreview(null)} />
          ) : null}
          {renderMentions()}
          {renderStatus()}
        </View>
        {mine ? (
          <View style={styles.avatarCol}>
            <Image source={ME_AVATAR} style={styles.meAvatar} />
          </View>
        ) : null}
      </View>
    );
  }

  // ── 文本：原纸间气泡（尾巴 / 描边不破坏）；每一段气泡单独成行并各带头像 ──
  return (
    <View style={styles.textGroup}>
      {kind === 'multi' && !mine && showName ? (
        <View style={[styles.headCol, { alignSelf: mine ? 'flex-end' : 'flex-start' }]}>
          <Text style={[type.meta, styles.name, { color: theme.text3, fontSize: 11.5 }]} numberOfLines={1}>
            {msg.name}
          </Text>
        </View>
      ) : null}

      {bubbles.map((part, i) => {
        const last = i === lastIndex;
        const streaming = msg.streaming && last;
        const parsed = parseAppLinkCard(part);
        return (
          <View
            key={`${msg.key}-b-${i}`}
            style={[
              styles.row,
              { justifyContent: mine ? 'flex-end' : 'flex-start', marginTop: i === 0 ? (tail ? 10 : 3) : 3 },
            ]}
          >
            {!mine ? (
              <View style={styles.avatarCol}>
                <PortraitAvatar cid={msg.characterId} name={msg.name} size={40} />
              </View>
            ) : null}

            <View style={[styles.bubbleCol, { alignItems: mine ? 'flex-end' : 'flex-start' }]}>
              {i === 0 ? renderQuote() : null}
              {parsed ? (
                <AppLinkCard
                  payload={parsed}
                  onPress={() => {
                    setTransitionVisible(true);
                    void executeClientTool('open_app_link', {
                      scheme: parsed.scheme,
                      payload: parsed.payload,
                      problem_id: parsed.payload,
                      label: parsed.label,
                    }).then((res) => {
                      if (!res.ok && res.error === 'TARGET_APP_MISSING') {
                        const result =
                          res.result && typeof res.result === 'object'
                            ? (res.result as Record<string, unknown>)
                            : {};
                        const fallbackUrl =
                          typeof result.fallback_url === 'string' && result.fallback_url
                            ? result.fallback_url
                            : undefined;
                        setFallback({ label: parsed.label, fallback_url: fallbackUrl });
                      }
                    });
                  }}
                />
              ) : (
              <Pressable
                onLongPress={() => onLongPress(msg)}
                onPress={() => {
                  if (selectable) onToggleSelect?.(rowId);
                }}
                delayLongPress={280}
                hitSlop={8}
                accessibilityRole="button"
                accessibilityLabel={part || '消息'}
                accessibilityState={{ selected }}
                accessibilityActions={bubbleActions}
                onAccessibilityAction={onBubbleAction}
                style={styles.bubblePress}
              >
                <View
                  style={[
                    styles.bubble,
                    mine
                      ? { backgroundColor: theme.bubbleMe, borderColor: theme.bubbleMeBorder }
                      : { backgroundColor: theme.bubbleThem, borderColor: theme.bubbleThemBorder },
                    last ? null : styles.bubbleNotTail,
                    selected ? { backgroundColor: theme.accentSoft, borderColor: theme.accent } : null,
                  ]}
                >
                  <Text
                    style={[
                      type.chat,
                      { color: mine ? theme.bubbleMeText : theme.bubbleThemText, flexShrink: 1, minWidth: 0 },
                    ]}
                  >
                    {part}
                    {streaming ? <Text style={{ opacity: 0.7 }}> ▍</Text> : null}
                  </Text>
                  {last ? (
                    <>
                      {/* 1.4.5 尾巴描边层：与气泡描边同色，接缝连续 */}
                      <View
                        style={[
                          styles.tail,
                          styles.tailOuter,
                          mine ? styles.tailOuterMine : styles.tailOuterThem,
                          mine
                            ? { borderLeftColor: theme.bubbleMeBorder }
                            : { borderRightColor: theme.bubbleThemBorder },
                        ]}
                      />
                      {/* 尾巴填充层：与气泡半透纸面的等效实色，盖住气泡边线，无断线 */}
                      <View
                        style={[
                          styles.tail,
                          mine ? styles.tailMine : styles.tailThem,
                          mine
                            ? { borderLeftColor: theme.bubbleMeSolid }
                            : { borderRightColor: theme.bubbleThemSolid },
                        ]}
                      />
                    </>
                  ) : null}
                </View>
              </Pressable>
              )}
              {renderSelectBadge()}

              {last ? (
                <>
                  {/* 她的语音回复：多段时堆叠多条短语音条；单段 / 旧消息保持单条语音条 */}
                  {msg.voice ? (
                    segments.length > 1 ? (
                      <VoiceSegments segments={segments} mine={mine} />
                    ) : (
                      <Pressable
                        onPress={toggleVoice}
                        hitSlop={6}
                        accessibilityRole="button"
                        accessibilityLabel={playing ? '停止播放语音' : '播放语音'}
                        style={[
                          styles.replyVoiceBar,
                          { backgroundColor: theme.bubbleThem, borderColor: theme.bubbleThemBorder },
                        ]}
                      >
                        <Ionicons name={playing ? 'pause' : 'play'} size={14} color={theme.bubbleThemText} />
                        {VOICE_BARS.map((h, j) => (
                          <View
                            key={`rv-${j}`}
                            style={[
                              styles.waveBar,
                              { height: 4 + Math.round(h * 10), backgroundColor: theme.bubbleThemText, opacity: playing ? 0.85 : 0.45 },
                            ]}
                          />
                        ))}
                        <Text style={[type.meta, styles.voiceDur, { color: theme.bubbleThemText }]}>
                          {formatDuration(voiceMedia?.duration_ms ?? msg.voice.duration_ms)}
                        </Text>
                      </Pressable>
                    )
                  ) : null}

                  {/* 她附带的表情包：文本之后单独一张，不套气泡底 */}
                  {msg.stickerId ? (
                    <Pressable
                      onLongPress={() => onLongPress(msg)}
                      delayLongPress={280}
                      hitSlop={6}
                      accessibilityRole="button"
                      accessibilityLabel="表情包"
                    >
                      <Image
                        source={stickerSource(msg.stickerId) ?? undefined}
                        style={styles.trailingSticker}
                        resizeMode="contain"
                      />
                    </Pressable>
                  ) : null}

                  <SourcesBlock sources={msg.sources} />

                  {renderMentions()}
                  {renderStatus()}
                </>
              ) : null}
            </View>

            {mine ? (
              <View style={styles.avatarCol}>
                <Image source={ME_AVATAR} style={styles.meAvatar} />
              </View>
            ) : null}
          </View>
        );
      })}

      {imagePreview ? (
        <ImagePreviewModal source={imagePreview} onClose={() => setImagePreview(null)} />
      ) : null}
      {videoMediaId ? (
        <VideoPlayerModal mediaId={videoMediaId} onClose={() => setVideoMediaId(null)} />
      ) : null}

      <AppLinkTransition visible={transitionVisible} onDone={() => setTransitionVisible(false)} />
      {fallback ? (
        <Modal visible transparent animationType="fade" onRequestClose={() => setFallback(null)}>
          <Pressable style={styles.fallbackOverlay} onPress={() => setFallback(null)}>
            <View
              style={[styles.fallbackPanel, { backgroundColor: theme.surfaceRaised, borderColor: theme.line }]}
            >
              <Ionicons name="alert-circle-outline" size={26} color={theme.danger} />
              <Text style={[type.body, styles.fallbackTitle, { color: theme.text }]}>未安装对应应用</Text>
              <Text style={[type.meta, styles.fallbackHint, { color: theme.text2 }]}>
                「{fallback.label}」暂时无法打开。WebView 兜底默认关闭，可通过下载链接安装。
              </Text>
              {fallback.fallback_url ? (
                <Pressable
                  onPress={() => void Linking.openURL(fallback.fallback_url!).catch(() => undefined)}
                  accessibilityRole="link"
                >
                  <Text style={[type.meta, styles.fallbackLink, { color: theme.accent }]}>
                    {fallback.fallback_url}
                  </Text>
                </Pressable>
              ) : null}
              <Pressable
                onPress={() => setFallback(null)}
                accessibilityRole="button"
                style={[styles.fallbackClose, { borderColor: theme.line }]}
              >
                <Text style={[type.meta, { color: theme.text2 }]}>关闭</Text>
              </Pressable>
            </View>
          </Pressable>
        </Modal>
      ) : null}
    </View>
  );
}

/** 消息气泡：memo 浅比较，避免行内状态 / 滚动触发整列表重渲染。 */
export const MessageBubble = React.memo(MessageBubbleImpl);
function VoiceSegments({ segments, mine }: { segments: VoiceSegment[]; mine: boolean }) {
  const { theme, type } = useTheme();
  const [activeIndex, setActiveIndex] = useState<number | null>(null);
  const playerRef = useRef<AudioPlayer | null>(null);

  useEffect(
    () => () => {
      if (playerRef.current) {
        stopPlayback();
        playerRef.current = null;
      }
    },
    [],
  );

  const play = (idx: number) => {
    if (activeIndex === idx) {
      stopPlayback();
      playerRef.current = null;
      setActiveIndex(null);
      return;
    }
    stopPlayback();
    const seg = segments[idx];
    if (!seg) return;
    const source = seg.audio_base64
      ? `data:${seg.mime};base64,${seg.audio_base64}`
      : mediaUrl(seg.media_id);
    const player = playUrl(source, seg.audio_base64 ? undefined : authHeaders());
    playerRef.current = player;
    setActiveIndex(idx);
    player.addListener('playbackStatusUpdate', (status) => {
      if (status.didJustFinish) {
        setActiveIndex(null);
        playerRef.current = null;
        if (idx + 1 < segments.length) play(idx + 1);
      }
    });
  };

  const barBg = mine ? theme.bubbleMe : theme.bubbleThem;
  const barBorder = mine ? theme.bubbleMeBorder : theme.bubbleThemBorder;
  const barText = mine ? theme.bubbleMeText : theme.bubbleThemText;

  return (
    <View style={styles.segmentCol}>
      {segments.map((seg, i) => {
        const active = activeIndex === i;
        return (
          <Pressable
            key={`seg-${i}`}
            onPress={() => play(i)}
            hitSlop={6}
            accessibilityRole="button"
            accessibilityLabel={active ? '停止播放语音' : '播放语音'}
            style={[
              styles.segmentBar,
              { backgroundColor: barBg, borderColor: barBorder },
              active ? { borderColor: theme.accent, backgroundColor: theme.accentSoft } : null,
            ]}
          >
            <Ionicons name={active ? 'pause' : 'play'} size={13} color={barText} />
            {seg.text ? (
              <Text style={[type.meta, styles.segmentText, { color: barText }]} numberOfLines={1}>
                {seg.text}
              </Text>
            ) : (
              <View style={styles.waveBars}>
                {VOICE_BARS.map((h, j) => (
                  <View key={j} style={[styles.waveBar, { height: 14 * h, backgroundColor: barText }]} />
                ))}
              </View>
            )}
            <Text style={[type.meta, styles.segmentDur, { color: barText }]}>
              {formatDuration(seg.duration_ms)}
            </Text>
          </Pressable>
        );
      })}
    </View>
  );
}

/** 依据 / 来源：气泡下方折叠小字，展开后列出标题与链接 */
function SourcesBlock({ sources }: { sources: SourceRef[] }) {
  const { theme, type } = useTheme();
  const [open, setOpen] = useState(false);
  if (!sources || sources.length === 0) return null;
  return (
    <View style={styles.sourcesBlock}>
      <Pressable
        onPress={() => setOpen((v) => !v)}
        hitSlop={8}
        accessibilityRole="button"
        accessibilityLabel="查看依据"
        style={styles.sourcesToggle}
      >
        <Ionicons name={open ? 'chevron-up' : 'chevron-down'} size={12} color={theme.text3} />
        <Text style={[type.meta, { color: theme.text3, fontSize: 11.5 }]}>
          查看依据（{sources.length}）
        </Text>
      </Pressable>
      {open ? (
        <View style={styles.sourcesList}>
          {sources.map((s, i) => (
            <View key={i} style={styles.sourceRow}>
              <Text
                style={[type.meta, { color: theme.text2, fontSize: 12, flexShrink: 1, minWidth: 0 }]}
                numberOfLines={1}
              >
                {s.title}
              </Text>
              {s.url ? (
                <Text style={[type.meta, { color: theme.text3, fontSize: 11 }]} numberOfLines={1}>
                  {s.url}
                </Text>
              ) : null}
            </View>
          ))}
        </View>
      ) : null}
    </View>
  );
}

/** 全屏图片预览：纸间浅底，点按关闭 */
function ImagePreviewModal({ source, onClose }: { source: MediaSource; onClose: () => void }) {
  return (
    <Modal visible transparent animationType="fade" onRequestClose={onClose}>
      <Pressable style={[styles.previewBg, { backgroundColor: cover.paper }]} onPress={onClose}>
        <PaperBackdrop calm />
        <Image source={source} style={styles.previewImage} resizeMode="contain" />
      </Pressable>
    </Modal>
  );
}

/** 文本文件预览：浅色纸感 Modal，文件名 + 正文滚动；分享 / 关闭。 */
function FilePreviewModal({
  preview,
  onClose,
}: {
  preview: { filename: string; content: string; loading: boolean; error: string | null };
  onClose: () => void;
}) {
  const { theme, type } = useTheme();

  const share = async () => {
    if (!preview.content) return;
    try {
      await Share.share({ title: preview.filename, message: preview.content });
    } catch {
      /* 用户取消分享：忽略 */
    }
  };

  return (
    <Modal visible transparent animationType="fade" onRequestClose={onClose}>
      <View style={[styles.previewBg, { backgroundColor: cover.paper }]}>
        <PaperBackdrop calm />
        <View style={[styles.fileModal, { backgroundColor: theme.surface, borderColor: theme.line }]}>
          <Text style={[type.meta, styles.fileName, { color: theme.text }]} numberOfLines={2}>
            {preview.filename}
          </Text>
          {preview.loading ? (
            <View style={styles.fileBodyCenter}>
              <ActivityIndicator color={cover.indigoInk} />
            </View>
          ) : preview.error ? (
            <Text style={[type.meta, { color: theme.danger }]}>{preview.error}</Text>
          ) : (
            <ScrollView style={styles.fileBodyScroll} contentContainerStyle={styles.fileBodyContent}>
              <Text style={[type.meta, { color: theme.text2, fontSize: 13, lineHeight: 20 }]}>
                {preview.content}
              </Text>
            </ScrollView>
          )}
          <View style={styles.fileActions}>
            <Pressable
              onPress={onClose}
              hitSlop={8}
              accessibilityRole="button"
              accessibilityLabel="关闭"
              style={[styles.fileActionBtn, { borderColor: theme.line }]}
            >
              <Text style={[type.meta, { color: theme.text2 }]}>关闭</Text>
            </Pressable>
            <Pressable
              onPress={() => void share()}
              disabled={!preview.content}
              hitSlop={8}
              accessibilityRole="button"
              accessibilityLabel="分享"
              style={[
                styles.fileActionBtn,
                { backgroundColor: theme.accentSoft, borderColor: theme.accent },
              ]}
            >
              <Text style={[type.meta, { color: theme.accent, fontWeight: '600' }]}>分享</Text>
            </Pressable>
          </View>
        </View>
      </View>
    </Modal>
  );
}

/** 视频弹层：独立小组件持有 player，避免条件调用 hooks；纸间浅底播放 */
function VideoPlayerModal({ mediaId, onClose }: { mediaId: string; onClose: () => void }) {
  const player: VideoPlayer = useVideoPlayer(
    { uri: mediaUrl(mediaId), headers: authHeaders() },
    (p) => {
      p.play();
    },
  );
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    const t = setInterval(() => {
      const s = player.status;
      setLoading(s === 'loading' || s === 'idle');
    }, 200);
    return () => clearInterval(t);
  }, [player]);

  return (
    <Modal visible transparent animationType="fade" onRequestClose={onClose}>
      <View style={[styles.previewBg, { backgroundColor: cover.paper }]}>
        <PaperBackdrop calm />
        <VideoView player={player} style={styles.previewVideo} nativeControls contentFit="contain" />
        {loading ? (
          <View style={styles.videoLoading}>
            <ActivityIndicator color={cover.indigoInk} />
          </View>
        ) : null}
        <Pressable
          onPress={onClose}
          hitSlop={10}
          accessibilityRole="button"
          accessibilityLabel="关闭视频"
          style={[
            styles.videoClose,
            { backgroundColor: cover.paperBase, borderColor: cover.hairline },
          ]}
        >
          <Ionicons name="close" size={24} color={cover.ink} />
        </Pressable>
      </View>
    </Modal>
  );
}

const styles = StyleSheet.create({
  row: { flexDirection: 'row', alignItems: 'flex-start', gap: 8, paddingHorizontal: 12 },
  textGroup: { flexDirection: 'column' },
  avatarCol: { width: 40, height: 40 },
  meAvatar: { width: 40, height: 40, borderRadius: 4 },
  bubbleCol: { maxWidth: '72%', flexShrink: 1, minWidth: 0 },
  headCol: { maxWidth: '72%', flexShrink: 1, minWidth: 0 },
  name: { marginBottom: 4, marginLeft: 2 },
  quote: {
    flexDirection: 'row',
    alignSelf: 'stretch',
    borderWidth: StyleSheet.hairlineWidth,
    borderRadius: radius.bubble,
    marginBottom: 5,
    overflow: 'hidden',
  },
  quoteBar: { width: 3, borderRadius: radius.pill, alignSelf: 'stretch' },
  quoteBody: { flex: 1, minWidth: 0, paddingHorizontal: space.sm, paddingVertical: space.sm2, gap: 2 },
  bubblePress: { marginVertical: 2 },
  selectBadge: {
    position: 'absolute',
    top: -6,
    left: -6,
    width: 22,
    height: 22,
    borderRadius: 11,
    borderWidth: 1.5,
    alignItems: 'center',
    justifyContent: 'center',
    zIndex: 2,
  },
  replyVoiceBar: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 3,
    marginTop: 4,
    paddingHorizontal: 10,
    paddingVertical: 6,
    borderRadius: 4,
    borderWidth: StyleSheet.hairlineWidth,
  },
  segmentCol: { marginTop: 4, gap: 6, maxWidth: 220 },
  segmentBar: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 8,
    paddingHorizontal: 10,
    paddingVertical: 7,
    borderRadius: 4,
    borderWidth: StyleSheet.hairlineWidth,
    maxWidth: '100%',
  },
  segmentText: { flex: 1, minWidth: 0, fontSize: 12 },
  segmentDur: { fontSize: 12 },
  trailingSticker: { width: 104, height: 104, marginTop: 4 },
  bubble: {
    paddingHorizontal: 12,
    paddingVertical: 9,
    borderRadius: 4,
    borderWidth: StyleSheet.hairlineWidth,
    maxWidth: '100%',
    flexShrink: 1,
  },
  bubbleNotTail: { borderWidth: StyleSheet.hairlineWidth },
  tail: {
    position: 'absolute',
    width: 0,
    height: 0,
    borderTopColor: 'transparent',
    borderBottomColor: 'transparent',
  },
  // 内层填充三角：高 8（4+4）/ 长 6，根部压进气泡 1px 盖住边线
  tailMine: { top: 13, borderTopWidth: 4, borderBottomWidth: 4, right: -5, borderLeftWidth: 6 },
  tailThem: { top: 13, borderTopWidth: 4, borderBottomWidth: 4, left: -5, borderRightWidth: 6 },
  // 外层描边三角：整体大 1px（高 10 / 长 8），与气泡描边连成一线
  tailOuter: { top: 12, borderTopWidth: 5, borderBottomWidth: 5 },
  tailOuterMine: { right: -7, borderLeftWidth: 8 },
  tailOuterThem: { left: -7, borderRightWidth: 8 },
  mentionRow: { flexDirection: 'row', flexWrap: 'wrap', gap: space.sm, marginTop: 5, marginLeft: 2 },
  metaRow: { flexDirection: 'row', alignItems: 'center', gap: 9, marginTop: 4, minHeight: 14 },
  metaAction: { flexDirection: 'row', alignItems: 'center', gap: 3, minHeight: 44, minWidth: 44, justifyContent: 'center' },
  tombRow: { alignItems: 'center', marginVertical: space.sm },
  systemRow: { paddingHorizontal: space.xxl, paddingVertical: 5 },

  sticker: { width: 120, height: 120 },
  image: { width: 220, height: 260, borderRadius: 4, maxWidth: '100%' },
  imagePlaceholder: { width: 220, height: 260, borderRadius: 4, alignItems: 'center', justifyContent: 'center' },
  mediaCaption: { marginTop: 4, maxWidth: 220 },
  voiceBubble: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: space.sm,
    paddingHorizontal: 12,
    paddingVertical: 10,
    borderRadius: 4,
    borderWidth: StyleSheet.hairlineWidth,
    maxWidth: 220,
  },
  waveBars: { flexDirection: 'row', alignItems: 'center', gap: 3, height: 18 },
  waveBar: { width: 3, borderRadius: 2 },
  voiceDur: { fontSize: 12, marginLeft: space.xs },
  videoThumb: {
    width: 220,
    height: 150,
    borderRadius: 4,
    borderWidth: StyleSheet.hairlineWidth,
    alignItems: 'center',
    justifyContent: 'center',
    maxWidth: '100%',
  },
  videoDur: {
    position: 'absolute',
    right: 8,
    bottom: 8,
    fontSize: 12,
  },
  fileCard: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: space.sm,
    width: '100%',
    maxWidth: 280,
    alignSelf: 'flex-start',
    padding: space.sm,
    borderRadius: 4,
    borderWidth: StyleSheet.hairlineWidth,
  },
  fileIcon: {
    width: 38,
    height: 38,
    borderRadius: 4,
    borderWidth: StyleSheet.hairlineWidth,
    alignItems: 'center',
    justifyContent: 'center',
  },
  fileBody: { flex: 1, minWidth: 0, gap: 2 },
  fileName: { fontSize: 13, flexShrink: 1, lineHeight: 18 },
  fileMeta: { fontSize: 11, flexShrink: 1 },
  fileModal: {
    width: '88%',
    maxHeight: '78%',
    borderRadius: radius.card,
    borderWidth: StyleSheet.hairlineWidth,
    padding: space.lg,
    gap: space.md,
  },
  fileBodyCenter: { paddingVertical: space.xl, alignItems: 'center' },
  fileBodyScroll: { maxHeight: '52%' },
  fileBodyContent: { paddingBottom: space.sm },
  fileActions: { flexDirection: 'row', justifyContent: 'flex-end', gap: space.sm },
  fileActionBtn: {
    height: 36,
    paddingHorizontal: space.md,
    borderRadius: radius.button,
    borderWidth: 1,
    alignItems: 'center',
    justifyContent: 'center',
  },
  sourcesBlock: { marginTop: 4, gap: 3 },
  sourcesToggle: { flexDirection: 'row', alignItems: 'center', gap: 3, minHeight: 22 },
  sourcesList: { gap: 4, paddingLeft: 15 },
  sourceRow: { gap: 1 },
  previewBg: { flex: 1, alignItems: 'center', justifyContent: 'center' },
  previewImage: { width: '92%', height: '86%' },
  previewVideo: { width: '100%', height: '100%' },
  videoLoading: { position: 'absolute', top: 0, left: 0, right: 0, bottom: 0, alignItems: 'center', justifyContent: 'center' },
  videoClose: {
    position: 'absolute',
    top: 18,
    right: 18,
    width: 40,
    height: 40,
    borderRadius: 20,
    alignItems: 'center',
    justifyContent: 'center',
    borderWidth: StyleSheet.hairlineWidth,
  },
  fallbackOverlay: { flex: 1, backgroundColor: 'rgba(0,0,0,0.35)', alignItems: 'center', justifyContent: 'center', padding: space.lg },
  fallbackPanel: {
    width: '86%',
    maxWidth: 320,
    borderRadius: radius.card,
    borderWidth: StyleSheet.hairlineWidth,
    padding: space.lg,
    gap: space.sm,
    alignItems: 'center',
  },
  fallbackTitle: { fontSize: 16, fontWeight: '600', fontFamily: serifFamily },
  fallbackHint: { fontSize: 12.5, lineHeight: 18, textAlign: 'center' },
  fallbackLink: { fontSize: 12, textDecorationLine: 'underline' },
  fallbackClose: {
    marginTop: space.sm,
    paddingVertical: 9,
    paddingHorizontal: space.lg,
    borderRadius: radius.button,
    borderWidth: StyleSheet.hairlineWidth,
  },
});
