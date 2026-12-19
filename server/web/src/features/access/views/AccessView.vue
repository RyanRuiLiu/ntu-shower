<script setup lang="ts">
/**
 * 成员与权限：项目角色、权限目录、成员角色分配与设备范围维护。
 *
 * 身份由 Casdoor 认证，成员以 Casdoor 用户 id 或应用 clientId（subject_id）登记；
 * 角色权限与设备范围保存在项目数据库，最终授权由服务端 OPA 策略判定。
 * 成员名单位于上方，下方双栏分别承载成员表单/详情与角色维护；表格限高内滚，
 * 编辑不在表格行内展开。
 */
import { computed, onMounted, ref } from 'vue'
import { api } from '@/api'
import type { DirectoryUserView, MemberView, PermissionView, RoleView } from '@/api/types'
import EmptyState from '@/components/EmptyState.vue'
import StateViews from '@/components/StateViews.vue'
import { deviceLabel } from '@/composables/useDeviceCells'
import { problemText } from '@/shared/outcome'
import { useDevicesStore } from '@/stores/devices'
import { confirmModal } from '@/stores/modal'
import { useSessionStore } from '@/stores/session'
import { useToastStore } from '@/stores/toast'

const RESOURCE_TITLES: Record<string, string> = {
  session: '洗浴会话',
  device: '设备',
  config: '配置',
  freelist: '免费名单',
  ota: '升级发布',
  bridge: '调试桥',
  water: '水控',
  job: '后台任务',
  audit: '审计',
  access: '成员与权限',
}

const session = useSessionStore()
const devices = useDevicesStore()
const toast = useToastStore()

const catalog = ref<PermissionView[]>([])
const roles = ref<RoleView[]>([])
const members = ref<MemberView[]>([])
const loading = ref(true)
const loadError = ref('')
let loadRequest = 0

const canWrite = computed(() => session.canAccess(['access:write']))
const viewStatus = computed(() => {
  if (loadError.value) return 'error'
  if (loading.value && roles.value.length === 0 && members.value.length === 0) return 'loading'
  return 'ready'
})

const permissionLabels = computed(
  () => new Map(catalog.value.map((item) => [item.key, item.label])),
)

const permissionGroups = computed(() => {
  const groups = new Map<string, PermissionView[]>()
  for (const item of catalog.value) {
    const list = groups.get(item.resource_type) ?? []
    list.push(item)
    groups.set(item.resource_type, list)
  }
  return [...groups.entries()].map(([key, items]) => ({
    key,
    title: RESOURCE_TITLES[key] ?? key,
    items,
  }))
})

async function reload() {
  const request = ++loadRequest
  loading.value = true
  loadError.value = ''
  try {
    const [nextCatalog, nextRoles, nextMembers] = await Promise.all([
      api.permissionCatalog(),
      api.roles(),
      api.members(),
    ])
    if (request !== loadRequest) return
    catalog.value = nextCatalog
    roles.value = nextRoles
    members.value = nextMembers
  } catch (error) {
    if (request !== loadRequest) return
    loadError.value = problemText(error)
  } finally {
    if (request === loadRequest) loading.value = false
  }
}

// ── 角色维护 ──
type RolePanelMode = 'idle' | 'create' | 'edit' | 'view'

const roleMode = ref<RolePanelMode>('idle')
const selectedRoleId = ref<number | null>(null)
const roleName = ref('')
const roleDescription = ref('')
const rolePermissions = ref<string[]>([])
const roleSaving = ref(false)

const selectedRole = computed(
  () => roles.value.find((role) => role.id === selectedRoleId.value) ?? null,
)
const roleReadOnly = computed(
  () => roleMode.value === 'view' || Boolean(selectedRole.value?.is_system),
)
const roleIsSystem = computed(() => Boolean(selectedRole.value?.is_system))
const allPermissionKeys = computed(() => catalog.value.map((item) => item.key))
const allPermissionsSelected = computed(
  () =>
    allPermissionKeys.value.length > 0 &&
    allPermissionKeys.value.every((key) => rolePermissions.value.includes(key)),
)
const somePermissionsSelected = computed(
  () =>
    !allPermissionsSelected.value &&
    allPermissionKeys.value.some((key) => rolePermissions.value.includes(key)),
)
const rolePanelTitle = computed(() => {
  if (roleMode.value === 'create') return '新建角色'
  if (roleMode.value === 'idle') return '角色详情'
  const roleNameText = selectedRole.value?.name ?? roleName.value
  return roleMode.value === 'view' || selectedRole.value?.is_system
    ? `角色详情「${roleNameText}」`
    : `编辑角色「${roleNameText}」`
})

