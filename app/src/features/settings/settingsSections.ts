/**
 * 设置首页信息架构（纯结构，可单测）。
 *
 * 分组与条目只描述「标题 / 副标题 / 图标 / 路由 / 绑定的开关」，
 * 具体渲染与 store 绑定留在 `index.tsx`。这样可在不触达 RN 运行时的前提下校验：
 * - 路由唯一、无死入口；
 * - 不出现已下线功能与受限字样；
 * - 保留「收藏」与「运行状态」入口；
 * - 未成年人守护开关语义不变（默认关，仅单一保护开关）。
 */

/** 绑定到本地 settings 的开关键。 */
export type SettingToggleKey = 'roleplay_mode' | 'notifications_enabled' | 'reduce_motion';

export interface SettingEntry {
  /** 稳定唯一键。 */
  key: string;
  /** Ionicons 名（渲染层再校验为 glyphMap）。 */
  icon: string;
  title: string;
  subtitle: string;
  /** 跳转路由；开关条目可省略。 */
  route?: string;
  /** 绑定的开关；入口条目可省略。 */
  toggle?: SettingToggleKey;
}

export interface SettingSection {
  id: string;
  title: string;
  entries: SettingEntry[];
}

/** 构建设置首页分组。顺序即页面从上到下的展示顺序。 */
export function buildSettingsSections(): SettingSection[] {
  return [
    {
      id: 'account',
      title: '账号与安全',
      entries: [
        {
          key: 'account-overview',
          icon: 'person-circle-outline',
          title: '账号总览',
          subtitle: '账号资料、协议、导出与设备',
          route: '/settings/account',
        },
        {
          key: 'account-password',
          icon: 'key-outline',
          title: '修改密码',
          subtitle: '定期更换，保障账号安全',
          route: '/settings/account/password',
        },
        {
          key: 'account-lock',
          icon: 'lock-closed-outline',
          title: '应用锁',
          subtitle: '指纹、人脸或 6 位 PIN 解锁',
          route: '/settings/app-lock',
        },
        {
          key: 'account-consent',
          icon: 'document-text-outline',
          title: '协议与同意',
          subtitle: '同意状态、版本与撤回操作',
          route: '/settings/account/consent',
        },
        {
          key: 'account-export',
          icon: 'download-outline',
          title: '数据导出',
          subtitle: '导出清单与聊天记录',
          route: '/settings/account/export',
        },
        {
          key: 'account-devices',
          icon: 'hardware-chip-outline',
          title: '已登录设备',
          subtitle: '查看并远程退出其他设备',
          route: '/settings/account/devices',
        },
      ],
    },
    {
      id: 'model-voice',
      title: '模型与语音',
      entries: [
        {
          key: 'model-ai',
          icon: 'sparkles-outline',
          title: '模型设置',
          subtitle: '供应商、模型与自定义密钥',
          route: '/settings/ai',
        },
        {
          key: 'model-voice',
          icon: 'mic-outline',
          title: '语音供应商',
          subtitle: '引擎、音色与地址',
          route: '/settings/voice-ai',
        },
      ],
    },
    {
      id: 'device-edge',
      title: '设备与端侧',
      entries: [
        {
          key: 'device-sense',
          icon: 'phone-portrait-outline',
          title: '手机状态',
          subtitle: '电量、位置城市与应用使用摘要',
          route: '/settings/device-sense',
        },
        {
          key: 'device-engine',
          icon: 'hardware-chip-outline',
          title: '端侧引擎',
          subtitle: '本地执行重任务，可审批或取消',
          route: '/settings/dsh-engine',
        },
      ],
    },
    {
      id: 'companion-safe',
      title: '陪伴与安全',
      entries: [
        {
          key: 'guardian-mode',
          icon: 'shield-checkmark-outline',
          title: '未成年人守护模式',
          subtitle: '默认关闭；开启后切换为未成年人守护对话',
          toggle: 'roleplay_mode',
        },
        {
          key: 'notify-enabled',
          icon: 'notifications-outline',
          title: '新消息提醒',
          subtitle: '她在想你的时候会提醒你',
          toggle: 'notifications_enabled',
        },
        {
          key: 'notify-center',
          icon: 'chatbubbles-outline',
          title: '通知中心',
          subtitle: '公告、免打扰与角标设置',
          route: '/notices',
        },
        {
          key: 'reduce-motion',
          icon: 'contrast-outline',
          title: '减少动效',
          subtitle: '关闭动画与转圈，保留静态界面',
          toggle: 'reduce_motion',
        },
      ],
    },
    {
      id: 'content-favorites',
      title: '内容与收藏',
      entries: [
        {
          key: 'content-plugins',
          icon: 'apps-outline',
          title: '插件与能力',
          subtitle: '天气、搜索、提醒等能力',
          route: '/settings/plugins',
        },
        {
          key: 'content-memories',
          icon: 'bookmark-outline',
          title: '记忆库',
          subtitle: '她记得的事实与经历',
          route: '/settings/memories',
        },
        {
          key: 'content-knowledge',
          icon: 'book-outline',
          title: '知识库',
          subtitle: '入库资料，回答时会引用',
          route: '/settings/knowledge',
        },
        {
          key: 'content-favorites',
          icon: 'star-outline',
          title: '收藏的消息',
          subtitle: '你收藏过的消息',
          route: '/favorites',
        },
      ],
    },
    {
      id: 'runtime-about',
      title: '运行与关于',
      entries: [
        {
          key: 'runtime-status',
          icon: 'stats-chart-outline',
          title: '运行状态',
          subtitle: '服务状态与异常提醒',
          route: '/settings/diagnostics',
        },
        {
          key: 'runtime-feedback',
          icon: 'chatbox-ellipses-outline',
          title: '意见反馈',
          subtitle: '问题报错与建议想法',
          route: '/settings/feedback',
        },
        {
          key: 'runtime-about',
          icon: 'information-circle-outline',
          title: '关于',
          subtitle: '版本与构建信息',
          route: '/settings/about',
        },
      ],
    },
  ];
}
