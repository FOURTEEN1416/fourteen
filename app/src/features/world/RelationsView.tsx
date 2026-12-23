/**
 * 世界·关系星图：以她为中心的双轨道星图——中心节点带细环与柔光，
 * 内层轨道布卫星刻度点，外层轨道均匀排布关系节点；旋转细连线连向中心，
 * 边的粗细 / 透明度表示亲密度。点节点浮出「谁 · 关系 · 最近一次互动」卡片。
 * 无关系时保留空轨道 + 中心节点 + 卫星刻度点，不放两行孤零零文字。
 *
 * 数据来自 GET /world/{cid}/relations（appApi.getRelations），只读；不引外部力导向图。
 */

import React, { useCallback, useEffect, useMemo, useState } from 'react';
import {
  Alert,
  LayoutChangeEvent,
  Modal,
  Pressable,
  StyleSheet,
  Text,
  TextInput,
  View,
} from 'react-native';
import { Ionicons } from '@expo/vector-icons';

import { getRelations } from '../../api/appApi';
import { updateRelationship } from '../../api/worldApi';
import type { RelationEdgeView, RelationWeb } from '../../shared/contracts';
import { Avatar } from '../../components/Avatar';
import { Card, ErrorState, Skeleton } from '../../components/ui';
import { useApp } from '../../store/appStore';
import { useTheme } from '../../theme/ThemeProvider';
import { radius, space } from '../../theme/tokens';

import { useLoader } from './useLoader';
import { relative } from './format';

interface Props {
  cid: string;
  /** 连续页里的内嵌模式：不包 ScrollView，标题交给外层 section */
  inline?: boolean;
  refreshKey?: number;
}

/** 关系描述 / 标签为后端并行实现的可选回读字段；本地放宽类型，缺省为空。 */
type RelationWebWithRel = RelationWeb & {
  relationship?: { description?: string; tags?: string[] };
};

const BOX = 320;
const CENTER_SIZE = 72;
const NODE_SIZE = 52;
const SATELLITE_COUNT = 12;

