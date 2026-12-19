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
      auth_method: 'session',
      credential_hash: '000000000001',
      subject_type: 'user',
      subject_id: 'user-1',
      client_id: 'ntu-shower-test',
      username: 'ryan',
      name: 'Ryan',
      client_ip: '203.0.113.10',
      user_agent: 'vitest',
      method: 'GET',
      path: '/api/v1/doors',
      query: 'limit=1',
      status_code: 200,
      duration_ms: 12,
      problem_type: 'rate_limited',
      detail: 'detail-text',
      request_body: '{"request":true}',
      response_body: '{"ok":true}',
      request_id: 'req-1',
      trace_id: 'trace-1',
    },
    {
      requested_at: '2026-11-30T00:00:01Z',
      auth_method: 'bearer',
      credential_hash: '000000000002',
      subject_type: null,
      subject_id: null,
      client_id: 'flash-app',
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
  it('原始展示主体类型、认证方式与 OAuth 客户端，不做中文映射', async () => {
    const wrapper = mount(AuditView)
    await flushPromises()

    const text = wrapper.text()
    expect(text).toContain('Ryan')
    expect(text).toContain('(ryan)')
    expect(text).toContain('user')
    expect(text).toContain('session')
    expect(text).toContain('ntu-shower-test')
    expect(text).toContain('203.0.113.10')
    expect(text).toContain('bearer')
    expect(text).toContain('flash-app')
    expect(text).not.toContain('用户')
    expect(text).not.toContain('会话')
    expect(text).not.toContain('令牌')
    expect(text).not.toContain('凭据摘要')

    const subjectOptions = wrapper
      .get('select[aria-label="主体类型"]')
      .findAll('option')
      .map((option) => option.text())
    expect(subjectOptions).toEqual(['全部 subject_type', 'user', 'application'])
    const methodOptions = wrapper
      .get('select[aria-label="认证方式"]')
      .findAll('option')
      .map((option) => option.text())
    expect(methodOptions).toEqual([
      '全部 auth_method',
      'session',
      'bearer',
      'device_enrollment',
      'authorization_code',
      'logout_token',
      'none',
    ])
  })

  it('详情面板按固定语义顺序展示字段，不受响应字段顺序影响', async () => {
    const wrapper = mount(AuditView)
    await flushPromises()

    await wrapper.findAll('[data-row]')[0]?.trigger('click')
    await flushPromises()

    const keys = wrapper.findAll('.detail-card .k').map((item) => item.text())
    expect(keys).toEqual([
      'requested_at',
      'request_id',
      'trace_id',
      'subject_type',
      'subject_id',
      'client_id',
      'username',
      'name',
      'auth_method',
      'credential_hash',
      'client_ip',
      'user_agent',
      'method',
      'path',
      'query',
      'status_code',
      'duration_ms',
      'problem_type',
      'detail',
      'request_body',
      'response_body',
    ])
    expect(wrapper.findAll('.detail-card .v').map((item) => item.text())).toContain('000000000001')

    await wrapper.findAll('[data-row]')[1]?.trigger('click')
    await flushPromises()
    expect(wrapper.findAll('.detail-card .v').map((item) => item.text())).toContain('000000000002')
  })

  it('主体、认证方式与客户端筛选传给接口审计查询并重新取数', async () => {
    const wrapper = mount(AuditView)
    await flushPromises()

    await wrapper.get('select[aria-label="主体类型"]').setValue('user')
    await flushPromises()
    expect(mocks.auditCalls).toHaveBeenLastCalledWith(
      expect.objectContaining({
        subject_type: 'user',
        subject_id: undefined,
        auth_method: undefined,
        client_id: undefined,
        limit: 50,
      }),
    )

    await wrapper.get('select[aria-label="认证方式"]').setValue('bearer')
    await flushPromises()
    expect(mocks.auditCalls).toHaveBeenLastCalledWith(
      expect.objectContaining({ subject_type: 'user', auth_method: 'bearer', limit: 50 }),
    )

    const subjectInput = wrapper.get('input[aria-label="主体标识"]')
    await subjectInput.setValue('user-1')
    await subjectInput.trigger('change')
    await flushPromises()
    expect(mocks.auditCalls).toHaveBeenLastCalledWith(
      expect.objectContaining({
        subject_type: 'user',
        subject_id: 'user-1',
        auth_method: 'bearer',
        limit: 50,
      }),
    )

    const clientInput = wrapper.get('input[aria-label="客户端标识"]')
    await clientInput.setValue('flash-app')
    await clientInput.trigger('change')
    await flushPromises()
    expect(mocks.auditCalls).toHaveBeenLastCalledWith(
      expect.objectContaining({
        subject_type: 'user',
        subject_id: 'user-1',
        auth_method: 'bearer',
        client_id: 'flash-app',
        limit: 50,
      }),
    )
  })
})
