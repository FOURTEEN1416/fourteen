import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen } from '../utils/test-utils'
import WeChatPage from '../../pages/WeChatPage'

// ── Shared mock fns (hoisted so vi.mock factories can reference them) ──
const { mockUseWechatStatus, mockUseUnifiedCharacters } = vi.hoisted(() => ({
  mockUseWechatStatus: vi.fn(),
  mockUseUnifiedCharacters: vi.fn(),
}))

vi.mock('../../hooks/useQueries', () => ({
  useWechatStatus: mockUseWechatStatus,
  useUnifiedCharacters: mockUseUnifiedCharacters,
  queryKeys: {
    wechat: { status: ['wechat', 'status'] },
    characters: { all: ['characters'], detail: (id: string) => ['characters', id] },
  },
}))

vi.mock('../../api/system', () => ({
  wechatQrCode: vi.fn(() => Promise.resolve({ data: {} })),
  wechatConnectionStatus: vi.fn(() => Promise.resolve({ data: {} })),
  wechatConnect: vi.fn(() => Promise.resolve()),
  wechatReconnect: vi.fn(() => Promise.resolve()),
  wechatDisconnect: vi.fn(() => Promise.resolve()),
}))

vi.mock('../../store/authStore', () => ({
  getAccessToken: () => null,
}))

// ── Default mock status ──
const defaultStatus = {
  connected: false,
  uptime_seconds: 0,
  reconnect_attempts: 0,
  messages_today: 0,
  last_activity: null,
  qr_code: null,
}

function renderPage() {
  return render(<WeChatPage />)
}

describe('WeChatPage', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    localStorage.clear()
    mockUseWechatStatus.mockReturnValue({
      data: defaultStatus,
      isLoading: false,
      isError: false,
    })
    mockUseUnifiedCharacters.mockReturnValue({
      data: { characters: [] },
      isLoading: false,
    })
  })

  // ── 1. Header render ──
  it('renders header "微信接入" and "扫码连接" button', () => {
    renderPage()
    expect(screen.getByText('微信接入')).toBeDefined()
    const connectBtn = screen.getByRole('button', { name: '扫码连接' })
    expect(connectBtn).toBeDefined()
  })

  // ── 2. Loading state in LiveStatusBanner ──
  it('shows loading state in LiveStatusBanner when isLoading=true', () => {
    mockUseWechatStatus.mockReturnValue({
      data: undefined,
      isLoading: true,
      isError: false,
    })
    const { container } = renderPage()
    expect(container.querySelector('.animate-pulse')).toBeDefined()
  })

  // ── 3. Error state in LiveStatusBanner ──
  it('shows error state in LiveStatusBanner when isError=true', () => {
    mockUseWechatStatus.mockReturnValue({
      data: undefined,
      isLoading: false,
      isError: true,
    })
    renderPage()
    expect(screen.getByText('无法获取微信连接状态')).toBeDefined()
    expect(screen.getByText('后端可能未运行')).toBeDefined()
  })

  // ── 4. Connected status ──
  it('shows connected status (green dot, "已连接") when status.connected=true', () => {
    mockUseWechatStatus.mockReturnValue({
      data: { ...defaultStatus, connected: true },
      isLoading: false,
      isError: false,
    })
    renderPage()
    expect(screen.getByText('我的微信 已连接')).toBeDefined()
    expect(screen.getByText('我的微信 已连接').closest('.glass-card')).toBeDefined()
  })

  // ── 5. V2-2（2026-10-29）：绑定账号 + 当前聊天角色可见 ──
  it('shows the bound bot account id', () => {
    mockUseWechatStatus.mockReturnValue({
      data: { ...defaultStatus, connected: true, bot_id: 'bot-abc123' },
      isLoading: false,
      isError: false,
    })
    renderPage()
    expect(screen.getByText(/绑定账号：bot-abc123/)).toBeDefined()
  })

  it('shows 未绑定 when the channel reports no bot id', () => {
    renderPage()
    expect(screen.getByText(/绑定账号：未绑定/)).toBeDefined()
  })

  it('shows the active character as the current chat companion', () => {
    mockUseUnifiedCharacters.mockReturnValue({
      data: { characters: [{ id: 'c1', name: '林挽夏', is_active: true }] },
      isLoading: false,
    })
    renderPage()
    expect(screen.getByText('当前聊天角色：')).toBeDefined()
    expect(screen.getByText('林挽夏')).toBeDefined()
  })

  it('prompts to pick a role when none is active', () => {
    mockUseUnifiedCharacters.mockReturnValue({
      data: { characters: [{ id: 'c2', name: '凌白', is_active: false }] },
      isLoading: false,
    })
    renderPage()
    expect(screen.getByText(/尚未选择，去选择角色/)).toBeDefined()
  })
})