export default function RelationsView({ cid, inline = false, refreshKey = 0 }: Props) {
  const { theme, type } = useTheme();
  const boot = useApp((s) => s.boot);
  const nameOf = useCallback(
    (id: string) => boot?.characters.find((c) => c.id === id)?.name || id,
    [boot],
  );
  const loader = useCallback((c: string) => getRelations(c), []);
  const { status, data, error, reload } = useLoader<RelationWeb>(cid, loader, refreshKey);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [box, setBox] = useState({ w: BOX, h: BOX });

  // 关系描述 / 标签：本地态随服务器回读同步，编辑保存后以 PUT 响应为准。
  const [relDesc, setRelDesc] = useState('');
  const [relTags, setRelTags] = useState<string[]>([]);
  const [editOpen, setEditOpen] = useState(false);
  const [draftDesc, setDraftDesc] = useState('');
  const [draftTags, setDraftTags] = useState('');
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    const web = data as RelationWebWithRel | null;
    setRelDesc(web?.relationship?.description ?? '');
    setRelTags(web?.relationship?.tags ?? []);
  }, [data]);

  const openEdit = () => {
    setDraftDesc(relDesc);
    setDraftTags(relTags.join('，'));
    setEditOpen(true);
  };

  const saveEdit = async () => {
    if (saving) return;
    setSaving(true);
    try {
      const tags = [...new Set(
        draftTags.split(/[,，、;；\s]+/).map((t) => t.trim()).filter(Boolean),
      )];
      const res = await updateRelationship(cid, { description: draftDesc.trim(), tags });
      setRelDesc(res.description ?? '');
      setRelTags(res.tags ?? []);
      setEditOpen(false);
      void reload();
    } catch (err) {
      Alert.alert('没保存上', err instanceof Error ? err.message : '再试一次');
    } finally {
      setSaving(false);
    }
  };

  // 选中一个人 → 浮层卡片（不再跳页、不再开抽屉）；再点一次收起。
  const toggleSelected = useCallback((id: string) => {
    setSelectedId((prev) => (prev === id ? null : id));
  }, []);

  const centerId = useMemo(() => {
    if (!data) return cid;
    return data.nodes.some((n) => n.id === cid) ? cid : data.nodes[0]?.id ?? cid;
  }, [data, cid]);

  const others = useMemo(() => (data?.nodes ?? []).filter((n) => n.id !== centerId), [data, centerId]);

  const edgeFor = useCallback(
    (nodeId: string): RelationEdgeView | undefined =>
      data?.edges.find(
        (e) =>
          (e.from === centerId && e.to === nodeId) || (e.to === centerId && e.from === nodeId),
      ),
    [data, centerId],
  );

  const cx = box.w / 2;
  const cy = box.h / 2;
  const radiusOrbit = Math.max(56, Math.min(cx, cy) - NODE_SIZE / 2 - 14);
  const innerRadius = radiusOrbit * 0.62;

  const onLayout = useCallback((event: LayoutChangeEvent) => {
    const { width, height } = event.nativeEvent.layout;
    setBox((prev) =>
      prev.w === (width || BOX) && prev.h === (height || BOX) ? prev : { w: width || BOX, h: height || BOX },
    );
  }, []);

  const positionOf = (index: number) => {
    // 两个人时呈斜上方双星拱卫（避免左右一条直线像哑铃），多人均匀环绕成星座。
    const angles =
      others.length === 2
        ? [-145, -35]
        : Array.from({ length: others.length }, (_, k) => -90 + (360 / Math.max(1, others.length)) * k);
    const rad = (angles[index % angles.length] * Math.PI) / 180;
    return { x: cx + radiusOrbit * Math.cos(rad), y: cy + radiusOrbit * Math.sin(rad) };
  };

  // 纯计算不依赖 hook：12 个内圈卫星刻度点（必须放在 early return 之前，保持每次渲染 hook 数量恒定）。
  const satellites = Array.from({ length: SATELLITE_COUNT }, (_, k) => {
    const angle = (360 / SATELLITE_COUNT) * k * (Math.PI / 180);
    return {
      x: cx + innerRadius * Math.cos(angle),
      y: cy + innerRadius * Math.sin(angle),
    };
  });

  if (status === 'loading') {
    return (
      <View style={styles.skeleton}>
        <Skeleton height={280} width="100%" />
        <Skeleton height={120} width="100%" />
      </View>
    );
  }

  if (status === 'error') {
    return <ErrorState message={error ?? '读取关系网时出错'} onRetry={reload} />;
  }

  const web = data;

  const selectedNode = web?.nodes.find((n) => n.id === selectedId) ?? null;
  const selectedEdge = selectedNode ? edgeFor(selectedNode.id) : undefined;

  return (
    <View>
      <View style={[styles.relWrap, inline ? styles.flushX : null, { backgroundColor: theme.surface, borderColor: theme.line }]}>
      {/* 你和她的关系：描述 + 标签，可编辑保存后回读 */}
      <Card style={styles.relCard}>
        <View style={styles.relHead}>
          <Text style={[type.body, { color: theme.text, fontWeight: '600' }]}>你和她的关系</Text>
          <Pressable onPress={openEdit} hitSlop={space.xs} accessibilityRole="button">
            <Ionicons name="create-outline" size={17} color={theme.text2} />
          </Pressable>
        </View>
        <Text style={[type.body, { color: relDesc ? theme.text : theme.textDim, marginTop: space.xs }]} numberOfLines={3}>
          {relDesc || '还没有一段关系描述，点右上角写一句'}
        </Text>
        {relTags.length > 0 ? (
          <View style={styles.tagRow}>
            {relTags.map((tag) => (
              <View key={tag} style={[styles.tagChip, { borderColor: theme.line, backgroundColor: theme.surfaceAlt }]}>
                <Text style={[type.meta, { color: theme.text2 }]}>{tag}</Text>
              </View>
            ))}
          </View>
        ) : null}
      </Card>

      <View style={styles.orbitWrap} onLayout={onLayout}>
        {/* 中心柔光晕圈：让中心星成为视觉焦点 */}
        <View
          style={[
            styles.centerHalo,
            {
              left: cx - (CENTER_SIZE + 30) / 2,
              top: cy - (CENTER_SIZE + 30) / 2,
              width: CENTER_SIZE + 30,
              height: CENTER_SIZE + 30,
              borderRadius: (CENTER_SIZE + 30) / 2,
              backgroundColor: theme.accentSoft,
            },
          ]}
        />

        {/* 双轨道细环：外层关系环 + 内层卫星环（柔青石墨细环，白底清晰可见） */}
        <View
          style={[
            styles.orbitRing,
            {
              left: cx - radiusOrbit,
              top: cy - radiusOrbit,
              width: radiusOrbit * 2,
              height: radiusOrbit * 2,
              borderColor: theme.accent,
            },
          ]}
        />
        <View
          style={[
            styles.orbitRing,
            {
              left: cx - innerRadius,
              top: cy - innerRadius,
              width: innerRadius * 2,
              height: innerRadius * 2,
              borderColor: theme.accent,
            },
          ]}
        />

        {/* 内层卫星刻度点 */}
        {satellites.map((s, k) => (
          <View
            key={`sat-${k}`}
            style={[
              styles.satellite,
              { left: s.x - 2.5, top: s.y - 2.5, backgroundColor: theme.accent },
            ]}
          />
        ))}

        {/* 亲密度连线：中心 → 四周 */}
        {others.map((node, i) => {
          const edge = edgeFor(node.id);
          const closeFraction = edge ? Math.min(1, Math.max(0, edge.close / 100)) : 0.15;
          const pos = positionOf(i);
          const dx = pos.x - cx;
          const dy = pos.y - cy;
          const len = Math.hypot(dx, dy);
          const angle = (Math.atan2(dy, dx) * 180) / Math.PI;
          return (
            <View
              key={`edge-${node.id}`}
              style={[
                styles.edge,
                {
                  left: cx,
                  top: cy,
                  width: len,
                  transform: [{ rotate: `${angle}deg` }],
                  height: 1.5 + closeFraction * 2.5,
                  opacity: 0.25 + closeFraction * 0.6,
                  backgroundColor: theme.brand,
                },
              ]}
            />
          );
        })}

        {/* 中心：她 */}
        <View style={[styles.centerNode, { left: cx - 50, top: cy - CENTER_SIZE / 2 }]}>
          <Avatar id={centerId} name={nameOf(centerId)} size={CENTER_SIZE} radius={CENTER_SIZE / 2} ring />
          <Text style={[type.meta, { color: theme.text2, marginTop: 5 }]}>{nameOf(centerId)}</Text>
        </View>

        {/* 四周：别人；节点大小 / 光环随亲密度缩放 */}
        {others.map((node, i) => {
          const pos = positionOf(i);
          const selected = selectedId === node.id;
          const edge = edgeFor(node.id);
          const closeFraction = edge ? Math.min(1, Math.max(0, edge.close / 100)) : 0.15;
          const nodeSize = Math.round(NODE_SIZE - 8 + closeFraction * 12);
          const haloSize = nodeSize + 12;
          return (
            <Pressable
              key={node.id}
              onPress={() => toggleSelected(node.id)}
              style={[
                styles.outerNode,
                {
                  left: pos.x - 50,
                  top: pos.y - 30,
                },
              ]}
            >
              <View
                style={[
                  styles.nodeHalo,
                  {
                    width: haloSize,
                    height: haloSize,
                    borderRadius: haloSize / 2,
                    backgroundColor: theme.accentSoft,
                    opacity: 0.55 + closeFraction * 0.4,
                  },
                ]}
              />
              <View
                style={[
                  styles.outerAvatar,
                  {
                    width: nodeSize,
                    height: nodeSize,
                    borderColor: selected ? theme.accent : theme.hair,
                    backgroundColor: theme.surface,
                  },
                ]}
              >
                <Avatar id={node.id} name={nameOf(node.id)} size={nodeSize - 12} radius={(nodeSize - 12) / 2} />
              </View>
              <Text numberOfLines={1} style={[type.meta, { color: theme.text2, marginTop: 4 }]}>
                {nameOf(node.id)}
              </Text>
            </Pressable>
          );
        })}
      </View>

      {others.length === 0 ? (
        <Text style={[type.meta, { color: theme.textDim, textAlign: 'center', paddingVertical: space.sm }]}>
          她身边的关系往来会沿着这条轨道长出来；此刻还没有其他角色留下往来记录
        </Text>
      ) : null}
      </View>

      {/* 选中浮层卡片：谁 · 什么关系 · 最近一次互动 */}
      {selectedNode ? (
        <Card style={inline ? { ...styles.detailCard, ...styles.flushX } : styles.detailCard}>
          <Text style={[type.body, { color: theme.text, fontWeight: '600' }]}>{nameOf(selectedNode.id)}</Text>
          {selectedEdge ? (
            <>
              <View style={styles.detailRow}>
                <Text style={[type.meta, { color: theme.textDim, width: 72 }]}>亲近</Text>
                <View style={[styles.track, { backgroundColor: theme.surfaceAlt }]}>
                  <View
                    style={[
                      styles.fill,
                      {
                        width: `${Math.min(100, Math.max(0, selectedEdge.close))}%`,
                        backgroundColor: theme.brand,
                      },
                    ]}
                  />
                </View>
                <Text style={[type.meta, { color: theme.textDim, width: 32, textAlign: 'right' }]}>
                  {selectedEdge.close}
                </Text>
              </View>
              <View style={styles.detailRow}>
                <Text style={[type.meta, { color: theme.textDim, width: 72 }]}>紧张</Text>
                <View style={[styles.track, { backgroundColor: theme.surfaceAlt }]}>
                  <View
                    style={[
                      styles.fill,
                      {
                        width: `${Math.min(100, Math.max(0, selectedEdge.tension))}%`,
                        backgroundColor: theme.danger,
                      },
                    ]}
                  />
                </View>
                <Text style={[type.meta, { color: theme.textDim, width: 32, textAlign: 'right' }]}>
                  {selectedEdge.tension}
                </Text>
              </View>
              <View style={styles.detailRow}>
                <Text style={[type.meta, { color: theme.textDim, width: 72 }]}>共同记忆</Text>
                <Text style={[type.body, { color: theme.text, flex: 1 }]}>
                  {`${selectedEdge.shared} 件`}
                </Text>
              </View>
              <Text style={[type.meta, { color: theme.textDim, marginTop: space.sm }]}>
                {`最近一次：${relative(selectedEdge.last_ts)}`}
              </Text>
              {selectedEdge.samples.length > 0 ? (
                <Text style={[type.body, { color: theme.text, marginTop: 2 }]} numberOfLines={2}>
                  {selectedEdge.samples[0].text}
                </Text>
              ) : null}
            </>
          ) : (
            <Text style={[type.meta, { color: theme.textDim, marginTop: space.xs }]}>
              还没有往来记录
            </Text>
          )}
        </Card>
      ) : (
        others.length > 0 ? (
          <Text style={[type.meta, { color: theme.textDim, textAlign: 'center', marginTop: space.sm }]}>
            点一圈头像，看她和这个人的往来
          </Text>
        ) : null
      )}

      <Modal visible={editOpen} animationType="fade" transparent onRequestClose={() => setEditOpen(false)}>
        <View style={[styles.modalBackdrop, { backgroundColor: theme.overlay }]}>
          <View style={[styles.modalCard, { backgroundColor: theme.surface, borderColor: theme.line }]}>
            <Text style={[type.body, { color: theme.text, fontWeight: '600' }]}>编辑关系</Text>
            <TextInput
              value={draftDesc}
              onChangeText={setDraftDesc}
              multiline
              placeholder="你们之间是什么关系"
              placeholderTextColor={theme.textDim}
              style={[styles.modalInput, { color: theme.text, backgroundColor: theme.surfaceAlt, borderColor: theme.line }]}
            />
            <TextInput
              value={draftTags}
              onChangeText={setDraftTags}
              placeholder="标签，用逗号分隔"
              placeholderTextColor={theme.textDim}
              style={[styles.modalInputSingle, { color: theme.text, backgroundColor: theme.surfaceAlt, borderColor: theme.line }]}
            />
            <View style={styles.modalActions}>
              <Pressable onPress={() => setEditOpen(false)} style={styles.modalBtn} accessibilityRole="button">
                <Text style={[type.meta, { color: theme.text2 }]}>取消</Text>
              </Pressable>
              <Pressable
                onPress={() => void saveEdit()}
                disabled={saving}
                style={[styles.modalBtn, { borderColor: theme.brand, backgroundColor: theme.accentSoft }]}
                accessibilityRole="button"
              >
                <Text style={[type.body, { color: theme.text, fontWeight: '600' }]}>{saving ? '保存中…' : '保存'}</Text>
              </Pressable>
            </View>
          </View>
        </View>
      </Modal>
    </View>
  );
}

