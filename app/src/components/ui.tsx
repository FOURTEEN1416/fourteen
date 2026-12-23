/**
 * 共享 UI 原语（唯一来源）：所有 feature 必须用这里的组件保证视觉一致。
 *
 * 视觉口径（docs/app/2026-12-14-并行契约冻结.md §1）：
 *  - 纸白背景 + 白色整行 + 主题主色；列表直角（radius 0），卡片圆角 10；
 *  - 颜色 / 间距 / 字号一律来自 useTheme() 与 tokens，组件内不散落 hex；
 *  - 动效受 settings.reduce_motion 约束，降级为静态；
 *  - Avatar 仅做转发与字母兜底，真人图实现由并行的 Avatar.tsx 接管。
 */

import React, { useEffect, useRef } from 'react';
import {
  ActivityIndicator,
  Animated,
  Easing,
  Image,
  Pressable,
  RefreshControl,
  ScrollView,
  StyleSheet,
  Switch,
  Text,
  TextInput,
  View,
  type TextInputProps,
  type ViewStyle,
} from 'react-native';
import { Ionicons } from '@expo/vector-icons';
import { SafeAreaView, type Edge } from 'react-native-safe-area-context';

import { useTheme } from '../theme/ThemeProvider';
import { avatarColor, FONT_SCALE_CAP, radius, rowH, serifFamily, space, touch } from '../theme/tokens';
import { useApp } from '../store/appStore';
import {
  extractA11yLabel,
  FONT_SCALE_BODY,
  FONT_SCALE_TITLE,
  mergeA11yState,
  useSystemReduceMotion,
} from '../lib/a11y';
import { light as hapticLight } from '../lib/haptics';
import { Avatar as PhotoAvatar } from './Avatar';
import { PaperBackdrop } from './PaperBackdrop';

/** 动效开关：应用内「减少动效」或系统「减少动态效果」任一开启，动画降级为静态。 */
function useReduceMotion(): boolean {
  const appReduce = useApp((s) => s.settings.reduce_motion);
  const systemReduce = useSystemReduceMotion();
  return Boolean(appReduce) || systemReduce;
}

// ---------------------------------------------------------------------------
// Screen：纸白底 + 安全区 + 可滚动 / 固定两种形态，可选下拉刷新。
// 兼容旧签名：children / scroll / padded / style；新增 edges / refreshing / onRefresh。
// ---------------------------------------------------------------------------

export interface ScreenProps {
  children: React.ReactNode;
  /** 为 true 时内容进 ScrollView，否则固定布局。 */
  scroll?: boolean;
  /** 旧字段：是否加左右内边距（顶部安全区留白始终保留）。默认 true。 */
  padded?: boolean;
  style?: ViewStyle;
  /** 安全区适配边，默认只适配顶部。 */
  edges?: Edge[];
  /** 下拉刷新状态（onRefresh 提供时生效）。 */
  refreshing?: boolean;
  onRefresh?: () => void;
  /** 纸间纸纹底衬开关（默认开；登录页自带纸面层时传 false 避免叠两层）。 */
  paperBackdrop?: boolean;
  /** 底衬右上角是否叠水彩（根 Tab 页用）。 */
  watercolor?: boolean;
  /** 纸纹消皱罩（聊天页用：压淡皱褶，让气泡与纸面衔接更柔和）。 */
  paperCalm?: boolean;
}

export function Screen({
  children,
  scroll = false,
  padded = true,
  style,
  edges = ['top'],
  refreshing = false,
  onRefresh,
  paperBackdrop = true,
  watercolor = false,
  paperCalm = false,
}: ScreenProps) {
  const { theme } = useTheme();
  const inner: ViewStyle = padded
    ? { paddingHorizontal: space.xl, paddingTop: space.md }
    : {};

  return (
    <SafeAreaView
      style={[{ flex: 1, backgroundColor: theme.bg, overflow: 'hidden' }, style]}
      edges={edges}
    >
      {paperBackdrop ? (
        <PaperBackdrop watercolor={watercolor} calm={paperCalm} />
      ) : null}
      <View style={styles.column}>
        {scroll ? (
          <ScrollView
            contentContainerStyle={[inner, { paddingBottom: 142 }]}
            keyboardShouldPersistTaps="handled"
            showsVerticalScrollIndicator={false}
            refreshControl={
              onRefresh ? (
                <RefreshControl
                  refreshing={refreshing}
                  onRefresh={onRefresh}
                  colors={[theme.accent]}
                  tintColor={theme.accent}
                />
              ) : undefined
            }
          >
            {children}
          </ScrollView>
        ) : (
          <View style={[{ flex: 1 }, inner]}>{children}</View>
        )}
      </View>
    </SafeAreaView>
  );
}

