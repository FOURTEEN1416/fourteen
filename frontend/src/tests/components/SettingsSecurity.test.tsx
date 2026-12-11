import { describe, it, expect } from 'vitest'
import { render, screen } from '@testing-library/react'
import SettingsSecurity from '../../pages/SettingsSecurity'

describe('SettingsSecurity', () => {
  it('说明内容安全模块已移除，不再渲染过滤器开关', () => {
    render(<SettingsSecurity />)
    expect(screen.getByText(/内容安全模块已移除/)).toBeInTheDocument()
    expect(screen.queryByLabelText('内容安全过滤器开关')).not.toBeInTheDocument()
  })
})
