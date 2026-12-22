/**
 * 设备感知上报体装配纯函数测试：开关关闭 / 采集失败对应字段为 null，成功结果原样带入。
 * 不触网、不调用原生模块；syncDeviceContextIfAllowed 的网络分支由实机覆盖。
 */

import { buildDevicePayload } from '../src/lib/deviceContextReporter';
import type {
  NativeBatteryResult,
  NativeLocationResult,
  NativeUsageResult,
} from '../src/lib/deviceContextNative';

const OK_BATTERY: NativeBatteryResult = {
  ok: true,
  level: 86,
  charging: true,
  temperature_c: 28.4,
};
const OK_LOCATION: NativeLocationResult = { ok: true, lat: 25.0, lon: 102.7, city: '昆明' };
const OK_USAGE: NativeUsageResult = {
  ok: true,
  window_minutes: 360,
  total_minutes: 95,
  top_apps: [{ package: 'com.x', label: '示例', minutes: 30, launches: 4 }],
};

describe('buildDevicePayload', () => {
  it('三项都授权且采集成功：字段全部带入，时间戳透传', () => {
    const payload = buildDevicePayload(
      'dev-1',
      { battery: true, location: true, usage: true },
      OK_BATTERY,
      OK_LOCATION,
      OK_USAGE,
      { ok: true, screen_on: true, network: 'wifi' },
      1700000000000,
    );
    expect(payload.device_id).toBe('dev-1');
    expect(payload.consent).toEqual({ battery: true, location: true, usage: true });
    expect(payload.battery).toEqual({ level: 86, charging: true, temperature_c: 28.4 });
    expect(payload.location).toEqual({ lat: 25.0, lon: 102.7, city: '昆明' });
    expect(payload.usage).toEqual({
      window_minutes: 360,
      total_minutes: 95,
      top_apps: [{ package: 'com.x', label: '示例', minutes: 30, launches: 4 }],
    });
    expect(payload.screen_on).toBe(true);
    expect(payload.network).toBe('wifi');
    expect(payload.collected_at).toBe(1700000000000);
  });

  it('开关关闭的项不上报：对应字段为 null', () => {
    const payload = buildDevicePayload(
      'dev-2',
      { battery: false, location: false, usage: false },
      OK_BATTERY,
      OK_LOCATION,
      OK_USAGE,
      null,
      1700000000000,
    );
    expect(payload.battery).toBeNull();
    expect(payload.location).toBeNull();
    expect(payload.usage).toBeNull();
    expect(payload.screen_on).toBeNull();
    expect(payload.network).toBeNull();
  });

  it('采集失败的项不伪造数值：字段为 null', () => {
    const payload = buildDevicePayload(
      'dev-3',
      { battery: true, location: true, usage: true },
      { ok: false, error: 'battery_failed' },
      { ok: false, error: 'location_permission_denied' },
      { ok: false, error: 'usage_access_denied' },
      { ok: false, error: 'native_call_failed' },
      1700000000000,
    );
    expect(payload.battery).toBeNull();
    expect(payload.location).toBeNull();
    expect(payload.usage).toBeNull();
    expect(payload.screen_on).toBeNull();
    expect(payload.network).toBeNull();
  });

  it('部分成功：成功项带入，失败项 null', () => {
    const payload = buildDevicePayload(
      'dev-4',
      { battery: true, location: false, usage: true },
      OK_BATTERY,
      OK_LOCATION,
      OK_USAGE,
      { ok: true, screen_on: false, network: 'mobile' },
      1700000000000,
    );
    expect(payload.battery?.level).toBe(86);
    expect(payload.location).toBeNull();
    expect(payload.usage?.total_minutes).toBe(95);
    expect(payload.screen_on).toBe(false);
    expect(payload.network).toBe('mobile');
  });
});
