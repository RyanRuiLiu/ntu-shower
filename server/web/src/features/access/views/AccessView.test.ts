import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { useDevicesStore } from '@/stores/devices'
import { useSessionStore } from '@/stores/session'
import { useToastStore } from '@/stores/toast'
import AccessView from './AccessView.vue'

const mocks = vi.hoisted(() => ({
  permissionCatalog: vi.fn(),
  searchDirectoryUsers: vi.fn(),
  roles: vi.fn(),
  createRole: vi.fn(),
  updateRole: vi.fn(),
  deleteRole: vi.fn(),
  members: vi.fn(),
  createMember: vi.fn(),
  updateMember: vi.fn(),
  deleteMember: vi.fn(),
}))

vi.mock('@/api', () => ({ api: mocks }))

const CATALOG = [
  {
    key: 'device:read',
    resource_type: 'device',
    action: 'read',
    label: '查看设备档案与状态',
  },
  {
    key: 'water:read',
    resource_type: 'water',
    action: 'read',
    label: '查看水控数据',
  },
  {
    key: 'access:read',
    resource_type: 'access',
    action: 'read',
    label: '查看成员与权限',
  },
]

const ROLES = [
  {
    id: 1,
    name: 'admin',
    description: '项目管理员',
    is_system: true,
    permissions: CATALOG.map((item) => item.key),
  },
  { id: 2, name: '值班员', description: '水控查看', is_system: false, permissions: ['water:read'] },
]

const MEMBERS = [
  {
    id: 10,
    subject_type: 'user' as const,
    subject_id: 'user-uuid-1',
    username: 'ops-user',
    name: '运维用户',
    role_ids: [2],
    roles: ['值班员'],
    all_devices: true,
    device_ids: [],
  },
]

let wrapper: VueWrapper | null = null

function setup(permissions = ['access:read', 'access:write']) {
  const pinia = createPinia()
  setActivePinia(pinia)
  const session = useSessionStore()
  session.active = true
  session.subject = 'current-subject'
  session.subjectType = 'user'
  session.permissions = permissions
  session.deviceScope = { all_devices: true, device_ids: [] }
  const devices = useDevicesStore()
  devices.devices = [
    { device_id: 'dev-a1', name: '一楼', online: true, retired: false, actions: [] },
    { device_id: 'dev-b2', name: '二楼', online: false, retired: false, actions: [] },
  ]
  return pinia
}

async function render(permissions?: string[]) {
  const pinia = setup(permissions)
  wrapper = mount(AccessView, { global: { plugins: [pinia] } })
  await flushPromises()
  return wrapper
}

function buttonByText(view: VueWrapper, text: string) {
  return view.findAll('button').find((button) => button.text() === text)
}

function formById(view: VueWrapper, selector: string) {
  return view.findAll('form').find((form) => form.find(selector).exists())
}

beforeEach(() => {
  localStorage.clear()
  vi.clearAllMocks()
  mocks.permissionCatalog.mockResolvedValue(CATALOG)
  mocks.roles.mockResolvedValue(ROLES)
  mocks.members.mockResolvedValue(MEMBERS)
  mocks.createRole.mockResolvedValue({
    id: 3,
    name: '新角色',
    description: '',
    is_system: false,
    permissions: [],
  })
  mocks.updateRole.mockResolvedValue(ROLES[0])
  mocks.deleteRole.mockResolvedValue(undefined)
  mocks.createMember.mockResolvedValue(MEMBERS[0])
  mocks.updateMember.mockResolvedValue(MEMBERS[0])
  mocks.deleteMember.mockResolvedValue(undefined)
  mocks.searchDirectoryUsers.mockResolvedValue([
    { id: 'user-uuid-2', username: 'new-user', name: '新用户' },
  ])
})

afterEach(() => {
  wrapper?.unmount()
  wrapper = null
})