function resetRolePanel() {
  roleMode.value = 'idle'
  selectedRoleId.value = null
  roleName.value = ''
  roleDescription.value = ''
  rolePermissions.value = []
}

function startCreateRole() {
  resetRolePanel()
  roleMode.value = 'create'
}

function startViewRole(role: RoleView) {
  roleMode.value = 'view'
  selectedRoleId.value = role.id
  roleName.value = role.name
  roleDescription.value = role.description
  rolePermissions.value = role.is_system ? [...allPermissionKeys.value] : [...role.permissions]
}

function startEditRole(role: RoleView) {
  if (role.is_system) {
    startViewRole(role)
    return
  }
  roleMode.value = 'edit'
  selectedRoleId.value = role.id
  roleName.value = role.name
  roleDescription.value = role.description
  rolePermissions.value = [...role.permissions]
}

function closeRolePanel() {
  resetRolePanel()
}

function toggleAllPermissions(event: Event) {
  if (roleReadOnly.value) return
  const checked = (event.target as HTMLInputElement).checked
  rolePermissions.value = checked ? [...allPermissionKeys.value] : []
}

function permissionSummary(role: RoleView): string {
  if (role.is_system || role.permissions.length === catalog.value.length) return '全部权限'
  if (role.permissions.length === 0) return '无权限'
  return role.permissions.map((key) => permissionLabels.value.get(key) ?? key).join('、')
}

function roleInUse(roleId: number): boolean {
  return members.value.some((member) => member.role_ids.includes(roleId))
}

async function saveRole() {
  if (roleSaving.value || roleReadOnly.value) return
  const name = roleName.value.trim()
  if (!name) {
    toast.showFailure('请填写角色名称')
    return
  }
  roleSaving.value = true
  try {
    const payload = {
      name,
      description: roleDescription.value.trim(),
      permissions: rolePermissions.value,
    }
    if (roleMode.value === 'create') {
      await api.createRole(payload)
      toast.show(`已创建角色「${name}」`, 'success')
    } else if (roleMode.value === 'edit' && selectedRoleId.value !== null) {
      await api.updateRole(selectedRoleId.value, payload)
      toast.show(`已更新角色「${name}」`, 'success')
    }
    resetRolePanel()
    await reload()
  } catch (error) {
    toast.showError(error)
  } finally {
    roleSaving.value = false
  }
}

async function removeRole(role: RoleView) {
  if (role.is_system || roleInUse(role.id)) return
  const confirmed = await confirmModal({
    title: '删除角色',
    message: `删除角色「${role.name}」？此操作不可恢复。`,
    danger: true,
    confirmText: '删除',
  })
  if (!confirmed) return
  try {
    await api.deleteRole(role.id)
    toast.show(`已删除角色「${role.name}」`, 'success')
    if (selectedRoleId.value === role.id) resetRolePanel()
    await reload()
  } catch (error) {
    toast.showError(error)
  }
}

// ── 成员维护 ──
type MemberPanelMode = 'create' | 'edit' | 'view'

const memberPanelMode = ref<MemberPanelMode>('create')
const selectedMemberId = ref<number | null>(null)
const subjectType = ref<'user' | 'application'>('user')
const directoryKeyword = ref('')
const directoryResults = ref<DirectoryUserView[]>([])
const directorySearched = ref(false)
const directorySearching = ref(false)
const selectedUser = ref<DirectoryUserView | null>(null)
const appSubjectId = ref('')
const appUsername = ref('')
const appName = ref('')
const memberRoles = ref<number[]>([])
const allDevices = ref(true)
const memberDeviceIds = ref<string[]>([])
const memberSaving = ref(false)
let directoryRequest = 0

