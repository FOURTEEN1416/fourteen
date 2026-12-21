import {
  analyzeDiagnostics,
  friendlyLogTime,
  isNoiseLog,
  type DiagnosticsSummary,
} from '../src/features/settings/diagnosticsModel';

const entry = (level: string, msg: string, time = '2026-12-21 22:15:25', module = 'app') => ({
  time,
  level,
  module,
  msg,
});

function userFacing(s: DiagnosticsSummary): string {
  return JSON.stringify({ headline: s.headline, issues: s.issues });
}

describe('diagnosticsModel', () => {
  it('默认过滤正常技术日志，仅开发者详情保留原始内容', () => {
    const logs = [
      entry('info', 'LLM缓存已启用, backend=redis, TTL=604800秒', '2026-12-21 22:10:00', 'cache.llm'),
      entry('info', 'HTTP Request: POST https://api.agnes-ai.cn/v1/chat', '2026-12-21 22:11:00', 'httpx'),
      entry('info', 'Tool registered: update_user_profile (permission: public)', '2026-12-21 22:12:00', 'tools'),
      entry('warning', '[wx][step=llm_done] msg_id=123 session=2@im.wechat reply_len=85', '2026-12-21 22:13:00', 'wechat'),
      entry('info', 'proactive LLM tick per-user: targets=8', '2026-12-21 22:14:00', 'proactive'),
      entry('warning', 'Production environment detected with default CORS - set API_CORS_ORIGINS to restrict origins', '2026-12-21 22:14:10', 'app_factory'),
      entry('warning', "部分组件健康检查未通过（不影响启动）: {'rag': {'indexed': False}}", '2026-12-21 22:14:20', 'run_api'),
      entry('warning', "Health check dict has False values: {'indexed': False}", '2026-12-21 22:14:30', 'health_check'),
    ];
    const summary = analyzeDiagnostics(logs, '22:15:00');
    expect(summary.tone).toBe('ok');
    expect(summary.headline).toBe('一切正常');
    expect(summary.issues).toEqual([]);
    expect(summary.occurrenceCount).toBe(0);
    expect(summary.developerEntries).toHaveLength(8);
    expect(summary.developerText).toContain('backend=redis');
    expect(summary.developerText).toContain('update_user_profile');
    expect(isNoiseLog(logs[0])).toBe(true);
    expect(isNoiseLog(logs[3])).toBe(true);
  });

  it('事实抽取失败翻译成人话并同类聚合（次数 + 最近时间）', () => {
    const logs = [
      entry('warning', 'LLM fact extraction failed: 事实抽取没有返回合法数组', '2026-12-21 22:14:01', 'memory'),
      entry('info', 'LLM缓存已启用, backend=redis, TTL=604800秒', '2026-12-21 22:14:30', 'cache.llm'),
      entry('warning', '事实抽取没有返回合法数组', '2026-12-21 22:15:25', 'memory'),
      entry('warning', 'Fact extraction failed: timeout session=2@im.wechat', '2026-12-21 22:15:35', 'memory'),
    ];
    const summary = analyzeDiagnostics(logs, '22:16:00');
    expect(summary.tone).toBe('notice');
    expect(summary.headline).toBe('有 3 条提醒');
    expect(summary.occurrenceCount).toBe(3);
    expect(summary.issues).toHaveLength(1);
    const issue = summary.issues[0];
    expect(issue.title).toBe('记忆整理偶尔没成功');
    expect(issue.detail).toContain('稍后自动重试');
    expect(issue.detail).toContain('不影响正常聊天');
    expect(issue.category).toBe('记忆与回忆');
    expect(issue.count).toBe(3);
    expect(issue.latestTime).toBe('12-21 22:15');
    expect(issue.retryable).toBe(false);
    const visible = userFacing(summary);
    for (const secret of ['LLM fact extraction', 'Fact extraction', 'session=', 'redis', 'TTL', 'timeout']) {
      expect(visible).not.toContain(secret);
    }
  });

  it('未知 error 归为需要处理，只给简洁类别与时间，不露原始技术信息', () => {
    const logs = [
      entry(
        'error',
        'HTTP Request failed https://api.agnes-ai.cn/v1/chat session=2@im.wechat msg_id=99 request_id=abc',
        '2026-12-21 22:15:25',
        'llm_provider.gateway',
      ),
    ];
    const summary = analyzeDiagnostics(logs, '22:16:00');
    expect(summary.tone).toBe('action');
    expect(summary.headline).toBe('需要处理');
    expect(summary.issues).toHaveLength(1);
    const issue = summary.issues[0];
    expect(issue.title).toBe('后台出现一条异常');
    expect(issue.category).toBe('聊天回复');
    expect(issue.tone).toBe('action');
    expect(issue.retryable).toBe(true);
    expect(issue.count).toBe(1);
    expect(issue.latestTime).toBe('12-21 22:15');
    const visible = userFacing(summary);
    for (const secret of ['agnes-ai', 'https://', 'session=', 'msg_id', 'request_id', 'llm_provider']) {
      expect(visible).not.toContain(secret);
    }
  });

  it('未知 warning 按类别聚合，同类合并计数且不升级为需要处理', () => {
    const logs = [
      entry('warning', 'voice tts timeout first', '2026-12-21 22:10:00', 'voice.tts'),
      entry('warning', 'voice tts timeout second', '2026-12-21 22:12:00', 'voice.tts'),
    ];
    const summary = analyzeDiagnostics(logs);
    expect(summary.tone).toBe('notice');
    expect(summary.headline).toBe('有 2 条提醒');
    expect(summary.issues).toHaveLength(1);
    expect(summary.issues[0].title).toBe('后台出现一条异常');
    expect(summary.issues[0].category).toBe('语音');
    expect(summary.issues[0].tone).toBe('notice');
    expect(summary.issues[0].count).toBe(2);
    expect(summary.issues[0].latestTime).toBe('12-21 22:12');
    expect(summary.issues[0].retryable).toBe(false);
  });

  it('无日志时返回友好空态与可复制的空摘要', () => {
    const summary = analyzeDiagnostics([], '22:16:00');
    expect(summary.tone).toBe('ok');
    expect(summary.headline).toBe('一切正常');
    expect(summary.issues).toEqual([]);
    expect(summary.developerEntries).toEqual([]);
    expect(summary.developerText).toContain('《唯一的你》运行状态诊断信息');
    expect(summary.developerText).toContain('【开发者日志】共 0 条');
  });

  it('旧接口把正文塞进 time 时不当作时间露给用户', () => {
    expect(friendlyLogTime('2026-12-21 22:15:25')).toBe('12-21 22:15');
    expect(friendlyLogTime('22:15:25')).toBe('22:15');
    expect(friendlyLogTime('LLM fact extraction failed: session=2')).toBe('');
    expect(friendlyLogTime('')).toBe('');
  });

  it('默认界面与复制文本分离：复制文本才含开发者日志', () => {
    const logs = [
      entry('error', 'Tool registered: update_user_profile failed', '2026-12-21 22:15:25', 'tools'),
      entry('warning', 'LLM fact extraction failed: 事实抽取没有返回合法数组', '2026-12-21 22:15:30', 'memory'),
    ];
    const summary = analyzeDiagnostics(logs, '22:16:00');
    expect(userFacing(summary)).not.toContain('update_user_profile');
    expect(summary.developerText).toContain('update_user_profile');
    expect(summary.developerText).toContain('LLM fact extraction failed');
    expect(summary.developerText).toContain('开发者日志');
  });
});