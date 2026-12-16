/**
 * 发现（微信式 × 纸间皮肤）：纸纹底 + 纸面分组行。
 *
 * 第一组是「朋友圈」（她的日常），第二组是她的生活 / 你们走过的时间。
 * 每行 56 高：淡彩方形图标 + 标题 + 右箭头；组间 8px 纸隙；结构与分布照搬微信，材质换纸间：
 * 图标底色改纸间三淡彩（陶土 / 苔绿 / 青石墨），不出现深色实心块。
 */

import React from 'react';
import { Pressable, ScrollView, StyleSheet, Text, View } from 'react-native';
import { Ionicons } from '@expo/vector-icons';

import { Screen } from '../../components/ui';
import { useAppNavigate } from '../../navigation/appNavigate';
import { useApp } from '../../store/appStore';
import { useTheme } from '../../theme/ThemeProvider';
import { cover, serifFamily, space } from '../../theme/tokens';

interface Entry {
  key: string;
  title: string;
  icon: keyof typeof Ionicons.glyphMap;
  /** 图标方块淡彩底 */
  fill: string;
  /** 图标线条色 */
  ink: string;
  path: string;
}

const GROUPS: Entry[][] = [
  [
    {
      key: 'moments',
      title: '朋友圈',
      icon: 'images-outline',
      fill: cover.clayFill,
      ink: cover.clayInk,
      path: '/discover/moments',
    },
  ],
  [
    {
      key: 'life',
      title: '她的生活',
      icon: 'leaf-outline',
      fill: cover.mossFill,
      ink: cover.mossInk,
      path: '/discover/life',
    },
    {
      key: 'replay',
      title: '你们走过的时间',
      icon: 'time-outline',
      fill: cover.indigoFill,
      ink: cover.indigoInk,
      path: '/discover/replay',
    },
  ],
];

export default function DiscoverScreen() {
  const { theme, type } = useTheme();
  const go = useAppNavigate();
  const boot = useApp((s) => s.boot);
  const her = boot?.characters?.find((c) => c.id === (boot.active_character_id || boot.characters?.[0]?.id))?.name ?? '她';

  return (
    <Screen padded={false} watercolor>
      <View style={styles.header}>
        <View style={styles.headerSide} />
        <Text
          style={[type.nav, styles.headerTitle, { color: theme.text, fontFamily: serifFamily, fontSize: 19, letterSpacing: 3 }]}
        >
          发现
        </Text>
        <View style={styles.headerSide} />
      </View>

      <ScrollView contentContainerStyle={styles.body} showsVerticalScrollIndicator={false}>
        {GROUPS.map((group, gi) => (
          <View
            key={gi}
            style={[
              styles.group,
              { backgroundColor: theme.surface, borderColor: theme.line },
            ]}
          >
            {group.map((entry, i) => (
              <Pressable
                key={entry.key}
                onPress={() =>
                  go(entry.path, () => {
                    console.warn(`[discover] 路由未接通: ${entry.path}`);
                  })
                }
                accessibilityRole="button"
                style={({ pressed }) => [
                  styles.row,
                  { backgroundColor: pressed ? theme.line : 'transparent' },
                ]}
              >
                <View
                  style={[
                    styles.iconTile,
                    { backgroundColor: entry.fill, borderColor: theme.line },
                  ]}
                >
                  <Ionicons name={entry.icon} size={17} color={entry.ink} />
                </View>
                <Text style={[type.body, styles.title, { color: theme.text }]} numberOfLines={1}>
                  {entry.title}
                </Text>
                <Ionicons name="chevron-forward" size={16} color={theme.text3} />
                {i < group.length - 1 ? (
                  <View style={[styles.rowDivider, { backgroundColor: theme.line }]} />
                ) : null}
              </Pressable>
            ))}
          </View>
        ))}

        <Text style={[type.meta, styles.footer, { color: theme.text3 }]}>
          {`这里只有你和${her}的东西，不会对外可见`}
        </Text>
      </ScrollView>
    </Screen>
  );
}

const styles = StyleSheet.create({
  header: {
    height: 46,
    paddingHorizontal: space.sm,
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
  },
  headerSide: { width: 44, height: 44 },
  headerTitle: { flex: 1, textAlign: 'center' },
  body: { paddingBottom: 40 },
  group: {
    width: '100%',
    marginBottom: 8,
    borderTopWidth: StyleSheet.hairlineWidth,
    borderBottomWidth: StyleSheet.hairlineWidth,
  },
  row: {
    height: 56,
    paddingHorizontal: space.lg,
    flexDirection: 'row',
    alignItems: 'center',
    gap: 12,
    position: 'relative',
  },
  iconTile: {
    width: 28,
    height: 28,
    borderRadius: 6,
    borderWidth: StyleSheet.hairlineWidth,
    alignItems: 'center',
    justifyContent: 'center',
  },
  title: { flex: 1, fontSize: 17, fontWeight: '600', fontFamily: serifFamily, letterSpacing: 0.4 },
  rowDivider: {
    position: 'absolute',
    left: 56,
    right: 0,
    bottom: 0,
    height: StyleSheet.hairlineWidth,
  },
  footer: {
    textAlign: 'center',
    marginTop: 20,
    paddingHorizontal: 24,
    lineHeight: 18,
  },
});