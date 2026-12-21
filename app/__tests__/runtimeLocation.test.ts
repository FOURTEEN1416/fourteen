/**
 * 运行位置中文标注纯逻辑：runtime / engine / server_executable 三级兜底。
 * 不依赖 RN 运行时，jest 直跑。
 */

import { runtimeLocationLabel } from '../src/lib/runtimeLocation';

describe('runtimeLocationLabel', () => {
  it('runtime=server → 云端执行，runtime=client → 本机执行', () => {
    expect(runtimeLocationLabel({ runtime: 'server' })).toBe('云端执行');
    expect(runtimeLocationLabel({ runtime: 'client' })).toBe('本机执行');
  });

  it('大小写与空白归一化', () => {
    expect(runtimeLocationLabel({ runtime: ' SERVER ' })).toBe('云端执行');
    expect(runtimeLocationLabel({ runtime: 'CLIENT' })).toBe('本机执行');
  });

  it('缺省回退 engine：quickjs / hybrid / html 属本机执行，native 属云端执行', () => {
    expect(runtimeLocationLabel({ engine: 'quickjs' })).toBe('本机执行');
    expect(runtimeLocationLabel({ engine: 'hybrid' })).toBe('本机执行');
    expect(runtimeLocationLabel({ engine: 'html' })).toBe('本机执行');
    expect(runtimeLocationLabel({ engine: 'native' })).toBe('云端执行');
  });

  it('engine 未知时回退 server_executable 布尔', () => {
    expect(runtimeLocationLabel({ engine: 'wasm', server_executable: true })).toBe('云端执行');
    expect(runtimeLocationLabel({ engine: 'wasm', server_executable: false })).toBe('本机执行');
  });

  it('三个信号都缺省时返回 null，不编造位置', () => {
    expect(runtimeLocationLabel({})).toBeNull();
    expect(runtimeLocationLabel({ runtime: '', engine: '', server_executable: undefined })).toBeNull();
  });

  it('runtime 优先于 engine 与 server_executable', () => {
    expect(runtimeLocationLabel({ runtime: 'client', engine: 'native', server_executable: true })).toBe(
      '本机执行',
    );
    expect(runtimeLocationLabel({ runtime: 'server', engine: 'quickjs', server_executable: false })).toBe(
      '云端执行',
    );
  });
});
