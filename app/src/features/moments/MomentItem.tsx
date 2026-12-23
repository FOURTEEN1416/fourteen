/**
 * 微信朋友圈式单条动态（2026-12-15 视觉重做）。
 *
 * 结构对齐微信朋友圈：
 * 方形头像 + 昵称（链接色）+ 正文（长文折叠「全文」）+ 单图 + 地点 +
 * 时间/删除 + 右侧「···」按钮（弹出浅色纸签 赞 | 评论 气泡）+ 灰底赞评块
 * （「♡ 名单」与「名字：评论」内联排版）+ 底部评论输入条（发送 / 让她回一句）。
 *
 * 点赞与删除由列表层统一做乐观更新 / 回滚；评论由本组件维护，随动态一次下发。
 */

import React, { useCallback, useEffect, useRef, useState } from 'react';
import {
  ActivityIndicator,
  Alert,
  Image,
  KeyboardAvoidingView,
  Modal,
  Platform,
  Pressable,
  StyleSheet,
  Text,
  TextInput,
  useWindowDimensions,
  View,
} from 'react-native';
import { Ionicons } from '@expo/vector-icons';
import { useVideoPlayer, VideoView, type VideoPlayer } from 'expo-video';

import {
  addMomentComment,
  aiReplyMoment,
  getMomentComments,
} from '../../api/appApi';
import { Avatar } from '../../components/Avatar';
import { PaperBackdrop } from '../../components/PaperBackdrop';
import { ME_AVATAR } from '../../lib/meAvatar';
import { characterImage } from '../../lib/characterImage';
import type { AppMoment, AppMomentComment, CharacterPhotoKey } from '../../shared/contracts';
import { useTheme } from '../../theme/ThemeProvider';
import { cover, serifFamily, shadow } from '../../theme/tokens';
import { momentPalette, wechatTime } from './palette';

interface Props {
  moment: AppMoment;
  cid: string;
  authorName: string;
  myName: string;
  isMe: boolean;
  onLike: (moment: AppMoment) => void;
  onDelete: (moment: AppMoment) => void;
}

const POPUP_W = 148;
const POPUP_H = 40;