// ---------------------------------------------------------------------------
// AppBar：44 高，标题 17/600 居中；左侧返回箭头，右侧 actions；
// subtitle 为「在线状态点 + 小字」；底部 0.5px 分隔线。
// 兼容旧签名：title / subtitle / right / onBack；新增 actions 作为 right 的别名。
// ---------------------------------------------------------------------------

export interface AppBarProps {
  title: string;
  /** 副标题小字，前面带一个在线状态点。 */
  subtitle?: string;
  /** 右侧动作区（旧字段）。 */
  right?: React.ReactNode;
  /** 右侧动作区（新字段，与 right 等价，二者都传时 right 优先）。 */
  actions?: React.ReactNode;
  onBack?: () => void;
  style?: ViewStyle;
}

export function AppBar({ title, subtitle, right, actions, onBack, style }: AppBarProps) {
  const { theme, type } = useTheme();
  const trailing = right ?? actions;

  return (
    <View
      style={[
        styles.appbar,
        { backgroundColor: 'transparent', borderBottomColor: theme.line },
        style,
      ]}
    >
      {onBack ? (
        <Pressable
          onPress={onBack}
          hitSlop={space.sm}
          style={styles.appbarSide}
          accessibilityRole="button"
          accessibilityLabel="返回"
        >
          <Ionicons name="chevron-back" size={25} color={theme.text} />
        </Pressable>
      ) : (
        <View style={styles.appbarSide} />
      )}

      <View style={styles.appbarTitleWrap}>
        <Text
          style={[type.nav, { color: theme.text, fontFamily: serifFamily, fontSize: 18, letterSpacing: 1.2 }]}
          numberOfLines={1}
          maxFontSizeMultiplier={FONT_SCALE_TITLE}
        >
          {title}
        </Text>
        {subtitle ? (
          <View style={styles.subtitleRow}>
            <View style={[styles.statusDot, { backgroundColor: theme.accent }]} />
            <Text
              style={[type.meta, { color: theme.text3, marginTop: 1 }]}
              numberOfLines={1}
            >
              {subtitle}
            </Text>
          </View>
        ) : null}
      </View>

      <View style={[styles.appbarSide, styles.appbarRight]}>{trailing}</View>
    </View>
  );
}

// ---------------------------------------------------------------------------
// IconButton：图标 + 可选文字的小按钮。旧签名保持不变。
// ---------------------------------------------------------------------------

export interface IconButtonProps {
  icon: React.ReactNode;
  onPress?: () => void;
  label?: string;
  tint?: string;
}

export function IconButton({ icon, onPress, label, tint }: IconButtonProps) {
  const { theme, type } = useTheme();
  return (
    <Pressable
      onPress={onPress}
      hitSlop={space.sm}
      accessibilityRole="button"
      style={({ pressed }) => [
        styles.iconButton,
        {
          backgroundColor: tint || theme.surfaceGlass,
          borderColor: theme.line,
          opacity: pressed ? 0.7 : 1,
        },
      ]}
    >
      {icon}
      {label ? (
        <Text style={[type.meta, { color: theme.text2, marginLeft: space.xs }]}>{label}</Text>
      ) : null}
    </Pressable>
  );
}

// ---------------------------------------------------------------------------
// Avatar：只做转发与字母兜底；真人图 / 在线角标的完整实现由 Avatar.tsx 并行接管。
// 旧签名保持不变：id / name / size / uri / online。
// ---------------------------------------------------------------------------

export interface AvatarProps {
  id: string;
  name: string;
  size?: number;
  uri?: string;
  online?: boolean;
}

export function Avatar({ id, name, size = 44, online = false }: AvatarProps) {
  // 1.3.0：头像统一走 PortraitAvatar 管线（自定义图 → 信息卡占位），不再回退真人脸。
  // 旧签名里的 `uri` 保留以兼容调用方，但不再作为头像来源（真人脸素材默认不出镜）。
  return <PhotoAvatar id={id} name={name} size={size} online={online} radius={Math.min(radius.avatar, size * 0.12)} />;
}

