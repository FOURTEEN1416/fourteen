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

describe('SettingsSecurity（酒馆模式开关）', () => {
  beforeEach(() => {
    mockRoleplayConfig.mockReset()
    mockSaveRoleplayConfig.mockReset()
    mockRoleplayConfig.mockResolvedValue({ data: { tavern_mode: true } })
  })

  it('读取当前状态并把开关渲染为开启', async () => {
    render(<SettingsSecurity />)
    const sw = await screen.findByRole('switch', { name: '酒馆模式开关' })
    await waitFor(() => expect(sw.getAttribute('aria-checked')).toBe('true'))
    expect(screen.getByText(/已开启/)).toBeInTheDocument()
  })

  it('点击后调用保存接口并翻转到关闭', async () => {
    mockSaveRoleplayConfig.mockResolvedValue({ data: { status: 'ok', tavern_mode: false } })
    render(<SettingsSecurity />)
    const sw = await screen.findByRole('switch', { name: '酒馆模式开关' })
    await waitFor(() => expect(sw.getAttribute('aria-checked')).toBe('true'))

    fireEvent.click(sw)

    await waitFor(() => expect(mockSaveRoleplayConfig).toHaveBeenCalledWith(false))
    await waitFor(() => expect(sw.getAttribute('aria-checked')).toBe('false'))
    expect(screen.getByText(/已关闭/)).toBeInTheDocument()
  })

  it('保存未生效时不翻转开关并提示', async () => {
    mockSaveRoleplayConfig.mockResolvedValue({ data: { status: 'error' } })
    render(<SettingsSecurity />)
    const sw = await screen.findByRole('switch', { name: '酒馆模式开关' })
    await waitFor(() => expect(sw.getAttribute('aria-checked')).toBe('true'))

    fireEvent.click(sw)

    await waitFor(() => expect(screen.getByText('保存未生效，设置保持不变')).toBeInTheDocument())
    expect(sw.getAttribute('aria-checked')).toBe('true')
  })
})