function MomentItem({
  moment,
  cid,
  authorName,
  myName,
  isMe,
  onLike,
  onDelete,
}: Props) {
  const { theme } = useTheme();
  const P = momentPalette(theme);
  const { width: winW, height: winH } = useWindowDimensions();

  const [expandedText, setExpandedText] = useState(false);
  const [comments, setComments] = useState<AppMomentComment[]>(moment.comments ?? []);
  const [commentsLoaded, setCommentsLoaded] = useState(Array.isArray(moment.comments));
  const [commentsLoading, setCommentsLoading] = useState(false);
  const [commentsError, setCommentsError] = useState<string | null>(null);

  const [actionOpen, setActionOpen] = useState(false);
  const [popup, setPopup] = useState<{ x: number; y: number; w: number; h: number } | null>(null);

  const [commentOpen, setCommentOpen] = useState(false);
  const [draft, setDraft] = useState('');
  const [sending, setSending] = useState(false);
  const [aiBusy, setAiBusy] = useState(false);

  const [remoteImageFailed, setRemoteImageFailed] = useState(false);
  const [localImageFailed, setLocalImageFailed] = useState(false);
  const actionRef = useRef<any>(null);
  const inputRef = useRef<React.ComponentRef<typeof TextInput>>(null);

  const loadComments = useCallback(async () => {
    setCommentsLoading(true);
    setCommentsError(null);
    try {
      const res = await getMomentComments(moment.id);
      setComments(res.items ?? []);
      setCommentsLoaded(true);
    } catch (err) {
      setCommentsError(err instanceof Error ? err.message : '评论暂时读不到');
    } finally {
      setCommentsLoading(false);
    }
  }, [moment.id]);

  const openActions = () => {
    setActionOpen(true);
    actionRef.current?.measureInWindow((x: number, y: number, w: number, h: number) =>
      setPopup({ x, y, w, h }),
    );
  };

  const openComment = () => {
    setCommentOpen(true);
    if (!commentsLoaded && !commentsLoading && !commentsError) void loadComments();
  };

  // Modal 里的 autoFocus 在 Android 上常不生效：等弹层挂载后手动 focus。
  useEffect(() => {
    if (!commentOpen) return;
    const t = setTimeout(() => inputRef.current?.focus(), 180);
    return () => clearTimeout(t);
  }, [commentOpen]);

  const sendComment = async () => {
    const text = draft.trim();
    if (!text || sending) return;
    setSending(true);
    try {
      const res = await addMomentComment(moment.id, text);
      setComments((prev) => [...prev, res]);
      setDraft('');
      setCommentOpen(false);
    } catch (err) {
      Alert.alert('评论没发出去', err instanceof Error ? err.message : '再试一次。');
    } finally {
      setSending(false);
    }
  };

  const askHerReply = async () => {
    const text = draft.trim();
    if (!text || aiBusy) return;
    setAiBusy(true);
    try {
      const res = await aiReplyMoment(moment.id, text);
      setDraft('');
      setCommentOpen(false);
      // 后端会同时落「我的评论 + 她的回复」，优先以服务端列表为准。
      try {
        const list = await getMomentComments(moment.id);
        setComments(list.items ?? []);
        setCommentsLoaded(true);
      } catch {
        const extra: AppMomentComment[] = [];
        if (res.comment) extra.push(res.comment);
        if (extra.length > 0) setComments((prev) => [...prev, ...extra]);
      }
    } catch (err) {
      Alert.alert('她暂时没接上', err instanceof Error ? err.message : '再试一次。');
    } finally {
      setAiBusy(false);
    }
  };

  // 配图只认无脸场景（life-*）或服务端给的 image_url；远程挂了回退本地素材。
  const localImageSource =
    moment.image_key && moment.image_key.startsWith('life-')
      ? characterImage(cid, moment.image_key as CharacterPhotoKey) ??
        characterImage('default', moment.image_key as CharacterPhotoKey)
      : null;
  const remoteImageSource =
    moment.image_url && !remoteImageFailed ? { uri: moment.image_url } : null;
  const imageSource = remoteImageSource ?? (localImageFailed ? null : localImageSource);

  // 本机自选媒体（后端动态暂无媒体字段，仅乐观条目携带；刷新后以服务端为准）。
  const ext = moment as AppMoment & {
    localUri?: string;
    mediaKind?: 'image' | 'video';
  };
  const localImageUri = ext.mediaKind === 'image' ? ext.localUri ?? null : null;
  const videoUri = ext.mediaKind === 'video' ? ext.localUri ?? null : null;
  const resolvedImageSource = localImageUri ? { uri: localImageUri } : imageSource;

  const [videoOpen, setVideoOpen] = useState(false);

  const longText = moment.text.length > 120;
  const placeMood = [moment.place, moment.mood].filter(Boolean).join(' · ');
  const commentCount = Math.max(moment.comment_count ?? 0, comments.length);
  const hasInteract = moment.likes > 0 || commentCount > 0 || comments.length > 0;
  const likersText =
    moment.likers && moment.likers.length > 0
      ? moment.likers.join('，')
      : moment.likes > 0
        ? `${moment.likes} 人觉得赞`
        : '';

  const popupLeft = popup
    ? Math.max(8, Math.min(popup.x + popup.w - POPUP_W, winW - POPUP_W - 8))
    : 8;
  const popupTop = popup
    ? popup.y + popup.h + 6 + POPUP_H > winH - 32
      ? Math.max(12, popup.y - POPUP_H - 6)
      : popup.y + popup.h + 6
    : 80;

  return (
    <View style={[styles.row, { borderBottomColor: P.divider }]}>
      <View style={styles.avatarCol}>
        {isMe ? (
          <Image source={ME_AVATAR} style={styles.meAvatarImg} />
        ) : (
          <Avatar id={cid} name={authorName} size={42} radius={4} />
        )}
      </View>

      <View style={styles.content}>
        <Text style={[styles.name, { color: P.link }]} numberOfLines={1}>
          {authorName}
        </Text>

        {moment.text ? (
          <>
            <Text
              style={[styles.body, { color: P.text }]}
              numberOfLines={longText && !expandedText ? 6 : undefined}
            >
              {moment.text}
            </Text>
            {longText ? (
              <Pressable onPress={() => setExpandedText((v) => !v)} hitSlop={6}>
                <Text style={[styles.moreText, { color: P.link }]}>
                  {expandedText ? '收起' : '全文'}
                </Text>
              </Pressable>
            ) : null}
          </>
        ) : null}

        {resolvedImageSource ? (
          <Image
            source={resolvedImageSource}
            style={styles.image}
            resizeMode="cover"
            onError={() => {
              if (remoteImageSource) setRemoteImageFailed(true);
              else setLocalImageFailed(true);
            }}
          />
        ) : null}

        {videoUri ? (
          <Pressable
            onPress={() => setVideoOpen(true)}
            accessibilityRole="button"
            accessibilityLabel="播放视频"
            style={[styles.image, styles.videoThumbWrap]}
          >
            <View style={[styles.videoThumb, { backgroundColor: P.block }]}>
              <Ionicons name="play-circle" size={34} color={P.link} />
            </View>
          </Pressable>
        ) : null}
        {videoOpen && videoUri ? (
          <MomentVideoModal uri={videoUri} onClose={() => setVideoOpen(false)} />
        ) : null}

        {placeMood ? (
          <Text style={[styles.place, { color: P.link }]} numberOfLines={1}>
            {placeMood}
          </Text>
        ) : null}

        <View style={styles.actionRow}>
          <Text style={[styles.time, { color: P.sub }]}>{wechatTime(moment.ts)}</Text>
          {isMe ? (
            <Pressable onPress={() => onDelete(moment)} hitSlop={8} accessibilityLabel="删除">
              <Text style={[styles.time, { color: P.link, marginLeft: 12 }]}>删除</Text>
            </Pressable>
          ) : null}
          <View style={{ flex: 1 }} />
          <Pressable
            ref={actionRef}
            onPress={openActions}
            hitSlop={{ top: 12, bottom: 12, left: 7, right: 7 }}
            accessibilityRole="button"
            accessibilityLabel="赞和评论"
            style={[styles.moreBtn, { backgroundColor: P.block }]}
          >
            <View style={[styles.moreDot, { backgroundColor: P.link }]} />
            <View style={[styles.moreDot, { backgroundColor: P.link }]} />
          </Pressable>
        </View>

        {hasInteract ? (
          <View style={[styles.block, { backgroundColor: P.block }]}>
            {moment.likes > 0 ? (
              <View style={styles.likeRow}>
                <Pressable
                  onPress={() => onLike(moment)}
                  hitSlop={8}
                  accessibilityRole="button"
                  accessibilityLabel={moment.liked ? '取消赞' : '赞'}
                >
                  <Ionicons
                    name={moment.liked ? 'heart' : 'heart-outline'}
                    size={14}
                    color={P.link}
                  />
                </Pressable>
                <Text style={[styles.likeNames, { color: P.link }]}>{likersText}</Text>
              </View>
            ) : null}

            {moment.likes > 0 && commentCount > 0 ? (
              <View style={[styles.blockDivider, { backgroundColor: P.divider }]} />
            ) : null}

            {commentsLoading ? (
              <View style={styles.commentsStatus}>
                <ActivityIndicator size="small" color={P.sub} />
              </View>
            ) : commentsError ? (
              <View style={styles.commentsStatus}>
                <Text style={[styles.commentText, { color: P.sub }]}>{commentsError}</Text>
                <Pressable
                  onPress={() => {
                    setCommentsError(null);
                    void loadComments();
                  }}
                  hitSlop={8}
                  accessibilityRole="button"
                  accessibilityLabel="重试评论"
                >
                  <Text style={[styles.commentText, { color: P.link, marginLeft: 8 }]}>重试</Text>
                </Pressable>
              </View>
            ) : (
              comments.map((c) => {
                const target = c.reply_to ? comments.find((x) => x.id === c.reply_to) : null;
                const who =
                  c.author_name || (c.author_kind === 'user' ? myName || '我' : authorName);
                return (
                  <Text key={c.id} style={[styles.commentText, { color: P.text }]}>
                    <Text style={{ color: P.link, fontWeight: '500' }}>{who}</Text>
                    {target ? (
                      <Text style={{ color: P.text }}>
                        {' 回复 '}
                        <Text style={{ color: P.link, fontWeight: '500' }}>
                          {target.author_name || '她'}
                        </Text>
                      </Text>
                    ) : null}
                    <Text style={{ color: P.text }}>{`：${c.text}`}</Text>
                  </Text>
                );
              })
            )}
          </View>
        ) : null}
      </View>

      {/* 纸间浅色 赞 | 评论 气泡 */}
      <Modal
        transparent
        visible={actionOpen}
        animationType="fade"
        onRequestClose={() => setActionOpen(false)}
      >
        <Pressable style={styles.popupBackdrop} onPress={() => setActionOpen(false)}>
          <View
            style={[
              styles.popup,
              shadow('pressed'),
              {
                backgroundColor: P.popupBg,
                borderColor: P.divider,
                borderWidth: StyleSheet.hairlineWidth,
                left: popupLeft,
                top: popupTop,
              },
            ]}
          >
            <Pressable
              style={styles.popupBtn}
              onPress={() => {
                setActionOpen(false);
                onLike(moment);
              }}
              accessibilityRole="button"
              accessibilityLabel={moment.liked ? '取消赞' : '赞'}
            >
              <Ionicons
                name={moment.liked ? 'heart' : 'heart-outline'}
                size={15}
                color={P.popupText}
              />
              <Text style={[styles.popupText, { color: P.popupText }]}>
                {moment.liked ? '取消' : '赞'}
              </Text>
            </Pressable>
            <View style={[styles.popupDivider, { backgroundColor: P.divider }]} />
            <Pressable
              style={styles.popupBtn}
              onPress={() => {
                setActionOpen(false);
                openComment();
              }}
              accessibilityRole="button"
              accessibilityLabel="评论"
            >
              <Ionicons name="chatbubble-outline" size={14} color={P.popupText} />
              <Text style={[styles.popupText, { color: P.popupText }]}>评论</Text>
            </Pressable>
          </View>
        </Pressable>
      </Modal>

      {/* 微信式底部评论输入条 */}
      <Modal
        transparent
        visible={commentOpen}
        animationType="fade"
        onRequestClose={() => setCommentOpen(false)}
      >
        <KeyboardAvoidingView
          behavior={Platform.OS === 'ios' ? 'padding' : 'height'}
          style={styles.commentModal}
        >
          <Pressable style={styles.commentBackdrop} onPress={() => setCommentOpen(false)} />
          <View style={[styles.commentBar, { backgroundColor: P.block, borderTopColor: P.divider }]}>
            <TextInput
              ref={inputRef}
              value={draft}
              onChangeText={setDraft}
              placeholder="评论"
              placeholderTextColor={P.placeholder}
              style={[
                styles.commentInput,
                { backgroundColor: P.page, color: P.text, borderColor: P.inputBorder },
              ]}
              multiline
              maxLength={500}
            />
            <Pressable
              onPress={() => void askHerReply()}
              disabled={!draft.trim() || aiBusy}
              hitSlop={{ top: 0, bottom: 0, left: 6, right: 6 }}
              accessibilityRole="button"
              accessibilityLabel="让她回一句"
              style={styles.aiBtn}
            >
              {aiBusy ? (
                <ActivityIndicator size="small" color={P.link} />
              ) : (
                <Ionicons
                  name="sparkles-outline"
                  size={20}
                  color={draft.trim() ? P.link : P.sub}
                />
              )}
            </Pressable>
            <Pressable
              onPress={() => void sendComment()}
              disabled={!draft.trim() || sending}
              accessibilityRole="button"
              accessibilityLabel="发送评论"
              style={[
                styles.sendBtn,
                {
                  backgroundColor: P.block,
                  borderColor: P.green,
                  opacity: draft.trim() && !sending ? 1 : 0.45,
                },
              ]}
            >
              {sending ? (
                <ActivityIndicator size="small" color={P.green} />
              ) : (
                <Text style={[styles.sendText, { color: P.green }]}>发送</Text>
              )}
            </Pressable>
          </View>
        </KeyboardAvoidingView>
      </Modal>
    </View>
  );
}

