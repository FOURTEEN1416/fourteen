/**
 * 运行位置中文标注（纯逻辑，可单测）。
 *
 * 口径对齐后端 agent_modules/manifest.py：
 * - runtime=server → 云端执行；runtime=client → 本机执行；
 * - 缺省回退 engine：quickjs / hybrid / html 属客户端（本机执行），native 属服务端（云端执行）；
 * - 再缺省 server_executable 布尔；三个信号都没有时返回 null（不渲染徽章，不编造位置）。
 * 页面只展示中文「云端执行 / 本机执行」，不暴露英文 runtime 字段。
 */

export type RuntimeLocation = '云端执行' | '本机执行';

export interface RuntimeLocationSource {
  runtime?: string;
  server_executable?: boolean;
  engine?: string;
}

const CLIENT_ENGINES: ReadonlySet<string> = new Set(['quickjs', 'hybrid', 'html']);

export function runtimeLocationLabel(source: RuntimeLocationSource): RuntimeLocation | null {
  const runtime = source.runtime?.trim().toLowerCase();
  if (runtime === 'server') return '云端执行';
  if (runtime === 'client') return '本机执行';

  const engine = source.engine?.trim().toLowerCase();
  if (engine) {
    if (CLIENT_ENGINES.has(engine)) return '本机执行';
    if (engine === 'native') return '云端执行';
  }

  if (typeof source.server_executable === 'boolean') {
    return source.server_executable ? '云端执行' : '本机执行';
  }

  return null;
}