// ── NEW-4（2026-10-29）：扫码弹窗状态机——错误支路可达 + 成功接力提示 ──
import { afterEach } from 'vitest'
import { fireEvent, act } from '@testing-library/react'
import { wechatQrCode, wechatConnectionStatus, wechatConnect, wechatReconnect } from '../../api/system'

describe('WeChatPage 扫码弹窗状态机（NEW-4）', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    localStorage.clear()
    vi.useFakeTimers()
    mockUseWechatStatus.mockReturnValue({
      data: defaultStatus,
      isLoading: false,
      isError: false,
    })
    mockUseUnifiedCharacters.mockReturnValue({
      data: { characters: [] },
      isLoading: false,
    })
  })

  afterEach(() => {
    vi.useRealTimers()
  })

  it('connect 成功但二维码连续拉取失败 ≥3 次 → 进入错误态并提供重试（旧实现 error 分支死代码）', async () => {
    // 2026-11-22：connect 失败改为立即错误态（triggerConnection 内直接置 error），
    // qr 失败 bail 路径改由「connect 成功 + qr 连续失败」驱动——原测试把 connect
    // mock 成 reject，与新行为冲突；mock 实现泄漏（clearAllMocks 不重置实现）
    // 还会污染后续两条用例，故三条用例各自显式设定 wechatConnect 的行为。
    vi.mocked(wechatConnect).mockResolvedValue(undefined as never)
    vi.mocked(wechatQrCode).mockRejectedValue(new Error('network down'))

    renderPage()
    fireEvent.click(screen.getByText('立即扫码连接'))

    // 启动延迟 1.5s 后进入取码轮询（2s 间隔）：第 3 次失败即置错误态
    await act(async () => { await vi.advanceTimersByTimeAsync(1600 + 2000 * 3) })

    expect(screen.getByText('二维码获取失败，请检查网络后重试')).toBeDefined()
    expect(screen.getByText('重试')).toBeDefined()
  })

  it('connect 触发失败（无 response）→ 弹窗立即置错误态，不再展示扫不上的二维码', async () => {
    vi.mocked(wechatConnect).mockRejectedValue(new Error('connect failed'))
    vi.mocked(wechatQrCode).mockResolvedValue({ data: { qr_image: 'data:image/png;base64,AAA', is_expired: false } } as never)

    renderPage()
    fireEvent.click(screen.getByText('立即扫码连接'))

    await act(async () => { await vi.advanceTimersByTimeAsync(100) })

    // connect 失败 → 直接错误态（不等 1.5s 后的 qr 轮询），用户不扫无效码
    expect(screen.getByText('发起扫码连接失败，请检查网络后重试')).toBeDefined()
    expect(screen.getByText('重试')).toBeDefined()
    expect(screen.queryByText('请用微信扫描二维码')).toBeNull()
  })

  it('等待扫码期间后端报 is_expired → 自动切「二维码已过期」', async () => {
    vi.mocked(wechatConnect).mockResolvedValue(undefined as never)
    vi.mocked(wechatQrCode).mockResolvedValue({ data: { qr_image: 'data:image/png;base64,AAA', is_expired: false } } as never)
    // 连接轮询返回 waiting_qr + 过期
    vi.mocked(wechatConnectionStatus).mockResolvedValue({ data: { connected: false, status: 'waiting_qr', is_expired: true } } as never)

    renderPage()
    fireEvent.click(screen.getByText('立即扫码连接'))
    await act(async () => { await vi.advanceTimersByTimeAsync(1600 + 2000 * 2) })

    expect(screen.getByText('二维码已过期')).toBeDefined()
    // 过期态提供重取入口
    expect(screen.getByText('重新获取')).toBeDefined()
  })

  it('连接成功态展示首日接力提示（V2-4③）', async () => {
    vi.mocked(wechatConnect).mockResolvedValue(undefined as never)
    vi.mocked(wechatQrCode).mockResolvedValue({ data: { qr_image: 'data:image/png;base64,AAA', is_expired: false } } as never)
    vi.mocked(wechatConnectionStatus).mockResolvedValue({ data: { connected: true, status: 'connected' } } as never)

    renderPage()
    fireEvent.click(screen.getByText('立即扫码连接'))
    await act(async () => { await vi.advanceTimersByTimeAsync(1600 + 2000 * 2) })

    expect(screen.getByText('连接成功')).toBeDefined()
    expect(screen.getByText(/发第一条消息/)).toBeDefined()
  })
})

