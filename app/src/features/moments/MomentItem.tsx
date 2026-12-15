/**
 * 朋友圈单条动态：作者 / 正文 / 无脸配图 / 地点心情 / 点赞与评论入口 / 可展开评论区。
 *
 * 评论区职责：拉取评论、发评论、「让她回一句」（AI 气泡依次落为她的评论）。
 * 点赞与删除由列表层统一做乐观更新 / 回滚，本组件只发事件。
 */

import React, { useCallback, useEffect, useState } from 'react';
import {
  ActivityIndicator,
  Alert,
  Image,
  Pressable,
  StyleSheet,
  Text,
  TextInput,
  View,
} from 'react-native';
import { Ionicons } from '@expo/vector-icons';

import {
  addMomentComment,
  aiReplyMoment,
  getMomentComments,
} from '../../api/appApi';
import { characterImage } from '../../lib/characterImage';
import type { AppMoment, AppMomentComment, CharacterPhotoKey } from '../../shared/contracts';
import { useTheme } from '../../theme/ThemeProvider';
import { radius, space, touch } from '../../theme/tokens';
import { relative } from '../world/format';

interface Props {
  moment: AppMoment;
  cid: string;
  authorName: string;
  onLike: (moment: AppMoment) => void;
  onLongPress: (moment: AppMoment) => void;
}

function commentFallback(id: string, momentId: string, text: string, ts: number): AppMomentComment {
  return {
    id,
    moment_id: momentId,
    author_kind: 'character',
    author_name: '她',
    text,
    reply_to: '',
    ts,
  };
}