// ---------------------------------------------------------------------------
// Card：白色卡片，圆角 10，细边线；不带花哨阴影。
// 兼容旧签名：children / style / glow（glow 为历史字段，保留入参不再强化投影）。
// ---------------------------------------------------------------------------

export interface CardProps {
  children: React.ReactNode;
  style?: ViewStyle;
  glow?: boolean;
  /** 传入后整张卡片可点击，自动带按钮角色与可读标签。 */
  onPress?: () => void;
  disabled?: boolean;
  busy?: boolean;
}

export function Card({ children, style, onPress, disabled, busy }: CardProps) {
  const { theme } = useTheme();
  const cardStyle = [
    styles.card,
    { backgroundColor: theme.surface, borderColor: theme.line },
    style,
  ];

  if (!onPress) {
    return <View style={cardStyle}>{children}</View>;
  }

  return (
    <Pressable
      onPress={onPress}
      disabled={disabled}
      accessibilityRole="button"
      accessibilityLabel={extractA11yLabel(children)}
      accessibilityState={mergeA11yState({ disabled: Boolean(disabled), busy: Boolean(busy) })}
      style={cardStyle}
    >
      {children}
    </Pressable>
  );
}

// ---------------------------------------------------------------------------
// SectionLabel：分区标题 + 可选右侧动作。旧签名不变。
// ---------------------------------------------------------------------------

export interface SectionLabelProps {
  text: string;
  action?: React.ReactNode;
}

export function SectionLabel({ text, action }: SectionLabelProps) {
  const { theme, type } = useTheme();
  return (
    <View style={styles.sectionLabel}>
      <Text
        style={[type.eyebrow, { color: theme.text2, flex: 1 }]}
        accessibilityRole="header"
      >
        {text}
      </Text>
      {action}
    </View>
  );
}

// ---------------------------------------------------------------------------
// Chip：筛选 / 标签胶囊。旧签名不变：text / active / onPress。
// ---------------------------------------------------------------------------

export interface ChipProps {
  text: string;
  active?: boolean;
  onPress?: () => void;
}

export function Chip({ text, active = false, onPress }: ChipProps) {
  const { theme, type } = useTheme();
  return (
    <Pressable
      onPress={onPress}
      accessibilityRole="button"
      accessibilityLabel={text}
      accessibilityState={mergeA11yState({ selected: active })}
      style={[
        styles.chip,
        {
          backgroundColor: active ? theme.accentSoft : theme.surface,
          borderColor: active ? theme.accent : theme.line,
        },
      ]}
    >
      <Text
        style={[
          type.meta,
          { color: active ? theme.accent : theme.text2, fontWeight: active ? '600' : '400' },
        ]}
        maxFontSizeMultiplier={FONT_SCALE_CAP}
      >
        {text}
      </Text>
    </Pressable>
  );
}

// ---------------------------------------------------------------------------
// ListRow：会话 / 联系人行。60 / 72 可配高；左头像或图标；标题 16/400，
// 副标题 12.5 text3；右侧值 + 可选箭头；按下高亮 220ms；分隔线可缩进。
// 兼容旧签名：title / subtitle / avatar / right / onPress；
// 新增 icon / height / inset / chevron。
// ---------------------------------------------------------------------------

export interface ListRowProps {
  title: string;
  subtitle?: string;
  /** 左侧头像槽（旧字段）。 */
  avatar?: React.ReactNode;
  /** 左侧图标槽（新字段，与 avatar 二选一）。 */
  icon?: React.ReactNode;
  right?: React.ReactNode;
  onPress?: () => void;
  /** 行高，默认会话行 72；联系人行可用 60。 */
  height?: number;
  /** 分隔线是否从内容左侧起（缩进），默认 true。 */
  inset?: boolean;
  /** 右侧是否追加 chevron 箭头，默认 false。 */
  chevron?: boolean;
  /** 禁用态（读屏置灰，不响应点击）。 */
  disabled?: boolean;
  /** 忙碌态（防连点，读屏标记 busy）。 */
  busy?: boolean;
  /** 选中态（读屏标记 selected）。 */
  selected?: boolean;
  /** 自定义读屏标签，不传时取 title。 */
  accessibilityLabel?: string;
  style?: ViewStyle;
}