const styles = StyleSheet.create({
  flushX: { marginHorizontal: 0 },
  skeleton: { padding: space.lg, gap: space.sm },
  relWrap: {
    marginHorizontal: space.lg,
    borderRadius: radius.card,
    borderWidth: StyleSheet.hairlineWidth,
    overflow: 'hidden',
  },
  orbitWrap: {
    width: '100%',
    height: BOX,
    position: 'relative',
    alignSelf: 'center',
  },
  edge: { position: 'absolute', height: 2, borderRadius: radius.pill, transformOrigin: 'left center' },
  orbitRing: { position: 'absolute', borderRadius: radius.pill, borderWidth: 1, opacity: 0.26 },
  centerHalo: { position: 'absolute', opacity: 0.55 },
  satellite: { position: 'absolute', width: 5, height: 5, borderRadius: radius.pill, opacity: 0.38 },
  centerNode: { position: 'absolute', width: 100, alignItems: 'center', justifyContent: 'center' },
  outerNode: {
    position: 'absolute',
    width: 100,
    alignItems: 'center',
  },
  nodeHalo: {
    position: 'absolute',
    top: '50%',
    left: '50%',
    transform: [{ translateX: '-50%' }, { translateY: '-50%' }],
  },
  outerAvatar: {
    width: NODE_SIZE,
    height: NODE_SIZE,
    borderRadius: radius.pill,
    borderWidth: 1,
    alignItems: 'center',
    justifyContent: 'center',
  },
  detailCard: {
    gap: space.sm,
    marginHorizontal: space.lg,
    borderRadius: radius.card,
    borderWidth: StyleSheet.hairlineWidth,
    padding: 16,
    marginTop: space.md,
  },
  detailRow: { flexDirection: 'row', alignItems: 'center', gap: space.sm },
  track: { flex: 1, height: 6, borderRadius: radius.pill, overflow: 'hidden' },
  fill: { height: '100%', borderRadius: radius.pill },
  relCard: {
    gap: space.xs,
    borderRadius: 0,
    borderWidth: 0,
    borderBottomWidth: StyleSheet.hairlineWidth,
    padding: 16,
    marginBottom: 0,
  },
  relHead: { flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between' },
  tagRow: { flexDirection: 'row', flexWrap: 'wrap', gap: space.sm, marginTop: space.sm },
  tagChip: { paddingHorizontal: space.sm, height: 24, borderRadius: radius.pill, borderWidth: StyleSheet.hairlineWidth },
  modalBackdrop: { flex: 1, alignItems: 'center', justifyContent: 'center', padding: space.xl },
  modalCard: { width: '100%', maxWidth: 360, borderRadius: radius.card, borderWidth: StyleSheet.hairlineWidth, padding: space.lg, gap: space.md },
  modalInput: { borderRadius: radius.input, borderWidth: StyleSheet.hairlineWidth, paddingHorizontal: 12, paddingVertical: 10, fontSize: 15, minHeight: 80, textAlignVertical: 'top' },
  modalInputSingle: { borderRadius: radius.input, borderWidth: StyleSheet.hairlineWidth, paddingHorizontal: 12, paddingVertical: 10, fontSize: 15 },
  modalActions: { flexDirection: 'row', justifyContent: 'flex-end', gap: space.md },
  modalBtn: { height: 40, paddingHorizontal: space.lg, borderRadius: radius.button, borderWidth: 1, alignItems: 'center', justifyContent: 'center' },
});