export default function MomentItem({ moment, cid, authorName, onLike, onLongPress }: Props) {
  const { theme, type } = useTheme();
  const [expanded, setExpanded] = useState(false);
  const [comments, setComments] = useState<AppMomentComment[]>([]);
  const [commentsLoaded, setCommentsLoaded] = useState(false);
  const [commentsLoading, setCommentsLoading] = useState(false);
  const [commentsError, setCommentsError] = useState<string | null>(null);
  const [draft, setDraft] = useState('');
  const [sending, setSending] = useState(false);
  const [aiBusy, setAiBusy] = useState(false);
  const [remoteImageFailed, setRemoteImageFailed] = useState(false);
  const [localImageFailed, setLocalImageFailed] = useState(false);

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

  // 只在展开后拉一次：空评论也算「拉过了」。否则 comments.length === 0 会让
  // 加载完成后的状态回到初始条件，effect 再次触发，形成请求风暴直到 429。
  useEffect(() => {
    if (expanded && !commentsLoaded && !commentsLoading && !commentsError) {
      void loadComments();
    }
  }, [expanded, commentsLoaded, commentsLoading, commentsError, loadComments]);

  const toggleComments = () => setExpanded((prev) => !prev);

  // 配图只认无脸场景（life-*）或服务端给的 image_url；远程图挂了回退本地素材，本地也挂才隐藏。
  const localImageSource =
    moment.image_key && moment.image_key.startsWith('life-')
      ? characterImage(cid, moment.image_key as CharacterPhotoKey)
      : null;
  const remoteImageSource =
    moment.image_url && !remoteImageFailed ? { uri: moment.image_url } : null;
  const imageSource =
    remoteImageSource ?? (localImageFailed ? null : localImageSource);

  const sendComment = async () => {
    const text = draft.trim();
    if (!text || sending) return;
    setSending(true);
    try {
      const res = await addMomentComment(moment.id, text);
      setComments((prev) => [...prev, res]);
      setDraft('');
    } catch (err) {
      Alert.alert('没发出去', err instanceof Error ? err.message : '再试一次。');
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
      const additions: AppMomentComment[] = [];
      if (res.comment) additions.push(res.comment);
      const now = Math.floor(Date.now() / 1000);
      res.bubbles.forEach((b, idx) => {
        additions.push(
          commentFallback(`${moment.id}-ai-${now}-${idx}`, moment.id, b, now),
        );
      });
      setComments((prev) => [...prev, ...additions]);
      setDraft('');
    } catch (err) {
      Alert.alert('她暂时没接上', err instanceof Error ? err.message : '再试一次。');
    } finally {
      setAiBusy(false);
    }
  };

  const placeMood = [moment.place, moment.mood].filter(Boolean).join(' · ');
  const commentCount = moment.comment_count ?? comments.length;

  return (
    <Pressable
      style={[styles.card, { backgroundColor: theme.surface, borderColor: theme.line }]}
      onLongPress={() => onLongPress(moment)}
      delayLongPress={400}
    >
      {/* 作者行 */}
      <View style={styles.authorRow}>
        <View style={[styles.avatar, { backgroundColor: theme.surface2, borderColor: theme.line }]}>
          <Text style={[type.body, { color: theme.her, fontWeight: '600' }]} numberOfLines={1}>
            {authorName.trim().slice(0, 1) || '她'}
          </Text>
        </View>
        <View style={{ flex: 1 }}>
          <Text style={[type.body, { color: theme.text, fontSize: 15, fontWeight: '500' }]} numberOfLines={1}>
            {authorName}
          </Text>
          <Text style={[type.meta, { color: theme.text3, marginTop: 1 }]} numberOfLines={1}>
            {relative(moment.ts)}
          </Text>
        </View>
      </View>

      {/* 正文 */}
      {moment.text ? (
        <Text style={[type.body, { color: theme.text, lineHeight: 23, marginTop: space.sm }]}>
          {moment.text}
        </Text>
      ) : null}

      {/* 无脸配图（仅生活场景 key） */}
      {imageSource ? (
        <Image
          source={imageSource}
          style={styles.image}
          resizeMode="cover"
          onError={() => {
            if (remoteImageSource) setRemoteImageFailed(true);
            else setLocalImageFailed(true);
          }}
        />
      ) : null}

      {placeMood ? (
        <Text style={[type.meta, { color: theme.text3, marginTop: space.sm }]} numberOfLines={1}>
          {placeMood}
        </Text>
      ) : null}

      {/* 点赞 / 评论入口 */}
      <View style={styles.footer}>
        <Pressable
          onPress={() => onLike(moment)}
          hitSlop={space.sm}
          accessibilityRole="button"
          accessibilityLabel={moment.liked ? '取消喜欢' : '喜欢'}
          style={styles.actionBtn}
        >
          <Ionicons
            name={moment.liked ? 'heart' : 'heart-outline'}
            size={17}
            color={moment.liked ? theme.her : theme.text3}
          />
          <Text style={[type.meta, { color: moment.liked ? theme.her : theme.text3 }]}>
            {moment.likes > 0 ? moment.likes : ''}
          </Text>
        </Pressable>

        <Pressable
          onPress={toggleComments}
          hitSlop={space.sm}
          accessibilityRole="button"
          accessibilityLabel="评论"
          style={styles.actionBtn}
        >
          <Ionicons name="chatbubble-outline" size={16} color={theme.text3} />
          <Text style={[type.meta, { color: theme.text3 }]}>
            {commentCount > 0 ? commentCount : '评论'}
          </Text>
        </Pressable>
      </View>

      {/* 评论区（可展开） */}
      {expanded ? (
        <View style={[styles.comments, { borderTopColor: theme.line }]}>
          {commentsLoading ? (
            <View style={styles.commentsStatus}>
              <ActivityIndicator size="small" color={theme.accent} />
            </View>
          ) : commentsError ? (
            <View style={styles.commentsStatus}>
              <Text style={[type.meta, { color: theme.danger }]}>{commentsError}</Text>
              <Pressable
                onPress={() => {
                  setCommentsError(null);
                  void loadComments();
                }}
                hitSlop={space.sm}
              >
                <Text style={[type.meta, { color: theme.her }]}>重试</Text>
              </Pressable>
            </View>
          ) : comments.length === 0 ? (
            <Text style={[type.meta, { color: theme.text3 }]}>还没有评论，先说一句。</Text>
          ) : (
            comments.map((c) => (
              <View key={c.id} style={styles.commentRow}>
                <Text style={[type.meta, { color: c.author_kind === 'character' ? theme.her : theme.text2 }]}>
                  {c.author_name}
                </Text>
                <Text style={[type.body, { color: theme.text, flex: 1, lineHeight: 21 }]}>
                  {c.text}
                </Text>
              </View>
            ))
          )}

          {/* 评论输入：发送 + 让她回一句 */}
          <View style={styles.commentInputRow}>
            <TextInput
              value={draft}
              onChangeText={setDraft}
              placeholder="写下你的评论…"
              placeholderTextColor={theme.text3}
              multiline
              style={[styles.commentInput, { color: theme.text, borderColor: theme.line, backgroundColor: theme.surface2 }]}
              returnKeyType="send"
              onSubmitEditing={sendComment}
            />
            <Pressable
              onPress={sendComment}
              disabled={!draft.trim() || sending}
              hitSlop={space.sm}
              accessibilityRole="button"
              style={[styles.sendBtn, { backgroundColor: theme.accent, opacity: draft.trim() && !sending ? 1 : 0.4 }]}
            >
              {sending ? (
                <ActivityIndicator size="small" color="#FFF" />
              ) : (
                <Ionicons name="send" size={15} color="#FFF" />
              )}
            </Pressable>
            <Pressable
              onPress={askHerReply}
              disabled={!draft.trim() || aiBusy}
              hitSlop={space.sm}
              accessibilityRole="button"
              style={[styles.sendBtn, { backgroundColor: theme.her, opacity: draft.trim() && !aiBusy ? 1 : 0.4 }]}
            >
              {aiBusy ? (
                <ActivityIndicator size="small" color="#FFF" />
              ) : (
                <Ionicons name="sparkles" size={15} color="#FFF" />
              )}
            </Pressable>
          </View>
        </View>
      ) : null}
    </Pressable>
  );
}