function memberDisplayName(member: MemberView): string {
  return member.name || member.username
}

function isSelfMember(member: MemberView): boolean {
  return (
    session.active &&
    member.subject_type === session.subjectType &&
    member.subject_id === session.subject
  )
}

function hasSystemRole(member: MemberView): boolean {
  return roles.value.some((role) => role.is_system && member.role_ids.includes(role.id))
}

function memberDeleteBlockReason(member: MemberView): string {
  if (isSelfMember(member)) return '不能删除当前登录成员'
  if (
    hasSystemRole(member) &&
    !members.value.some((other) => other.id !== member.id && hasSystemRole(other))
  ) {
    return '至少保留一名系统管理员成员'
  }
  return ''
}

const selectedMember = computed(
  () => members.value.find((member) => member.id === selectedMemberId.value) ?? null,
)
const memberPanelTitle = computed(() => {
  if (!canWrite.value) {
    return selectedMember.value
      ? `成员详情「${memberDisplayName(selectedMember.value)}」`
      : '成员详情'
  }
  if (memberPanelMode.value === 'edit' && selectedMember.value) {
    return `编辑成员「${memberDisplayName(selectedMember.value)}」`
  }
  if (memberPanelMode.value === 'view' && selectedMember.value) {
    return `成员详情「${memberDisplayName(selectedMember.value)}」`
  }
  return '新增项目成员'
})

const deviceOptions = computed(() => {
  const options = new Map(devices.devices.map((device) => [device.device_id, deviceLabel(device)]))
  for (const deviceId of memberDeviceIds.value) {
    if (!options.has(deviceId)) options.set(deviceId, deviceId)
  }
  return [...options.entries()].map(([id, label]) => ({ id, label }))
})

const subjectTypeLabel: Record<string, string> = { user: '用户', application: '应用' }

const memberPermissionSummary = computed(() => {
  const member = selectedMember.value
  if (!member) return ''
  const granted = new Set<string>()
  for (const roleId of member.role_ids) {
    const role = roles.value.find((item) => item.id === roleId)
    if (!role) continue
    for (const key of role.permissions) granted.add(key)
  }
  if (accessPermissionCount(granted) === catalog.value.length && catalog.value.length > 0) {
    return '全部权限'
  }
  if (granted.size === 0) return '无权限'
  return catalog.value
    .filter((item) => granted.has(item.key))
    .map((item) => item.label)
    .join('、')
})

function accessPermissionCount(granted: Set<string>): number {
  return catalog.value.reduce((count, item) => count + (granted.has(item.key) ? 1 : 0), 0)
}

function resetMemberForm() {
  memberPanelMode.value = 'create'
  selectedMemberId.value = null
  subjectType.value = 'user'
  directoryKeyword.value = ''
  directoryResults.value = []
  directorySearched.value = false
  directorySearching.value = false
  selectedUser.value = null
  appSubjectId.value = ''
  appUsername.value = ''
  appName.value = ''
  memberRoles.value = []
  allDevices.value = true
  memberDeviceIds.value = []
  directoryRequest += 1
}

function closeMemberPanel() {
  if (canWrite.value) {
    resetMemberForm()
    return
  }
  memberPanelMode.value = 'view'
  selectedMemberId.value = null
}

function startCreateMember() {
  if (!canWrite.value) return
  resetMemberForm()
}

function startEditMember(member: MemberView) {
  if (!canWrite.value) return
  resetMemberForm()
  memberPanelMode.value = 'edit'
  selectedMemberId.value = member.id
  subjectType.value = member.subject_type
  appSubjectId.value = member.subject_id
  appUsername.value = member.username
  appName.value = member.name
  memberRoles.value = [...member.role_ids]
  allDevices.value = member.all_devices
  memberDeviceIds.value = [...member.device_ids]
}

function startViewMember(member: MemberView) {
  memberPanelMode.value = 'view'
  selectedMemberId.value = member.id
}

function onSubjectTypeChange() {
  directoryRequest += 1
  directoryResults.value = []
  directorySearched.value = false
  directorySearching.value = false
  selectedUser.value = null
}

