/**
 * 发现页：微信式分组列表，只放「她的内容」这一类入口。
 *
 * 为什么要有这一页
 * ----------------
 * 「生活」原来占一个底部 Tab，只有一个人看她的日常，为它留一个 Tab 太重；
 * 而「她的日常」（朋友圈）本来就没有稳定入口。1.3.0 收成微信的做法：
 * 底部四格「消息 / 角色 / 发现 / 我」，她的生活与她的日常都从这里进。
 *
 * 结构纪律：
 * - 只做分组列表（图标 + 标题 + 一句副标题 + chevron），不做大卡片墙；
 * - 每行都指向真实栈路由（/discover/life、/discover/moments、/discover/replay），不写占位 toast；
 * - 「设置」不在这里：设置只挂在「我」页。
 */

import React from 'react';
import { ScrollView, StyleSheet, Text, View } from 'react-native';
import { Ionicons } from '@expo/vector-icons';

import { Divider, ListRow, Screen } from '../../components/ui';
import { useAppNavigate } from '../../navigation/appNavigate';
import { useApp } from '../../store/appStore';
import { useTheme } from '../../theme/ThemeProvider';
import { radius, space } from '../../theme/tokens';

interface Entry {
  key: string;
  title: string;
  subtitle: string;
  icon: keyof typeof Ionicons.glyphMap;
  path: string;
}

const GROUPS: Array<{ title: string; entries: Entry[] }> = [
  {
    title: '她的内容',
    entries: [
      {
        key: 'life',
        title: '她的生活',
        subtitle: '此刻在做什么、今天发生了什么、她身边有谁',
        icon: 'leaf-outline',
        path: '/discover/life',
      },
      {
        key: 'moments',
        title: '她的日常',
        subtitle: '她发的朋友圈，可以点赞、评论，也可以自己发一条',
        icon: 'images-outline',
        path: '/discover/moments',
      },
      {
        key: 'replay',
        title: '你们走过的时间',
        subtitle: '她这几天做过的事，一条一条按时间排着',
        icon: 'time-outline',
        path: '/discover/replay',
      },
    ],
  },
];

export default function DiscoverScreen() {
  const { theme, type } = useTheme();
  const go = useAppNavigate();
  const boot = useApp((s) => s.boot);

  const cid = boot?.active_character_id || boot?.characters?.[0]?.id || '';
  const her = boot?.characters.find((c) => c.id === cid)?.name ?? '她';

  return (
    <Screen padded={false}>
      <View style={styles.header}>
        <Text style={[type.h1, { color: theme.text }]}>发现</Text>
        <Text style={[type.meta, { color: theme.text3, marginTop: 2 }]}>
          {`${her}不在你身边的时候，日子也在往前走`}
        </Text>
      </View>

      <ScrollView
        contentContainerStyle={styles.body}
        showsVerticalScrollIndicator={false}
      >
        {GROUPS.map((group) => (
          <View key={group.title} style={styles.group}>
            <Text style={[styles.groupTitle, type.meta, { color: theme.text3 }]}>
              {group.title}
            </Text>
            <View
              style={[
                styles.card,
                { backgroundColor: theme.surface, borderColor: theme.line },
              ]}
            >
              {group.entries.map((entry, index) => (
                <View key={entry.key}>
                  {index > 0 ? <Divider inset /> : null}
                  <ListRow
                    title={entry.title}
                    subtitle={entry.subtitle}
                    chevron
                    onPress={() =>
                      go(entry.path, () => {
                        // 路由没接上时不留白屏：这是开发期兜底，不是产品文案
                        console.warn(`[discover] 路由未接通: ${entry.path}`);
                      })
                    }
                    icon={
                      <View
                        style={[
                          styles.iconTile,
                          { backgroundColor: theme.surface2, borderColor: theme.line },
                        ]}
                      >
                        <Ionicons name={entry.icon} size={17} color={theme.her} />
                      </View>
                    }
                  />
                </View>
              ))}
            </View>
          </View>
        ))}

        <Text style={[type.meta, styles.footer, { color: theme.text3 }]}>
          这里只有你们两个人的东西，不会对外可见
        </Text>
      </ScrollView>
    </Screen>
  );
}

const styles = StyleSheet.create({
  header: {
    paddingHorizontal: space.xl,
    paddingTop: space.lg,
    paddingBottom: space.md,
  },
  body: {
    paddingHorizontal: space.lg,
    paddingBottom: space.xxl ?? 40,
  },
  group: { marginBottom: space.lg },
  groupTitle: { marginBottom: space.sm, marginLeft: space.xs },
  card: {
    borderRadius: radius.card,
    borderWidth: StyleSheet.hairlineWidth,
    overflow: 'hidden',
  },
  iconTile: {
    width: 32,
    height: 32,
    borderRadius: 9,
    borderWidth: StyleSheet.hairlineWidth,
    alignItems: 'center',
    justifyContent: 'center',
  },
  footer: {
    textAlign: 'center',
    marginTop: space.lg,
  },
});