const styles = StyleSheet.create({
  card: {
    marginHorizontal: space.lg,
    marginBottom: space.md,
    padding: space.lg,
    borderRadius: radius.card,
    borderWidth: StyleSheet.hairlineWidth,
  },
  authorRow: { flexDirection: 'row', alignItems: 'center', gap: space.md },
  avatar: {
    width: 38,
    height: 38,
    borderRadius: radius.avatar,
    borderWidth: StyleSheet.hairlineWidth,
    alignItems: 'center',
    justifyContent: 'center',
  },
  image: {
    width: '100%',
    height: 180,
    borderRadius: radius.bubble,
    marginTop: space.md,
  },
  footer: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: space.xl,
    marginTop: space.md,
  },
  actionBtn: { flexDirection: 'row', alignItems: 'center', gap: 5, minHeight: touch.min, paddingVertical: 4 },
  comments: { borderTopWidth: StyleSheet.hairlineWidth, marginTop: space.md, paddingTop: space.md, gap: space.sm },
  commentsStatus: { flexDirection: 'row', alignItems: 'center', gap: space.md, paddingVertical: space.sm },
  commentRow: { flexDirection: 'row', alignItems: 'flex-start', gap: space.sm },
  commentInputRow: { flexDirection: 'row', alignItems: 'center', gap: space.sm, marginTop: space.sm },
  commentInput: {
    flex: 1,
    minHeight: 40,
    maxHeight: 96,
    borderRadius: radius.input,
    borderWidth: StyleSheet.hairlineWidth,
    paddingHorizontal: space.md,
    paddingVertical: space.sm,
    fontSize: 14,
  },
  sendBtn: {
    width: 40,
    height: 40,
    borderRadius: radius.input,
    alignItems: 'center',
    justifyContent: 'center',
  },
});