function toggleMemberDevice(deviceId: string, checked: boolean) {
  if (allDevices.value) return
  const next = new Set(memberDeviceIds.value)
  if (checked) next.add(deviceId)
  else next.delete(deviceId)
  memberDeviceIds.value = [...next]
}

function onDirectoryKeywordInput() {
  directoryRequest += 1
  directorySearching.value = false
  directorySearched.value = false
  directoryResults.value = []
  selectedUser.value = null
}

async function searchUsers() {
  const keyword = directoryKeyword.value.trim()
  if (!keyword) {
    toast.showFailure('请输入用户名、显示名或邮箱关键词')
    return
  }
  const request = ++directoryRequest
  directorySearching.value = true
  directorySearched.value = false
  directoryResults.value = []
  selectedUser.value = null
  try {
    const users = await api.searchDirectoryUsers(keyword)
    if (request !== directoryRequest) return
    directoryResults.value = users
    directorySearched.value = true
  } catch (error) {
    if (request !== directoryRequest) return
    directorySearched.value = true
    toast.showError(error)
  } finally {
    if (request === directoryRequest) directorySearching.value = false
  }
}

function chooseUser(user: DirectoryUserView) {
  selectedUser.value = user
}

async function saveMember() {
  if (memberSaving.value) return
  const roleIds = [...memberRoles.value]
  const deviceScope = {
    all_devices: allDevices.value,
    device_ids: allDevices.value ? [] : [...memberDeviceIds.value],
  }
  memberSaving.value = true
  try {
    if (memberPanelMode.value === 'edit' && selectedMemberId.value !== null) {
      await api.updateMember(selectedMemberId.value, {
        role_ids: roleIds,
        device_scope: deviceScope,
      })
      toast.show('已更新成员角色与设备范围', 'success')
    } else if (subjectType.value === 'user') {
      const user = selectedUser.value
      if (!user) {
        toast.showFailure('请先搜索并选择 Casdoor 用户')
        return
      }
      await api.createMember({
        subject_type: 'user',
        subject_id: user.id,
        username: user.username,
        name: user.name,
        role_ids: roleIds,
        device_scope: deviceScope,
      })
      toast.show(`已添加成员「${user.username}」`, 'success')
    } else {
      const subjectId = appSubjectId.value.trim()
      const username = appUsername.value.trim()
      if (!subjectId || !username) {
        toast.showFailure('请填写应用 clientId 与显示名称')
        return
      }
      await api.createMember({
        subject_type: 'application',
        subject_id: subjectId,
        username,
        name: appName.value.trim() || username,
        role_ids: roleIds,
        device_scope: deviceScope,
      })
      toast.show(`已添加应用成员「${username}」`, 'success')
    }
    resetMemberForm()
    await reload()
  } catch (error) {
    toast.showError(error)
  } finally {
    memberSaving.value = false
  }
}

async function removeMember(member: MemberView) {
  const blockReason = memberDeleteBlockReason(member)
  if (blockReason) {
    toast.showFailure(blockReason)
    return
  }
  const confirmed = await confirmModal({
    title: '删除成员',
    message: `删除成员「${memberDisplayName(member)}」？其项目权限将立即失效。`,
    danger: true,
    confirmText: '删除',
  })
  if (!confirmed) return
  try {
    await api.deleteMember(member.id)
    toast.show(`已删除成员「${memberDisplayName(member)}」`, 'success')
    if (selectedMemberId.value === member.id) resetMemberForm()
    await reload()
  } catch (error) {
    toast.showError(error)
  }
}

function deviceScopeText(member: MemberView): string {
  if (member.all_devices) return '全部设备'
  if (member.device_ids.length === 0) return '无设备'
  return member.device_ids.join('、')
}

onMounted(reload)
</script>