/** 动态视频回放：expo-video 全屏弹层，原生控件控制播放。 */
function MomentVideoModal({ uri, onClose }: { uri: string; onClose: () => void }) {
  const player: VideoPlayer = useVideoPlayer({ uri }, (p) => {
    p.play();
  });
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    const t = setInterval(() => {
      setLoading(player.status === 'loading' || player.status === 'idle');
    }, 200);
    return () => clearInterval(t);
  }, [player]);

  return (
    <Modal visible transparent animationType="fade" onRequestClose={onClose}>
      <View style={[styles.videoModalBg, { backgroundColor: cover.paper }]}>
        <PaperBackdrop calm />
        <VideoView player={player} style={styles.videoView} nativeControls contentFit="contain" />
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
  row: {
    flexDirection: 'row',
    alignItems: 'flex-start',
    paddingHorizontal: 16,
    paddingTop: 14,
    paddingBottom: 12,
    borderBottomWidth: StyleSheet.hairlineWidth,
  },
  avatarCol: { width: 42, marginRight: 10 },
  meAvatarImg: { width: 42, height: 42, borderRadius: 4 },
  content: { flex: 1, minWidth: 0 },
  name: { fontSize: 15.5, lineHeight: 21, fontWeight: '600', fontFamily: serifFamily, letterSpacing: 0.4 },
  body: { fontSize: 15.5, lineHeight: 22.5, marginTop: 4 },
  moreText: { fontSize: 15, lineHeight: 21, marginTop: 2 },
  image: {
    width: 200,
    height: 150,
    borderRadius: 3,
    marginTop: 8,
  },
  videoThumbWrap: { overflow: 'hidden' },
  videoThumb: { flex: 1, alignItems: 'center', justifyContent: 'center' },
  videoModalBg: { flex: 1, alignItems: 'center', justifyContent: 'center' },
  videoView: { width: '100%', height: '100%' },
  videoLoading: {
    position: 'absolute',
    top: 0,
    left: 0,
    right: 0,
    bottom: 0,
    alignItems: 'center',
    justifyContent: 'center',
  },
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
  place: { fontSize: 13, lineHeight: 18, marginTop: 7 },
  actionRow: {
    flexDirection: 'row',
    alignItems: 'center',
    marginTop: 9,
    minHeight: 24,
  },
  time: { fontSize: 12.5, lineHeight: 17 },
  moreBtn: {
    width: 30,
    height: 21,
    borderRadius: 4,
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'center',
    gap: 4,
  },
  moreDot: { width: 4, height: 4, borderRadius: 2 },
  block: {
    marginTop: 8,
    borderRadius: 4,
    paddingHorizontal: 9,
    paddingVertical: 6,
    gap: 3,
  },
  likeRow: { flexDirection: 'row', alignItems: 'flex-start', gap: 5 },
  likeNames: { flex: 1, fontSize: 13.5, lineHeight: 19.5, fontWeight: '500' },
  blockDivider: { height: StyleSheet.hairlineWidth, marginVertical: 3 },
  commentText: { fontSize: 13.5, lineHeight: 19.5 },
  commentsStatus: { flexDirection: 'row', alignItems: 'center', paddingVertical: 2 },

  popupBackdrop: { flex: 1 },
  popup: {
    position: 'absolute',
    width: POPUP_W,
    height: POPUP_H,
    borderRadius: 5,
    flexDirection: 'row',
    alignItems: 'center',
    overflow: 'hidden',
  },
  popupBtn: {
    flex: 1,
    height: POPUP_H,
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'center',
    gap: 5,
  },
  popupDivider: { width: StyleSheet.hairlineWidth, height: 22 },
  popupText: { fontSize: 14.5, fontWeight: '500' },

  commentModal: { flex: 1, justifyContent: 'flex-end' },
  commentBackdrop: {
    position: 'absolute',
    top: 0,
    left: 0,
    right: 0,
    bottom: 0,
    backgroundColor: 'rgba(0,0,0,0.12)',
  },
  commentBar: {
    flexDirection: 'row',
    alignItems: 'flex-end',
    gap: 8,
    paddingHorizontal: 10,
    paddingVertical: 8,
    borderTopWidth: StyleSheet.hairlineWidth,
  },
  commentInput: {
    flex: 1,
    minHeight: 44,
    maxHeight: 96,
    borderRadius: 8,
    borderWidth: StyleSheet.hairlineWidth,
    paddingHorizontal: 10,
    paddingVertical: 7,
    fontSize: 16,
    lineHeight: 21,
  },
  aiBtn: {
    width: 32,
    height: 44,
    alignItems: 'center',
    justifyContent: 'center',
  },
  sendBtn: {
    height: 44,
    paddingHorizontal: 13,
    borderRadius: 8,
    borderWidth: 1,
    alignItems: 'center',
    justifyContent: 'center',
  },
  sendText: { fontSize: 14.5, fontWeight: '600' },
});

export default React.memo(MomentItem);
