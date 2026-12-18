/**
 * 消息页「+」菜单项配置：钉死两项映射与导航路径解析。
 *
 * 路由真值以 appNavigate.resolveRoute 为准：群聊 → CreateGroup，添加朋友 → CharacterNew。
 */

import { resolveRoute } from '../src/navigation/appNavigate';
import { buildPlusMenuItems, type PlusMenuItem } from '../src/features/messages/plusMenuConfig';

describe('消息页「+」菜单项配置', () => {
  it('两项齐全：发起群聊 / 添加朋友，顺序固定', () => {
    const items = buildPlusMenuItems({ group: true, createCharacter: true });
    expect(items.map((i) => i.key)).toEqual(['group', 'friend']);
    expect(items.map((i) => i.label)).toEqual(['发起群聊', '添加朋友']);
    expect(items.map((i) => i.icon)).toEqual(['chatbubbles-outline', 'person-add-outline']);
  });

  it('group 关：只留添加朋友', () => {
    expect(buildPlusMenuItems({ group: false, createCharacter: true }).map((i) => i.key)).toEqual(['friend']);
  });

  it('create_character 关：只留发起群聊', () => {
    expect(buildPlusMenuItems({ group: true, createCharacter: false }).map((i) => i.key)).toEqual(['group']);
  });

  it('两个开关都关：空菜单（顶栏「+」不显示）', () => {
    expect(buildPlusMenuItems({})).toEqual([]);
  });

  it('路径经适配器解析到真实注册路由', () => {
    const byKey = new Map<PlusMenuItem['key'], PlusMenuItem>(
      buildPlusMenuItems({ group: true, createCharacter: true }).map((i) => [i.key, i]),
    );
    expect(resolveRoute(byKey.get('group')!.route)?.name).toBe('CreateGroup');
    expect(resolveRoute(byKey.get('friend')!.route)?.name).toBe('CharacterNew');
  });
});