<template>
  <div class="page">
    <StateViews :status="viewStatus" :error-text="loadError" @retry="reload">
      <section class="panel">
        <div class="panel-head">
          <span class="panel-title">项目成员</span>
          <span v-if="members.length > 0" class="panel-note">共 {{ members.length }} 条</span>
          <div class="panel-tools">
            <button
              v-if="canWrite"
              type="button"
              class="btn btn-ghost btn-sm"
              @click="startCreateMember"
            >
              新增成员
            </button>
            <button type="button" class="btn btn-ghost btn-sm" @click="reload">刷新</button>
          </div>
        </div>
        <div class="panel-body flush">
          <EmptyState v-if="members.length === 0" text="暂无项目成员" />
          <div v-else class="table-scroll is-tall">
            <table class="table">
              <thead>
                <tr>
                  <th>主体</th>
                  <th>角色</th>
                  <th>设备范围</th>
                  <th class="col-actions">操作</th>
                </tr>
              </thead>
              <tbody>
                <tr
                  v-for="member in members"
                  :key="member.id"
                  :class="{
                    'is-selected': selectedMemberId === member.id && memberPanelMode !== 'create',
                  }"
                >
                  <td>
                    <span class="badge badge-blue">{{
                      subjectTypeLabel[member.subject_type]
                    }}</span>
                    <span> {{ memberDisplayName(member) }}</span>
                    <span v-if="member.name && member.name !== member.username" class="muted mono">
                      （{{ member.username }}）
                    </span>
                  </td>
                  <td>
                    <span v-if="member.roles.length === 0" class="muted">无角色</span>
                    <template v-else>
                      <span v-for="role in member.roles" :key="role" class="badge badge-purple">
                        {{ role }}
                      </span>
                    </template>
                  </td>
                  <td :title="deviceScopeText(member)">{{ deviceScopeText(member) }}</td>
                  <td class="col-actions">
                    <div class="btn-row">
                      <template v-if="canWrite">
                        <button
                          type="button"
                          class="btn btn-ghost btn-sm"
                          @click="startEditMember(member)"
                        >
                          编辑
                        </button>
                        <button
                          type="button"
                          class="btn btn-danger btn-sm"
                          :disabled="Boolean(memberDeleteBlockReason(member))"
                          :title="memberDeleteBlockReason(member)"
                          @click="removeMember(member)"
                        >
                          删除
                        </button>
                      </template>
                      <button
                        v-else
                        type="button"
                        class="btn btn-ghost btn-sm"
                        @click="startViewMember(member)"
                      >
                        查看
                      </button>
                    </div>
                  </td>
                </tr>
              </tbody>
            </table>
          </div>
        </div>
      </section>

      <div class="workspace-split">
        <section class="panel">
          <div class="panel-head">
            <span class="panel-title">{{ memberPanelTitle }}</span>
            <div v-if="memberPanelMode !== 'create' || !canWrite" class="panel-tools">
              <button type="button" class="btn btn-ghost btn-sm" @click="closeMemberPanel">
                {{ memberPanelMode === 'view' || !canWrite ? '关闭' : '取消编辑' }}
              </button>
            </div>
          </div>
          <div class="panel-body">
            <template v-if="!canWrite || memberPanelMode === 'view'">
              <template v-if="selectedMember">
                <div class="kv">
                  <span class="k">主体类型</span>
                  <span class="v">
                    <span class="badge badge-blue">
                      {{ subjectTypeLabel[selectedMember.subject_type] }}
                    </span>
                  </span>
                </div>
                <div class="kv">
                  <span class="k">名称</span>
                  <span class="v">{{ selectedMember.name || '—' }}</span>
                </div>
                <div class="kv">
                  <span class="k">用户名</span>
                  <span class="v mono">{{ selectedMember.username }}</span>
                </div>
                <div class="kv">
                  <span class="k">主体标识</span>
                  <span class="v mono">{{ selectedMember.subject_id }}</span>
                </div>
                <div class="kv">
                  <span class="k">项目角色</span>
                  <span class="v">
                    <span v-if="selectedMember.roles.length === 0" class="muted">无角色</span>
                    <template v-else>
                      <span
                        v-for="role in selectedMember.roles"
                        :key="role"
                        class="badge badge-purple"
                      >
                        {{ role }}
                      </span>
                    </template>
                  </span>
                </div>
                <div class="kv">
                  <span class="k">设备范围</span>
                  <span class="v">{{ deviceScopeText(selectedMember) }}</span>
                </div>
                <div class="kv">
                  <span class="k">权限</span>
                  <span class="v">{{ memberPermissionSummary }}</span>
                </div>
              </template>
              <EmptyState v-else text="点击上方「查看」按钮显示成员详情" />
            </template>

            <form v-else @submit.prevent="saveMember">
              <template v-if="memberPanelMode === 'edit' && selectedMember">
                <div class="field">
                  <span class="field-label">主体类型</span>
                  <span>
                    <span class="badge badge-blue">
                      {{ subjectTypeLabel[selectedMember.subject_type] }}
                    </span>
                  </span>
                </div>
                <div class="field">
                  <span class="field-label">用户名</span>
                  <span class="mono">{{ selectedMember.username }}</span>
                </div>
                <div class="field">
                  <span class="field-label">主体标识（不可修改）</span>
                  <span class="mono">{{ selectedMember.subject_id }}</span>
                </div>
              </template>

              <template v-else>
                <div class="field">
                  <label for="memberSubjectType">主体类型</label>
                  <select
                    id="memberSubjectType"
                    v-model="subjectType"
                    @change="onSubjectTypeChange"
                  >
                    <option value="user">Casdoor 用户</option>
                    <option value="application">Casdoor 应用（clientId）</option>
                  </select>
                </div>

                <template v-if="subjectType === 'user'">
                  <div class="field">
                    <label for="directoryKeyword">搜索 Casdoor 用户</label>
                    <div class="field-row">
                      <input
                        id="directoryKeyword"
                        v-model="directoryKeyword"
                        class="grow"
                        type="text"
                        placeholder="用户名、显示名或邮箱"
                        autocomplete="off"
                        @input="onDirectoryKeywordInput"
                        @keydown.enter.prevent="searchUsers"
                      />
                      <button
                        type="button"
                        class="btn btn-ghost"
                        :disabled="directorySearching"
                        @click="searchUsers"
                      >
                        {{ directorySearching ? '正在搜索…' : '搜索' }}
                      </button>
                    </div>
                  </div>
                  <p v-if="selectedUser" class="hint">
                    已选择：<span>{{ selectedUser.name || selectedUser.username }}</span>
                    <span
                      v-if="selectedUser.name && selectedUser.name !== selectedUser.username"
                      class="muted mono"
                    >
                      （{{ selectedUser.username }}）
                    </span>
                  </p>
                  <p v-else-if="directorySearched && directoryResults.length === 0" class="hint">
                    未找到匹配用户
                  </p>
                  <p v-else-if="directorySearched && directoryResults.length > 0" class="hint">
                    找到 {{ directoryResults.length }} 个用户
                  </p>
                  <div v-if="directoryResults.length > 0" class="field">
                    <div class="choice-list" role="listbox" aria-label="Casdoor 用户搜索结果">
                      <button
                        v-for="user in directoryResults"
                        :key="user.id"
                        type="button"
                        class="choice-item"
                        :class="{ 'is-selected': selectedUser?.id === user.id }"
                        role="option"
                        :aria-selected="selectedUser?.id === user.id"
                        @click="chooseUser(user)"
                      >
                        <span class="choice-main">
                          <span class="choice-title">
                            <span>{{ user.name || user.username }}</span>
                            <span
                              v-if="user.name && user.name !== user.username"
                              class="muted mono"
                            >
                              {{ user.username }}
                            </span>
                          </span>
                          <span class="choice-meta mono" :title="user.id">{{ user.id }}</span>
                        </span>
                        <span
                          class="badge"
                          :class="selectedUser?.id === user.id ? 'badge-blue' : ''"
                        >
                          {{ selectedUser?.id === user.id ? '已选择' : '选择' }}
                        </span>
                      </button>
                    </div>
                  </div>
                </template>

                <template v-else>
                  <div class="field">
                    <label for="memberAppId">应用 clientId（主体标识）</label>
                    <input id="memberAppId" v-model="appSubjectId" type="text" autocomplete="off" />
                  </div>
                  <div class="field">
                    <label for="memberAppUsername">应用显示名（用户名）</label>
                    <input
                      id="memberAppUsername"
                      v-model="appUsername"
                      type="text"
                      autocomplete="off"
                    />
                  </div>
                  <div class="field">
                    <label for="memberAppName">名称（可选）</label>
                    <input id="memberAppName" v-model="appName" type="text" autocomplete="off" />
                  </div>
                </template>
              </template>

              <div class="field">
                <span class="field-label">项目角色</span>
                <p v-if="roles.length === 0" class="hint">尚未定义角色，请先在右侧创建角色。</p>
                <template v-else>
                  <label v-for="role in roles" :key="role.id" class="check-line">
                    <input v-model="memberRoles" type="checkbox" :value="role.id" />
                    <span>
                      {{ role.name }}
                      <span v-if="role.is_system" class="badge badge-amber">系统</span>
                      <span class="muted"> · {{ permissionSummary(role) }}</span>
                    </span>
                  </label>
                </template>
              </div>

              <div class="field">
                <span class="field-label">设备范围</span>
                <label class="check-line">
                  <input v-model="allDevices" type="checkbox" />
                  <span>全部设备（含未来新增设备）</span>
                </label>
                <p v-if="deviceOptions.length === 0" class="hint">当前没有可选设备</p>
                <div v-else class="grid-3">
                  <label v-for="option in deviceOptions" :key="option.id" class="check-line">
                    <input
                      type="checkbox"
                      :value="option.id"
                      :checked="allDevices || memberDeviceIds.includes(option.id)"
                      :disabled="allDevices"
                      @change="
                        toggleMemberDevice(option.id, ($event.target as HTMLInputElement).checked)
                      "
                    />
                    <span>
                      {{ option.label }} <span class="muted mono">{{ option.id }}</span>
                    </span>
                  </label>
                </div>
              </div>

              <div class="btn-row">
                <button type="submit" class="btn" :disabled="memberSaving">
                  {{
                    memberSaving
                      ? '正在保存…'
                      : memberPanelMode === 'edit'
                        ? '保存修改'
                        : '添加成员'
                  }}
                </button>
                <button
                  v-if="memberPanelMode === 'edit'"
                  type="button"
                  class="btn btn-ghost"
                  @click="closeMemberPanel"
                >
                  取消
                </button>
              </div>
            </form>
          </div>
        </section>

        <div class="stack">
          <section class="panel">
            <div class="panel-head">
              <span class="panel-title">项目角色</span>
              <span v-if="roles.length > 0" class="panel-note">共 {{ roles.length }} 条</span>
              <div class="panel-tools">
                <button
                  v-if="canWrite"
                  type="button"
                  class="btn btn-ghost btn-sm"
                  @click="startCreateRole"
                >
                  新建角色
                </button>
              </div>
            </div>
            <div class="panel-body flush">
              <EmptyState v-if="roles.length === 0" text="暂无项目角色" />
              <div v-else class="table-scroll is-short">
                <table class="table">
                  <thead>
                    <tr>
                      <th>角色</th>
                      <th>说明</th>
                      <th>类型</th>
                      <th>权限</th>
                      <th class="col-actions">操作</th>
                    </tr>
                  </thead>
                  <tbody>
                    <tr
                      v-for="role in roles"
                      :key="role.id"
                      :class="{
                        'is-selected': selectedRoleId === role.id && roleMode !== 'idle',
                      }"
                    >
                      <td class="mono">{{ role.name }}</td>
                      <td>{{ role.description || '—' }}</td>
                      <td>
                        <span class="badge" :class="role.is_system ? 'badge-amber' : 'badge-blue'">
                          {{ role.is_system ? '系统' : '自定义' }}
                        </span>
                      </td>
                      <td>{{ permissionSummary(role) }}</td>
                      <td class="col-actions">
                        <div class="btn-row">
                          <template v-if="canWrite && !role.is_system">
                            <button
                              type="button"
                              class="btn btn-ghost btn-sm"
                              @click="startEditRole(role)"
                            >
                              编辑
                            </button>
                            <button
                              type="button"
                              class="btn btn-danger btn-sm"
                              :disabled="roleInUse(role.id)"
                              :title="roleInUse(role.id) ? '角色仍被成员使用' : ''"
                              @click="removeRole(role)"
                            >
                              删除
                            </button>
                          </template>
                          <button
                            v-else
                            type="button"
                            class="btn btn-ghost btn-sm"
                            @click="startViewRole(role)"
                          >
                            查看
                          </button>
                        </div>
                      </td>
                    </tr>
                  </tbody>
                </table>
              </div>
            </div>
          </section>

          <section class="panel">
            <div class="panel-head">
              <span class="panel-title">{{ rolePanelTitle }}</span>
              <div v-if="roleMode !== 'idle'" class="panel-tools">
                <button type="button" class="btn btn-ghost btn-sm" @click="closeRolePanel">
                  {{ roleReadOnly ? '关闭' : '取消' }}
                </button>
              </div>
            </div>
            <div class="panel-body">
              <EmptyState
                v-if="roleMode === 'idle'"
                :text="
                  canWrite
                    ? '选择上方角色查看或编辑权限，或点击「新建角色」创建自定义角色'
                    : '点击上方角色的「查看」按钮显示权限详情'
                "
              />
              <template v-else>
                <p v-if="roleIsSystem" class="hint">
                  系统角色自动包含当前及后续新增的全部权限，不可修改或删除。
                </p>

                <form v-if="!roleReadOnly" @submit.prevent="saveRole">
                  <div class="grid-3">
                    <div class="field">
                      <label for="roleName">角色名称</label>
                      <input
                        id="roleName"
                        v-model="roleName"
                        type="text"
                        maxlength="64"
                        autocomplete="off"
                      />
                    </div>
                    <div class="field">
                      <label for="roleDescription">说明（可选）</label>
                      <input
                        id="roleDescription"
                        v-model="roleDescription"
                        type="text"
                        maxlength="200"
                      />
                    </div>
                  </div>

                  <div class="field">
                    <label class="check-line">
                      <input
                        id="roleAllPermissions"
                        type="checkbox"
                        :checked="allPermissionsSelected"
                        :indeterminate.prop="somePermissionsSelected"
                        @change="toggleAllPermissions"
                      />
                      <span>全部权限（当前 {{ catalog.length }} 项）</span>
                    </label>
                    <p class="hint">
                      全部权限仅批量勾选当前权限目录，系统角色自动继承后续新增权限。
                    </p>
                  </div>

                  <div v-for="group in permissionGroups" :key="group.key" class="field">
                    <span class="field-label">{{ group.title }}</span>
                    <div class="grid-3">
                      <label v-for="item in group.items" :key="item.key" class="check-line">
                        <input v-model="rolePermissions" type="checkbox" :value="item.key" />
                        <span>
                          {{ item.label }}
                          <span class="muted mono">{{ item.key }}</span>
                        </span>
                      </label>
                    </div>
                  </div>

                  <div class="btn-row">
                    <button type="submit" class="btn" :disabled="roleSaving">
                      {{
                        roleSaving ? '正在保存…' : roleMode === 'create' ? '创建角色' : '保存修改'
                      }}
                    </button>
                  </div>
                </form>

                <div v-else>
                  <div class="grid-3">
                    <div class="field">
                      <label for="roleName">角色名称</label>
                      <input id="roleName" v-model="roleName" type="text" disabled />
                    </div>
                    <div class="field">
                      <label for="roleDescription">说明（可选）</label>
                      <input id="roleDescription" v-model="roleDescription" type="text" disabled />
                    </div>
                  </div>

                  <div class="field">
                    <label class="check-line">
                      <input
                        id="roleAllPermissions"
                        type="checkbox"
                        :checked="allPermissionsSelected"
                        disabled
                      />
                      <span>全部权限（当前 {{ catalog.length }} 项）</span>
                    </label>
                  </div>

                  <div v-for="group in permissionGroups" :key="group.key" class="field">
                    <span class="field-label">{{ group.title }}</span>
                    <div class="grid-3">
                      <label v-for="item in group.items" :key="item.key" class="check-line">
                        <input
                          type="checkbox"
                          :value="item.key"
                          :checked="rolePermissions.includes(item.key)"
                          disabled
                        />
                        <span>
                          {{ item.label }}
                          <span class="muted mono">{{ item.key }}</span>
                        </span>
                      </label>
                    </div>
                  </div>
                </div>
              </template>
            </div>
          </section>
        </div>
      </div>
    </StateViews>
  </div>
</template>