export function ListRow({
  title,
  subtitle,
  avatar,
  icon,
  right,
  onPress,
  height = rowH.conversation,
  inset = true,
  chevron = false,
  disabled = false,
  busy = false,
  selected = false,
  accessibilityLabel,
  style,
}: ListRowProps) {
  const { theme, type } = useTheme();
  const leading = avatar ?? icon;
  const leadingWidth = avatar ? 44 : icon ? 28 : 0;

  return (
    <Pressable
      onPress={onPress}
      disabled={disabled}
      accessibilityRole="button"
      accessibilityLabel={accessibilityLabel ?? title}
      accessibilityState={mergeA11yState({
        disabled: disabled,
        busy: busy,
        selected: selected,
      })}
      style={({ pressed }) => [
        styles.row,
        {
          minHeight: height,
          borderColor: theme.line,
          backgroundColor: pressed ? theme.surface2 : theme.surface,
        },
        style,
      ]}
    >
      {leading ? <View style={{ marginRight: space.md }}>{leading}</View> : null}

      <View style={{ flex: 1 }}>
        <Text
          style={[type.body, { color: theme.text }]}
          numberOfLines={1}
          maxFontSizeMultiplier={FONT_SCALE_CAP}
        >
          {title}
        </Text>
        {subtitle ? (
          <Text
            style={[type.meta, { color: theme.text3, marginTop: space.xs }]}
            numberOfLines={1}
            maxFontSizeMultiplier={FONT_SCALE_CAP}
          >
            {subtitle}
          </Text>
        ) : null}
      </View>

      {right}
      {chevron ? (
        <Ionicons
          name="chevron-forward"
          size={18}
          color={theme.text3}
          style={{ marginLeft: space.xs }}
        />
      ) : null}

      <Divider
        inset={inset}
        leadingInset={leading ? space.lg + leadingWidth + space.md : space.lg}
        style={styles.rowDivider}
      />
    </Pressable>
  );
}

// ---------------------------------------------------------------------------
// EmptyState：空态。图标 40、暖铜 20% 透明底；标题 16，说明 12.5；可选动作按钮。
// 文案一律由调用方传入，组件内不写死「暂无数据」。
// 兼容旧签名：title / hint / action；新增 description（hint 的别名）、icon。
// ---------------------------------------------------------------------------

export interface EmptyStateProps {
  title: string;
  /** 说明文案（旧字段）。 */
  hint?: string;
  /** 说明文案（新字段，与 hint 等价，二者都传时 hint 优先）。 */
  description?: string;
  action?: React.ReactNode;
  /** 40 见方的图标槽，暖铜 20% 透明底托。 */
  icon?: React.ReactNode;
}

export function EmptyState({ title, hint, description, action, icon }: EmptyStateProps) {
  const { theme, type } = useTheme();
  const desc = hint ?? description;

  return (
    <View style={styles.center}>
      {icon ? (
        <View style={[styles.emptyIcon, { marginBottom: space.lg }]}>
          <View
            style={[
              StyleSheet.absoluteFill,
              { backgroundColor: theme.her, opacity: 0.2, borderRadius: radius.card },
            ]}
          />
          {icon}
        </View>
      ) : null}
      <Text style={[type.body, { color: theme.text }]}>{title}</Text>
      {desc ? (
        <Text
          style={[
            type.meta,
            { color: theme.text3, marginTop: space.sm, textAlign: 'center', maxWidth: 250 },
          ]}
        >
          {desc}
        </Text>
      ) : null}
      {action ? <View style={{ marginTop: space.xl }}>{action}</View> : null}
    </View>
  );
}

// ---------------------------------------------------------------------------
// ErrorState：人话标题 + 说明 + accent 重试按钮。
// 兼容旧签名：message / onRetry（message 映射为标题）；新增 title / description / retryLabel。
// ---------------------------------------------------------------------------

export interface ErrorStateProps {
  /** 旧字段：错误标题（人话）。 */
  message?: string;
  title?: string;
  description?: string;
  onRetry?: () => void;
  retryLabel?: string;
}

export function ErrorState({ message, title, description, onRetry, retryLabel }: ErrorStateProps) {
  const { theme, type } = useTheme();
  const head = title ?? message;

  return (
    <View style={styles.center}>
      {head ? (
        <Text style={[type.body, { color: theme.text, textAlign: 'center' }]}>{head}</Text>
      ) : null}
      {description ? (
        <Text
          style={[type.meta, { color: theme.text3, marginTop: space.sm, textAlign: 'center', maxWidth: 250 }]}
        >
          {description}
        </Text>
      ) : null}
      {onRetry ? (
        <View style={{ marginTop: space.lg }}>
          <PrimaryButton label={retryLabel ?? '再试一次'} onPress={onRetry} />
        </View>
      ) : null}
    </View>
  );
}