// ── 2026-11-21 死会话治理：needs_reauth 终态前端消费 ──
describe('WeChatPage needs_reauth 终态（2026-11-21）', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    localStorage.clear()
    mockUseUnifiedCharacters.mockReturnValue({
      data: { characters: [] },
      isLoading: false,
    })
  })

  it('登录态失效时显性提示并提供重新扫码入口', () => {
    mockUseWechatStatus.mockReturnValue({
      data: {
        ...defaultStatus,
        connected: false,
        status: 'needs_reauth',
        auth_state: 'needs_reauth',
        needs_reauth: true,
      },
      isLoading: false,
      isError: false,
    })
    renderPage()

    expect(screen.getByText('我的微信 登录态失效')).toBeDefined()
    expect(screen.getByTestId('needs-reauth-banner')).toBeDefined()
    expect(screen.getAllByText(/微信登录态已失效/).length).toBeGreaterThan(0)

    fireEvent.click(screen.getByTestId('reauth-btn'))
    expect(screen.getByText('扫码连接微信')).toBeDefined()
  })
})

// ── M9（2026-11-22）：连接触发失败（429 等）必须显式 toast，不许静默吞 ──
import { useErrorStore } from '../../store/errorStore'

describe('WeChatPage 连接触发失败显式提示（M9）', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    localStorage.clear()
    vi.useFakeTimers()
    useErrorStore.setState({ toasts: [] })
    mockUseWechatStatus.mockReturnValue({
      data: defaultStatus,
      isLoading: false,
      isError: false,
    })
    mockUseUnifiedCharacters.mockReturnValue({
      data: { characters: [] },
      isLoading: false,
    })
  })

  afterEach(() => {
    vi.useRealTimers()
    useErrorStore.setState({ toasts: [] })
  })

  it('429（通道槽位被上次超时残留占用）时自动 reconnect，不再卡死', async () => {
    vi.mocked(wechatConnect).mockRejectedValueOnce({
      response: { status: 429, data: { detail: '用户 30 通道已满（一人最多 1 条）' } },
    })

    renderPage()
    fireEvent.click(screen.getByText('立即扫码连接'))
    await act(async () => { await Promise.resolve() })

    expect(vi.mocked(wechatReconnect)).toHaveBeenCalledTimes(1)
    const toasts = useErrorStore.getState().toasts
    expect(toasts.some((t) => t.type === 'error')).toBe(false)
  })

  it('429 自动 reconnect 期间显示重置提示，完成后立即取码（不被 15s 看门狗误杀）', async () => {
    vi.mocked(wechatConnect).mockRejectedValueOnce({
      response: { status: 429, data: { detail: '用户 30 通道已满（一人最多 1 条）' } },
    })
    let release: () => void = () => {}
    vi.mocked(wechatReconnect).mockImplementationOnce(
      () => new Promise<void>((resolve) => { release = resolve }) as never,
    )

    renderPage()
    fireEvent.click(screen.getByText('立即扫码连接'))
    // 连接 429 → 进入 reconnect（微任务链需要多拍才落定）
    await act(async () => {
      await Promise.resolve()
      await Promise.resolve()
      await Promise.resolve()
    })

    // 让位最长 40s：期间必须显示真实进度，且 15s 看门狗不得判死
    expect(screen.getByText('正在释放旧通道并重新连接…')).toBeDefined()
    await act(async () => { vi.advanceTimersByTime(20000) })
    expect(screen.queryByText('二维码获取失败，请检查网络后重试')).toBeNull()

    await act(async () => {
      release()
      await Promise.resolve()
      await Promise.resolve()
    })
    await act(async () => { vi.advanceTimersByTime(2100) })
    expect(vi.mocked(wechatQrCode)).toHaveBeenCalled()
  })

  it('429 且 reconnect 也失败时展示错误提示', async () => {
    vi.mocked(wechatConnect).mockRejectedValueOnce({
      response: { status: 429, data: { detail: '用户 30 通道已满（一人最多 1 条）' } },
    })
    vi.mocked(wechatReconnect).mockRejectedValueOnce(new Error('still busy'))

    renderPage()
    fireEvent.click(screen.getByText('立即扫码连接'))
    await act(async () => { await Promise.resolve() })

    const toasts = useErrorStore.getState().toasts
    expect(
      toasts.some((t) => t.type === 'error' && t.message.includes('通道已满')),
    ).toBe(true)
  })

  it('无 response 的网络错误也有兜底提示（修复前静默吞掉一切异常）', async () => {
    vi.mocked(wechatConnect).mockRejectedValueOnce(new Error('connect failed'))

    renderPage()
    fireEvent.click(screen.getByText('立即扫码连接'))
    await act(async () => { await Promise.resolve() })

    const toasts = useErrorStore.getState().toasts
    expect(
      toasts.some((t) => t.type === 'error' && t.message.includes('发起扫码连接失败')),
    ).toBe(true)
  })
})
