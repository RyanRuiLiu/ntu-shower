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
      actor_kind: 'session',
      actor: 'ryan',
      subject_type: 'user',
      subject_id: 'user-1',
      username: 'ryan',
      name: 'Ryan',
      client_ip: '203.0.113.10',
      method: 'GET',
      path: '/api/v1/doors',
    },
    {
      requested_at: '2026-11-30T00:00:01Z',
      actor_kind: 'token',
      actor: 'a71cc93d68d6',
      subject_type: null,
      subject_id: null,
      username: null,
      name: null,
      client_ip: '203.0.113.11',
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

describe('接口审计调用方展示与筛选', () => {
  it('显示主体姓名、用户名、主体类型与凭据方式，历史令牌行保留摘要', async () => {
    const wrapper = mount(AuditView)
    await flushPromises()

    const text = wrapper.text()
    expect(text).toContain('Ryan（ryan）')
    expect(text).toContain('用户')
    expect(text).toContain('会话')
    expect(text).toContain('203.0.113.10')
    expect(text).toContain('凭据摘要')
    expect(text).toContain('a71cc93d68d6')
  })

  it('主体类型与凭据方式筛选传给接口审计查询并重新取数', async () => {
    const wrapper = mount(AuditView)
    await flushPromises()

    await wrapper.get('select[aria-label="主体类型"]').setValue('user')
    await flushPromises()
    expect(mocks.auditCalls).toHaveBeenLastCalledWith(
      expect.objectContaining({ subject_type: 'user', actor_kind: undefined, limit: 50 }),
    )

    await wrapper.get('select[aria-label="凭据方式"]').setValue('token')
    await flushPromises()
    expect(mocks.auditCalls).toHaveBeenLastCalledWith(
      expect.objectContaining({ subject_type: 'user', actor_kind: 'token', limit: 50 }),
    )
  })
})
