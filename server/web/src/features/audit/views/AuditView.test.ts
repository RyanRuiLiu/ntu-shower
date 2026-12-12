import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import AuditView from './AuditView.vue'

const mocks = vi.hoisted(() => ({
  auditCalls: vi.fn(),
}))

vi.mock('@/api', () => ({ api: mocks }))

beforeEach(() => {
  localStorage.clear()
  vi.clearAllMocks()
  setActivePinia(createPinia())
  mocks.auditCalls.mockResolvedValue([
    {
      requested_at: '2026-11-30T00:00:00Z',
      actor_kind: 'user',
      method: 'GET',
      path: '/api/v1/doors',
    },
    {
      requested_at: '2026-11-30T00:00:01Z',
      actor_kind: 'user',
      method: 'GET',
      path: '/api/v1/devices',
    },
  ])
})

describe('审计表格键盘停靠点', () => {
  it('行组只有一个 Tab 停靠点，其余行 tabindex 为 -1', async () => {
    const wrapper = mount(AuditView)
    await flushPromises()

    const rows = wrapper.findAll('[data-row]')
    expect(rows).toHaveLength(2)
    expect(rows[0]?.attributes('tabindex')).toBe('0')
    expect(rows[1]?.attributes('tabindex')).toBe('-1')
  })
})
