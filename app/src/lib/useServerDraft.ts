/**
 * 服务端草稿 hook（P1-11）：跨设备草稿同步。
 *
 * 行为
 * ----
 * - 挂载时从 /sync/threads 读初值；
 * - 输入变更 debounce 1s 保存（queueThreadSync）；
 * - `clear()` 清空草稿并上行空串；
 * - 卸载时取消待上行定时器，避免泄漏。
 */

import { useCallback, useEffect, useRef, useState } from 'react';

import {
  clearThreadSyncTimer,
  fetchServerThreads,
  queueThreadSync,
} from './syncPrefs';

export interface ServerDraft {
  /** 当前草稿文本（本地态，输入即时生效） */
  draft: string;
  /** 写入草稿（即时更新本地 + debounce 上行） */
  setDraft: (next: string) => void;
  /** 清空草稿并上行 */
  clear: () => void;
  /** 远端初值是否已加载完成 */
  loaded: boolean;
}

export function useServerDraft(threadId: string): ServerDraft {
  const [draft, setDraftState] = useState('');
  const [loaded, setLoaded] = useState(false);
  const aliveRef = useRef(true);

  useEffect(() => {
    aliveRef.current = true;
    void fetchServerThreads()
      .then((rows) => {
        if (!aliveRef.current) return;
        const row = rows.find((r) => r.thread_id === threadId);
        setDraftState(row?.draft ?? '');
        setLoaded(true);
      })
      .catch(() => {
        if (aliveRef.current) setLoaded(true);
      });
    return () => {
      aliveRef.current = false;
      clearThreadSyncTimer(threadId);
    };
  }, [threadId]);

  const setDraft = useCallback(
    (next: string) => {
      setDraftState(next);
      queueThreadSync(threadId, { draft: next });
    },
    [threadId],
  );

  const clear = useCallback(() => {
    setDraftState('');
    queueThreadSync(threadId, { draft: '' });
  }, [threadId]);

  return { draft, setDraft, clear, loaded };
}