// ---------------------------------------------------------------------------
// Loading：居中指示器 + 可选小字。旧签名不变：label。
// ---------------------------------------------------------------------------

export interface LoadingProps {
  label?: string;
}

export function Loading({ label }: LoadingProps) {
  const { theme, type } = useTheme();
  return (
    <View style={styles.center}>
      <ActivityIndicator color={theme.accent} />
      {label ? (
        <Text style={[type.meta, { color: theme.text2, marginTop: space.md }]}>{label}</Text>
      ) : null}
    </View>
  );
}

// ---------------------------------------------------------------------------
// Skeleton：Animated 呼吸占位，不引新包；减少动效时静态。旧签名不变：height / width。
// ---------------------------------------------------------------------------

export interface SkeletonProps {
  height?: number;
  width?: string | number;
  style?: ViewStyle;
}

export function Skeleton({ height = 16, width = '100%', style }: SkeletonProps) {
  const { theme } = useTheme();
  const reduceMotion = useReduceMotion();
  const pulse = useRef(new Animated.Value(0)).current;

  useEffect(() => {
    if (reduceMotion) return undefined;
    const loop = Animated.loop(
      Animated.sequence([
        Animated.timing(pulse, {
          toValue: 1,
          duration: 900,
          easing: Easing.out(Easing.quad),
          useNativeDriver: true,
        }),
        Animated.timing(pulse, {
          toValue: 0,
          duration: 900,
          easing: Easing.in(Easing.quad),
          useNativeDriver: true,
        }),
      ]),
    );
    loop.start();
    return () => loop.stop();
  }, [pulse, reduceMotion]);

  const opacity = reduceMotion
    ? 0.8
    : pulse.interpolate({ inputRange: [0, 1], outputRange: [0.45, 0.9] });

  return (
    <Animated.View
      style={[
        {
          height,
          width,
          backgroundColor: theme.surface2,
          borderRadius: radius.sm,
          marginVertical: space.xs,
          opacity,
        },
        style,
      ]}
    />
  );
}

// ---------------------------------------------------------------------------
// CausalCard：因果链卡片。旧签名不变：just / therefore / next / onOpen。
// ---------------------------------------------------------------------------

export interface CausalCardProps {
  just: string;
  therefore: string;
  next?: string;
  onOpen?: () => void;
}

export function CausalCard({ just, therefore, next, onOpen }: CausalCardProps) {
  const { theme, type } = useTheme();
  return (
    <Pressable onPress={onOpen} accessibilityRole="button">
      <Card style={{ padding: space.lg }}>
        <View style={styles.causalRow}>
          <View style={[styles.causalDot, { backgroundColor: theme.text3 }]} />
          <Text style={[type.meta, { color: theme.text3 }]}>刚刚</Text>
        </View>
        <Text style={[type.body, { color: theme.text, marginLeft: space.lg, marginBottom: space.md }]}>
          {just}
        </Text>
        <View style={styles.causalRow}>
          <View style={[styles.causalDot, { backgroundColor: theme.accent }]} />
          <Text style={[type.meta, { color: theme.text3 }]}>因此</Text>
        </View>
        <Text style={[type.body, { color: theme.text, marginLeft: space.lg, marginBottom: space.md }]}>
          {therefore}
        </Text>
        {next ? (
          <>
            <View style={styles.causalRow}>
              <View style={[styles.causalDot, { backgroundColor: theme.accent }]} />
              <Text style={[type.meta, { color: theme.text3 }]}>接下来</Text>
            </View>
            <Text style={[type.body, { color: theme.accent, marginLeft: space.lg }]}>{next}</Text>
          </>
        ) : null}
      </Card>
    </Pressable>
  );
}

// ---------------------------------------------------------------------------
// StatBar：标签 + 数值 + 进度条。旧签名不变：label / value / max / tone。
// ---------------------------------------------------------------------------

export interface StatBarProps {
  label: string;
  value: number;
  max?: number;
  tone?: 'brand' | 'accent';
}

