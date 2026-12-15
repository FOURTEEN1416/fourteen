/**
 * 世界页通用异步加载态：loading / error / ready 三态封装。
 * 视图只负责把数据交给渲染层，错误文案在这里统一收口。
 */

import { useCallback, useEffect, useState } from 'react';

import { ApiError } from '../../api/client';

export type LoadStatus = 'loading' | 'error' | 'ready';

export interface LoadState<T> {
  status: LoadStatus;
  data: T | null;
  error: string | null;
  reload: () => void;
}

function messageOf(err: unknown): string {
  if (err instanceof ApiError) {
    if (err.code === 'APP_OFFLINE') return '连不上服务器，稍后再试';
    return err.message || '读取世界时出错';
  }
  if (err instanceof Error) return err.message;
  return '读取世界时出错';
}

export function useLoader<T>(
  cid: string,
  loader: (cid: string) => Promise<T>,
  /** 外层下发的刷新令牌：父级下拉刷新时 +1，子区块跟着重拉一次 */
  refreshKey = 0,
): LoadState<T> {
  const [status, setStatus] = useState<LoadStatus>('loading');
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [nonce, setNonce] = useState(0);

  const reload = useCallback(() => {
    setNonce((n) => n + 1);
  }, []);

  useEffect(() => {
    let cancelled = false;
    setStatus('loading');
    setError(null);
    loader(cid)
      .then((result) => {
        if (cancelled) return;
        setData(result);
        setStatus('ready');
      })
      .catch((err: unknown) => {
        if (cancelled) return;
        setData(null);
        setError(messageOf(err));
        setStatus('error');
      });
    return () => {
      cancelled = true;
    };
  }, [cid, loader, nonce, refreshKey]);

  return { status, data, error, reload };
}
