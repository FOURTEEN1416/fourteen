import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen, fireEvent, waitFor } from '@testing-library/react'
import SettingsSecurity from '../../pages/SettingsSecurity'

const { mockRoleplayConfig, mockSaveRoleplayConfig } = vi.hoisted(() => ({
  mockRoleplayConfig: vi.fn(),
  mockSaveRoleplayConfig: vi.fn(),
}))

vi.mock('../../api/system', () => ({
  roleplayConfig: (...args: unknown[]) => mockRoleplayConfig(...args),
  saveRoleplayConfig: (...args: unknown[]) => mockSaveRoleplayConfig(...args),
}))

describe('SettingsSecurity（未成年人守护模式开关）', () => {
  beforeEach(() => {
    mockRoleplayConfig.mockReset()
    mockSaveRoleplayConfig.mockReset()
    mockRoleplayConfig.mockResolvedValue({ data: { mode: 'unguarded' } })
  })

  it('默认完整真人沉浸，开关渲染为关闭', async () => {
    render(<SettingsSecurity />)
    const sw = await screen.findByRole('switch', { name: '未成年人守护模式开关' })
    await waitFor(() => expect(sw.getAttribute('aria-checked')).toBe('false'))
    expect(screen.getByText(/完整真人沉浸/)).toBeInTheDocument()
  })

  it('已开启守护时开关渲染为开启', async () => {
    mockRoleplayConfig.mockResolvedValue({ data: { mode: 'guard' } })
    render(<SettingsSecurity />)
    const sw = await screen.findByRole('switch', { name: '未成年人守护模式开关' })
    await waitFor(() => expect(sw.getAttribute('aria-checked')).toBe('true'))
    expect(screen.getByText(/已开启（守护模式）/)).toBeInTheDocument()
  })

  it('点击后调用保存接口并翻转到守护模式', async () => {
    mockSaveRoleplayConfig.mockResolvedValue({ data: { status: 'ok', mode: 'guard' } })
    render(<SettingsSecurity />)
    const sw = await screen.findByRole('switch', { name: '未成年人守护模式开关' })
    await waitFor(() => expect(sw.getAttribute('aria-checked')).toBe('false'))

    fireEvent.click(sw)

    await waitFor(() => expect(mockSaveRoleplayConfig).toHaveBeenCalledWith(true))
    await waitFor(() => expect(sw.getAttribute('aria-checked')).toBe('true'))
    expect(screen.getByText(/已开启（守护模式）/)).toBeInTheDocument()
  })

  it('保存未生效时不翻转开关并提示', async () => {
    mockSaveRoleplayConfig.mockResolvedValue({ data: { status: 'error' } })
    render(<SettingsSecurity />)
    const sw = await screen.findByRole('switch', { name: '未成年人守护模式开关' })
    await waitFor(() => expect(sw.getAttribute('aria-checked')).toBe('false'))

    fireEvent.click(sw)

    await waitFor(() => expect(screen.getByText('保存未生效，设置保持不变')).toBeInTheDocument())
    expect(sw.getAttribute('aria-checked')).toBe('false')
  })
})