export function StatBar({ label, value, max = 100, tone = 'brand' }: StatBarProps) {
  const { theme, type } = useTheme();
  const pct = Math.max(0, Math.min(1, value / max));
  const fill = tone === 'accent' ? theme.accent : theme.brand;

  return (
    <View style={{ gap: space.xs + 3 }}>
      <View style={styles.statLine}>
        <Text style={[type.meta, { color: theme.text2 }]}>{label}</Text>
        <Text style={[type.meta, { color: theme.text }]}>{value}</Text>
      </View>
      <View style={[styles.statTrack, { backgroundColor: theme.surface2 }]}>
        <View style={[styles.statFill, { width: `${pct * 100}%`, backgroundColor: fill }]} />
      </View>
    </View>
  );
}

// ---------------------------------------------------------------------------
// PrimaryButton：6 圆角、44 高、accent 底；禁用 40% 透明；按压 scale 0.98。
// 旧签名不变：label / onPress / disabled。
// ---------------------------------------------------------------------------

export interface PrimaryButtonProps {
  label: string;
  onPress: () => void;
  disabled?: boolean;
  /** 忙碌态：读屏标记 busy，防连点。 */
  busy?: boolean;
  style?: ViewStyle;
}

export function PrimaryButton({ label, onPress, disabled, busy, style }: PrimaryButtonProps) {
  const { theme, type } = useTheme();
  const reduceMotion = useReduceMotion();
  const off = Boolean(disabled) || Boolean(busy);
  const scale = useRef(new Animated.Value(1)).current;

  const pressIn = () => {
    if (reduceMotion || off) return;
    Animated.spring(scale, { toValue: 0.98, useNativeDriver: true, speed: 320, bounciness: 0 }).start();
  };
  const pressOut = () => {
    if (reduceMotion || off) return;
    Animated.spring(scale, { toValue: 1, useNativeDriver: true, speed: 320, bounciness: 0 }).start();
  };

  return (
    <Animated.View style={{ width: '100%', transform: [{ scale }] }}>
      <Pressable
        onPress={onPress}
        disabled={off}
        onPressIn={pressIn}
        onPressOut={pressOut}
        accessibilityRole="button"
        accessibilityLabel={label}
        accessibilityState={mergeA11yState({ disabled: off, busy: Boolean(busy) })}
        style={{ width: '100%', opacity: off ? 0.4 : 1 }}
      >
        <View
          style={[
            styles.btn,
            {
              backgroundColor: off ? theme.surface2 : theme.accentSoft,
              borderWidth: 1,
              borderColor: off ? theme.line : theme.accent,
            },
            style,
          ]}
        >
          <Text
            style={[type.body, { color: off ? theme.text3 : theme.text, fontWeight: '600' }]}
            maxFontSizeMultiplier={FONT_SCALE_CAP}
          >
            {label}
          </Text>
        </View>
      </Pressable>
    </Animated.View>
  );
}

// ---------------------------------------------------------------------------
// Divider：0.5px 分隔线；可缩进。
// ---------------------------------------------------------------------------

export interface DividerProps {
  /** 缩进模式：从内容左侧起线。 */
  inset?: boolean;
  /** inset 模式下的左缩进量，不传则用默认左右边距。 */
  leadingInset?: number;
  style?: ViewStyle;
}

export function Divider({ inset = false, leadingInset, style }: DividerProps) {
  const { theme } = useTheme();
  return (
    <View
      style={[
        styles.divider,
        {
          backgroundColor: theme.line,
          marginLeft: inset ? (leadingInset ?? space.lg) : 0,
        },
        style,
      ]}
    />
  );
}

// ---------------------------------------------------------------------------
// Toggle：主题化开关。track 开=accent / 关=line，thumb=近白；switch 角色 + 选中态 + 禁用态。
// 替代各页裸 RN Switch；旧签名保持兼容。
// ---------------------------------------------------------------------------

export interface ToggleProps {
  value: boolean;
  onChange: (value: boolean) => void;
  disabled?: boolean;
  /** 忙碌态：读屏标记 busy，防连点。 */
  busy?: boolean;
  /** 读屏标签（不传时用 label）。 */
  accessibilityLabel?: string;
  label?: string;
}

