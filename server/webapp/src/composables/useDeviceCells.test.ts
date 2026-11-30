import { describe, expect, it } from 'vitest'
import { deviceLabel } from './useDeviceCells'

describe('设备显示名', () => {
  it('有名称用名称，缺名称回退设备 ID', () => {
    expect(deviceLabel({ device_id: 'dev-1', name: '一楼' })).toBe('一楼')
    expect(deviceLabel({ device_id: 'dev-1', name: '' })).toBe('dev-1')
    expect(deviceLabel({ device_id: 'dev-1' })).toBe('dev-1')
  })
})
