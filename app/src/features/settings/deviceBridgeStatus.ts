/**
 * 设备桥（无障碍手机操控）状态文案模型（纯函数，可单测）。
 *
 * 三态：
 * - `unsupported`：安装包未包含设备桥（非 Android / 原生模块未注册），不假装可开启；
 * - `disabled`：桥可用但无障碍服务未开启，点击跳转系统无障碍设置；
 * - `enabled`：服务已开启。
 */

export type BridgeStatus = 'unsupported' | 'disabled' | 'enabled';

export interface BridgeStatusCopy {
  /** 行标题（三态一致）。 */
  title: string;
  /** 副标题 / 人话说明。 */
  hint: string;
  /** 主按钮文案；不可用时为空串表示不渲染按钮。 */
  action: string;
  /** 服务是否已开启（读屏态）。 */
  enabled: boolean;
}

/** 由「桥是否可用」与「服务是否开启」推导三态。 */
export function bridgeStatusModel(available: boolean, enabled: boolean): BridgeStatus {
  if (!available) return 'unsupported';
  return enabled ? 'enabled' : 'disabled';
}

/** 三态对应的人话文案与按钮。 */
export function bridgeStatusCopy(status: BridgeStatus): BridgeStatusCopy {
  switch (status) {
    case 'unsupported':
      return {
        title: '无障碍手机操控',
        hint: '当前安装包未包含设备桥，暂不支持自动点按与填字',
        action: '',
        enabled: false,
      };
    case 'disabled':
      return {
        title: '无障碍手机操控',
        hint: '开启后，角色经你确认可帮你点按、填字、操作 App',
        action: '去开启',
        enabled: false,
      };
    case 'enabled':
      return {
        title: '无障碍手机操控',
        hint: '服务已开启',
        action: '已开启',
        enabled: true,
      };
  }
}