export function Toggle({ value, onChange, disabled, busy, accessibilityLabel, label }: ToggleProps) {
  const { theme } = useTheme();
  return (
    <Switch
      value={value}
      onValueChange={(next) => {
        void hapticLight();
        onChange(next);
      }}
      disabled={disabled}
      accessibilityRole="switch"
      accessibilityState={mergeA11yState({
        checked: value,
        disabled: Boolean(disabled),
        busy: Boolean(busy),
      })}
      accessibilityLabel={accessibilityLabel ?? label}
      trackColor={{ false: theme.line, true: theme.accent }}
      thumbColor={theme.switchThumb}
      ios_backgroundColor={theme.line}
    />
  );
}

// ---------------------------------------------------------------------------
// TextField：基础输入框。surface2 底 + 发丝边 + 8 圆角；字号上限防大字体裁切。
// 未包 KAV（页面自行处理键盘避让）；样式可被 style 覆盖。
// ---------------------------------------------------------------------------

export interface TextFieldProps {
  value?: string;
  onChangeText?: (text: string) => void;
  placeholder?: string;
  placeholderTextColor?: string;
  multiline?: boolean;
  editable?: boolean;
  secureTextEntry?: boolean;
  autoCorrect?: boolean;
  maxLength?: number;
  onSubmitEditing?: () => void;
  returnKeyType?: TextInputProps['returnKeyType'];
  keyboardType?: TextInputProps['keyboardType'];
  style?: ViewStyle;
  hint?: string;
  /** 读屏标签（用字段中文名，不只靠 placeholder）。 */
  accessibilityLabel?: string;
  /** 校验错误提示：出现时以 alert 角色 + 礼貌播报。 */
  error?: string;
}

export function TextField({
  value,
  onChangeText,
  placeholder,
  placeholderTextColor,
  multiline,
  editable,
  secureTextEntry,
  autoCorrect,
  maxLength,
  onSubmitEditing,
  returnKeyType,
  keyboardType,
  style,
  hint,
  accessibilityLabel,
  error,
}: TextFieldProps) {
  const { theme, type } = useTheme();
  return (
    <>
      <TextInput
        value={value}
        onChangeText={onChangeText}
        placeholder={placeholder}
        placeholderTextColor={placeholderTextColor ?? theme.text3}
        multiline={multiline}
        editable={editable}
        secureTextEntry={secureTextEntry}
        autoCorrect={autoCorrect}
        maxLength={maxLength}
        onSubmitEditing={onSubmitEditing}
        returnKeyType={returnKeyType}
        keyboardType={keyboardType}
        accessibilityLabel={accessibilityLabel ?? placeholder}
        accessibilityHint={hint}
        maxFontSizeMultiplier={FONT_SCALE_BODY}
        style={[
          styles.textField,
          { backgroundColor: theme.surface2, borderColor: theme.line, color: theme.text },
          style,
        ]}
      />
      {error ? (
        <Text
          style={[type.meta, { color: theme.danger, marginTop: space.xs }]}
          accessibilityRole="alert"
          accessibilityLiveRegion="polite"
        >
          {error}
        </Text>
      ) : null}
    </>
  );
}

// ---------------------------------------------------------------------------
// Badge：未读角标。11/600 白字，accent 底，最小 18 圆。
// ---------------------------------------------------------------------------

export interface BadgeProps {
  count?: number | string;
  /** 超过该值显示「max+」，默认 99。 */
  max?: number;
  /** 显式隐藏（count 为 0 / 空时同样不渲染）。 */
  hidden?: boolean;
  style?: ViewStyle;
}

export function Badge({ count, max = 99, hidden = false, style }: BadgeProps) {
  const { theme, type } = useTheme();
  if (hidden || count === undefined || count === null || count === '' || count === 0) return null;

  const numeric = typeof count === 'number' ? count : Number.parseInt(String(count), 10);
  const label = Number.isFinite(numeric) && numeric > max ? `${max}+` : String(count);

  return (
    <View
      style={[
        styles.badge,
        { backgroundColor: theme.danger },
        style,
      ]}
    >
      <Text style={[type.badge, { color: theme.onDanger, fontWeight: '600' }]}>
        {label}
      </Text>
    </View>
  );
}

// ---------------------------------------------------------------------------
// GroupAvatarStack：2–4 人叠层头像；占位交给 Avatar。
// ---------------------------------------------------------------------------

export interface StackMember {
  id: string;
  name: string;
  uri?: string;
}

export interface GroupAvatarStackProps {
  members: StackMember[];
  size?: number;
  /** 叠层重叠量，默认 size 的 25%。 */
  overlap?: number;
}