describe('成员与权限页面', () => {
  it('只读身份展示成员与角色，查看详情不渲染维护操作', async () => {
    const view = await render(['access:read'])

    expect(view.text()).toContain('项目成员')
    expect(view.text()).toContain('ops-user')
    expect(view.text()).toContain('全部设备')
    expect(view.text()).toContain('值班员')
    expect(view.find('#roleName').exists()).toBe(false)
    expect(view.find('#directoryKeyword').exists()).toBe(false)
    expect(view.findAll('button').some((button) => button.text() === '删除')).toBe(false)

    const viewMember = buttonByText(view, '查看')
    await viewMember!.trigger('click')
    await flushPromises()
    expect(view.text()).toContain('成员详情')
    expect(view.text()).toContain('主体标识')
    expect(view.text()).toContain('user-uuid-1')
  })

  it('成员设备范围展示设备名称而非设备 ID', async () => {
    mocks.members.mockResolvedValue([{ ...MEMBERS[0], all_devices: false, device_ids: ['dev-b2'] }])
    const view = await render(['access:read'])
    expect(view.text()).toContain('二楼')
    expect(view.text()).not.toContain('dev-b2')

    await buttonByText(view, '查看')!.trigger('click')
    await flushPromises()
    expect(view.text()).toContain('二楼')
    expect(view.text()).not.toContain('dev-b2')
  })

  it('系统角色只读查看全部权限且不提供保存与删除', async () => {
    const view = await render()
    const adminRow = view.findAll('tbody tr').find((row) => row.text().includes('admin'))
    expect(adminRow!.text()).toContain('系统')
    expect(adminRow!.findAll('button').some((button) => button.text() === '删除')).toBe(false)

    await adminRow!
      .findAll('button')
      .find((button) => button.text() === '查看')!
      .trigger('click')
    await flushPromises()

    expect(view.text()).toContain('系统角色自动包含当前及后续新增的全部权限')
    expect(view.find('#roleName').attributes('disabled')).toBeDefined()
    const allPermissions = view.find('#roleAllPermissions')
    expect(allPermissions.attributes('disabled')).toBeDefined()
    expect((allPermissions.element as HTMLInputElement).checked).toBe(true)
    const permissionBoxes = CATALOG.map((item) =>
      view.find(`input[type="checkbox"][value="${item.key}"]`),
    )
    expect(permissionBoxes.length).toBe(CATALOG.length)
    for (const box of permissionBoxes) {
      expect(box.attributes('disabled')).toBeDefined()
      expect((box.element as HTMLInputElement).checked).toBe(true)
    }
    expect(buttonByText(view, '保存修改')).toBeUndefined()
  })

  it('创建角色提交名称、说明与勾选权限并刷新', async () => {
    const view = await render()

    await buttonByText(view, '新建角色')!.trigger('click')
    await view.find('#roleName').setValue(' 水控观察员 ')
    await view.find('#roleDescription').setValue(' 只读 ')
    const permission = view.find('input[type="checkbox"][value="water:read"]')
    expect(permission.exists()).toBe(true)
    await permission.setValue(true)
    await formById(view, '#roleName')!.trigger('submit')
    await flushPromises()

    expect(mocks.createRole).toHaveBeenCalledWith({
      name: '水控观察员',
      description: '只读',
      permissions: ['water:read'],
    })
    expect(mocks.permissionCatalog).toHaveBeenCalledTimes(2)
    expect(
      useToastStore().items.some((item) => item.message.includes('已创建角色「水控观察员」')),
    ).toBe(true)
  })

  it('全部权限复选框支持半选、全选与清空', async () => {
    const view = await render()
    await buttonByText(view, '新建角色')!.trigger('click')

    await view.find('input[type="checkbox"][value="water:read"]').setValue(true)
    const allPermissions = view.find('#roleAllPermissions')
    expect((allPermissions.element as HTMLInputElement).indeterminate).toBe(true)

    await allPermissions.setValue(true)
    for (const item of CATALOG) {
      const box = view.find(`input[type="checkbox"][value="${item.key}"]`)
      expect((box.element as HTMLInputElement).checked).toBe(true)
    }
    await view.find('#roleName').setValue('全权角色')
    await formById(view, '#roleName')!.trigger('submit')
    await flushPromises()
    expect(mocks.createRole).toHaveBeenCalledWith({
      name: '全权角色',
      description: '',
      permissions: CATALOG.map((item) => item.key),
    })
  })

  it('通过用户目录搜索选择用户并新增成员', async () => {
    const view = await render()

    await view.find('#directoryKeyword').setValue('new')
    await buttonByText(view, '搜索')!.trigger('click')
    await flushPromises()
    expect(mocks.searchDirectoryUsers).toHaveBeenCalledWith('new')
    expect(view.text()).toContain('new-user')
    expect(view.get('.choice-list').text()).not.toContain('user-uuid-2')
    expect(view.find('.choice-list').exists()).toBe(true)
    expect(view.find('.choice-list table').exists()).toBe(false)

    await view.find('.choice-item').trigger('click')
    const roleCheckbox = view.find('input[type="checkbox"][value="2"]')
    await roleCheckbox.setValue(true)
    await formById(view, '#directoryKeyword')!.trigger('submit')
    await flushPromises()

    expect(mocks.createMember).toHaveBeenCalledWith({
      subject_type: 'user',
      subject_id: 'user-uuid-2',
      username: 'new-user',
      name: '新用户',
      role_ids: [2],
      device_scope: { all_devices: true, device_ids: [] },
    })
    expect(
      useToastStore().items.some((item) => item.message.includes('已添加成员「new-user」')),
    ).toBe(true)
  })

  it('目录搜索失败时显示错误且不产生可选结果', async () => {
    mocks.searchDirectoryUsers.mockRejectedValue(new Error('用户目录不可用'))
    const view = await render()

    await view.find('#directoryKeyword').setValue('nobody')
    await buttonByText(view, '搜索')!.trigger('click')
    await flushPromises()

    const toast = useToastStore()
    expect(toast.items.some((item) => item.message.includes('用户目录不可用'))).toBe(true)
    expect(view.text()).toContain('未找到匹配用户')
  })

  it('编辑成员时全部设备锁定单台选择，取消后提交显式设备范围', async () => {
    const view = await render()
    await buttonByText(view, '编辑')!.trigger('click')
    await flushPromises()

    const allDevices = view
      .findAll('label')
      .find((label) => label.text().includes('全部设备（含未来新增设备）'))
    const allDevicesInput = allDevices!.find('input[type="checkbox"]')
    const deviceInput = view.find<HTMLInputElement>('input[type="checkbox"][value="dev-a1"]')
    expect(deviceInput.element.checked).toBe(true)
    expect(deviceInput.attributes('disabled')).toBeDefined()

    await allDevicesInput.setValue(false)
    expect(deviceInput.attributes('disabled')).toBeUndefined()
    expect(deviceInput.element.checked).toBe(false)
    await deviceInput.setValue(true)
    const memberForm = view.findAll('form').find((form) => form.text().includes('保存修改'))
    await memberForm!.trigger('submit')
    await flushPromises()

    expect(mocks.updateMember).toHaveBeenCalledWith(10, {
      role_ids: [2],
      device_scope: { all_devices: false, device_ids: ['dev-a1'] },
    })
  })

  it('自定义角色被成员使用时禁用删除，系统角色只提供查看', async () => {
    const view = await render()
    const rows = view.findAll('tbody tr')
    const adminRow = rows.find((row) => row.text().includes('admin') && row.text().includes('系统'))
    const opsRow = rows.find(
      (row) => row.text().includes('值班员') && row.text().includes('自定义'),
    )
    expect(adminRow!.findAll('button').some((button) => button.text() === '删除')).toBe(false)
    expect(adminRow!.findAll('button').some((button) => button.text() === '查看')).toBe(true)
    const deleteButton = opsRow!.findAll('button').find((button) => button.text() === '删除')
    expect(deleteButton!.attributes('disabled')).toBeDefined()
  })

  it('当前登录成员禁用删除按钮并提示原因', async () => {
    const pinia = setup()
    const session = useSessionStore()
    const current = MEMBERS[0]!
    session.subject = current.subject_id
    session.subjectType = current.subject_type
    wrapper = mount(AccessView, { global: { plugins: [pinia] } })
    await flushPromises()

    const row = wrapper.findAll('tbody tr').find((item) => item.text().includes('ops-user'))
    const deleteButton = row!.findAll('button').find((button) => button.text() === '删除')
    expect(deleteButton!.attributes('disabled')).toBeDefined()
    expect(deleteButton!.attributes('title')).toBe('不能删除当前登录成员')
  })

  it('成员列表优先显示名称并保留用户名，不再把 UUID 当名称', async () => {
    mocks.members.mockResolvedValue([
      {
        ...MEMBERS[0],
        username: 'ryan',
        name: 'Ryan',
        subject_id: '20058822-2904-4891-82ab-df972f7965c1',
      },
    ])
    const view = await render()

    const row = view.findAll('tbody tr')[0]!
    expect(row.text()).toContain('Ryan')
    expect(row.text()).toContain('ryan')
    expect(row.text()).not.toContain('20058822-2904-4891-82ab-df972f7965c1')
  })

  it('最后一名系统管理员禁用删除并提示原因', async () => {
    mocks.members.mockResolvedValue([
      {
        ...MEMBERS[0],
        id: 11,
        subject_id: 'sys-admin-subject',
        username: 'sys-admin',
        name: '系统管理员',
        role_ids: [1],
        roles: ['admin'],
      },
    ])
    const view = await render()

    const row = view.findAll('tbody tr').find((item) => item.text().includes('sys-admin'))
    const deleteButton = row!.findAll('button').find((button) => button.text() === '删除')
    expect(deleteButton!.attributes('disabled')).toBeDefined()
    expect(deleteButton!.attributes('title')).toBe('至少保留一名系统管理员成员')
  })
})
