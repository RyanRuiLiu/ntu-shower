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
    device_bound: true,
  },
  {
    key: 'water:read',
    resource_type: 'water',
    action: 'read',
    label: '查看水控数据',
    device_bound: true,
  },
  {
    key: 'access:read',
    resource_type: 'access',
    action: 'read',
    label: '查看成员与权限',
    device_bound: false,
  },
]

const ROLES = [
  { id: 1, name: 'admin', description: '项目管理员', permissions: ['device:read'] },
  { id: 2, name: '值班员', description: '水控查看', permissions: ['water:read'] },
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
  session.permissions = permissions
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

beforeEach(() => {
  localStorage.clear()
  vi.clearAllMocks()
  mocks.permissionCatalog.mockResolvedValue(CATALOG)
  mocks.roles.mockResolvedValue(ROLES)
  mocks.members.mockResolvedValue(MEMBERS)
  mocks.createRole.mockResolvedValue({ id: 3, name: '新角色', description: '', permissions: [] })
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
  it('只读身份展示成员与角色但不渲染维护表单和操作列', async () => {
    const view = await render(['access:read'])

    expect(view.text()).toContain('项目成员')
    expect(view.text()).toContain('ops-user')
    expect(view.text()).toContain('全部设备')
    expect(view.text()).toContain('值班员')
    expect(view.text()).toContain('查看水控数据')
    expect(view.find('#roleName').exists()).toBe(false)
    expect(view.find('#directoryKeyword').exists()).toBe(false)
    expect(view.findAll('button').some((button) => button.text() === '删除')).toBe(false)
  })

  it('创建角色提交名称、说明与勾选权限并刷新', async () => {
    const view = await render()

    await view.find('#roleName').setValue(' 水控观察员 ')
    await view.find('#roleDescription').setValue(' 只读 ')
    const permission = view.find('input[type="checkbox"][value="water:read"]')
    expect(permission.exists()).toBe(true)
    await permission.setValue(true)
    const roleForms = view.findAll('form')
    await roleForms[roleForms.length - 1]!.trigger('submit')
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

  it('通过 Casdoor 目录搜索选择用户并新增成员', async () => {
    const view = await render()

    await view.find('#directoryKeyword').setValue('new')
    const search = view.findAll('button').find((button) => button.text() === '搜索')
    await search!.trigger('click')
    await flushPromises()
    expect(mocks.searchDirectoryUsers).toHaveBeenCalledWith('new')
    expect(view.text()).toContain('new-user')

    const pick = view.findAll('button').find((button) => button.text() === '选择')
    await pick!.trigger('click')
    const roleCheckbox = view.find('input[type="checkbox"][value="2"]')
    await roleCheckbox.setValue(true)
    const memberForms = view.findAll('form')
    await memberForms[0]!.trigger('submit')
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
    mocks.searchDirectoryUsers.mockRejectedValue(new Error('Casdoor 不可用'))
    const view = await render()

    await view.find('#directoryKeyword').setValue('nobody')
    const search = view.findAll('button').find((button) => button.text() === '搜索')
    await search!.trigger('click')
    await flushPromises()

    const toast = useToastStore()
    expect(toast.items.some((item) => item.message.includes('Casdoor 不可用'))).toBe(true)
    expect(view.text()).toContain('未找到匹配用户')
  })

  it('编辑成员时提交新的角色与显式设备范围', async () => {
    const view = await render()
    const edit = view.findAll('button').find((button) => button.text() === '编辑')
    await edit!.trigger('click')
    await flushPromises()

    const allDevices = view
      .findAll('label')
      .find((label) => label.text().includes('全部设备（含未来新增设备）'))
    const allDevicesInput = allDevices!.find('input[type="checkbox"]')
    await allDevicesInput.setValue(false)
    const deviceInput = view.find('input[type="checkbox"][value="dev-a1"]')
    expect(deviceInput.exists()).toBe(true)
    await deviceInput.setValue(true)
    await view.findAll('form')[0]!.trigger('submit')
    await flushPromises()

    expect(mocks.updateMember).toHaveBeenCalledWith(10, {
      role_ids: [2],
      device_scope: { all_devices: false, device_ids: ['dev-a1'] },
    })
  })

  it('内置或被成员使用的角色禁用删除', async () => {
    const view = await render()
    const rows = view.findAll('tbody tr')
    const adminRow = rows.find((row) => row.text().includes('admin') && row.text().includes('内置'))
    const opsRow = rows.find((row) => row.text().includes('水控查看'))
    expect(adminRow!.find('button.btn-danger').attributes('disabled')).toBeDefined()
    expect(opsRow!.find('button.btn-danger').attributes('disabled')).toBeDefined()
  })
})