export function GroupAvatarStack({ members, size = 40, overlap }: GroupAvatarStackProps) {
  const { theme } = useTheme();
  const overlapPx = overlap ?? size * 0.25;
  const shown = members.slice(0, 4);

  return (
    <View style={styles.stackRow}>
      {shown.map((m, i) => (
        <View
          key={m.id}
          style={{
            marginLeft: i === 0 ? 0 : -overlapPx,
            borderWidth: 2,
            borderColor: theme.surface,
            borderRadius: radius.avatar,
            overflow: 'hidden',
          }}
        >
          <Avatar id={m.id} name={m.name} uri={m.uri} size={size} />
        </View>
      ))}
    </View>
  );
}

// ---------------------------------------------------------------------------
// 样式骨架：尺寸来自 tokens，不写死颜色。
// ---------------------------------------------------------------------------

const styles = StyleSheet.create({
  column: { flex: 1, width: '100%', maxWidth: 560, alignSelf: 'center' },

  appbar: {
    flexDirection: 'row',
    alignItems: 'center',
    height: rowH.nav,
    paddingHorizontal: space.sm,
    borderBottomWidth: StyleSheet.hairlineWidth,
    gap: space.xs,
  },
  appbarSide: { width: touch.min - space.sm, height: touch.min, alignItems: 'center', justifyContent: 'center' },
  appbarRight: { minWidth: touch.min - space.sm, alignItems: 'flex-end', justifyContent: 'center' },
  appbarTitleWrap: { flex: 1, alignItems: 'center', justifyContent: 'center' },
  subtitleRow: { flexDirection: 'row', alignItems: 'center', gap: space.xs, marginTop: 1 },
  statusDot: { width: 6, height: 6, borderRadius: radius.pill },

  iconButton: {
    flexDirection: 'row',
    alignItems: 'center',
    paddingHorizontal: space.sm + space.xs,
    height: 32,
    borderRadius: radius.button,
    borderWidth: StyleSheet.hairlineWidth,
  },

  card: {
    borderWidth: StyleSheet.hairlineWidth,
    borderRadius: radius.card,
    padding: space.lg,
  },

  sectionLabel: {
    flexDirection: 'row',
    alignItems: 'center',
    marginTop: space.xl,
    marginBottom: space.sm,
    paddingHorizontal: space.xl,
    gap: space.sm,
  },

  chip: {
    paddingHorizontal: space.md,
    height: 32,
    borderRadius: radius.button,
    borderWidth: StyleSheet.hairlineWidth,
    alignItems: 'center',
    justifyContent: 'center',
  },

  row: {
    flexDirection: 'row',
    alignItems: 'center',
    paddingHorizontal: space.lg,
    paddingVertical: space.md,
    borderRadius: radius.list,
  },
  rowDivider: { position: 'absolute', bottom: 0, left: 0, right: 0 },

  center: { flex: 1, alignItems: 'center', justifyContent: 'center', padding: space.xl },
  emptyIcon: {
    width: 40,
    height: 40,
    borderRadius: radius.card,
    alignItems: 'center',
    justifyContent: 'center',
  },

  causalRow: { flexDirection: 'row', alignItems: 'center', gap: space.sm, marginBottom: space.xs + 2 },
  causalDot: { width: 5, height: 5, borderRadius: radius.pill, marginLeft: 1 },

  statLine: { flexDirection: 'row', justifyContent: 'space-between' },
  statTrack: { height: 4, borderRadius: radius.sm, overflow: 'hidden' },
  statFill: { height: 4, borderRadius: radius.sm },

  btn: {
    height: touch.min,
    borderRadius: radius.button,
    alignItems: 'center',
    justifyContent: 'center',
    paddingHorizontal: space.xl,
  },

  textField: {
    minHeight: touch.min,
    borderRadius: radius.input,
    borderWidth: StyleSheet.hairlineWidth,
    paddingHorizontal: space.md,
    paddingVertical: 10,
    fontSize: 15,
  },

  divider: { height: StyleSheet.hairlineWidth },

  badge: {
    minWidth: 18,
    height: 18,
    paddingHorizontal: space.xs,
    borderRadius: radius.pill,
    alignItems: 'center',
    justifyContent: 'center',
  },

  stackRow: { flexDirection: 'row', alignItems: 'center' },
});
