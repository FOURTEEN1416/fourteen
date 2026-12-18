/**
 * 消息页「+」弹层菜单项配置（纯函数，可单测，不依赖 React / RN）。
 *
 * 两项：
 *  - 发起群聊 → /group/new（CreateGroup）
 *  - 添加朋友 → /character/new（CharacterNew，角色创建页）
 *
 * 开关对齐 FeatureFlags：group 关则隐藏群聊项；create_character 关则隐藏添加朋友项。
 */

export type PlusMenuKey = 'group' | 'friend';

export interface PlusMenuItem {
  key: PlusMenuKey;
  label: string;
  icon: 'chatbubbles-outline' | 'person-add-outline';
  /** 经 appNavigate 适配器解析的路径 */
  route: string;
}

export interface PlusMenuFlags {
  group?: boolean;
  createCharacter?: boolean;
}

/** 按开关组装菜单项；顺序固定：先群聊，后添加朋友。 */
export function buildPlusMenuItems(flags: PlusMenuFlags): PlusMenuItem[] {
  const items: PlusMenuItem[] = [];
  if (flags.group) {
    items.push({
      key: 'group',
      label: '发起群聊',
      icon: 'chatbubbles-outline',
      route: '/group/new',
    });
  }
  if (flags.createCharacter) {
    items.push({
      key: 'friend',
      label: '添加朋友',
      icon: 'person-add-outline',
      route: '/character/new',
    });
  }
  return items;
}
