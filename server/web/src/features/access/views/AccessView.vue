<script setup lang="ts">
/**
 * 成员与权限：项目角色、权限目录、成员角色分配与设备范围维护。
 *
 * 身份由 Casdoor 认证，成员以 Casdoor 用户 id 或应用 clientId（subject_id）登记；
 * 角色权限与设备范围保存在项目数据库，最终授权由服务端 OPA 策略判定。
 * 用户成员通过服务端代理查询 Casdoor 用户目录并选择，避免手动填写主体标识。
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
const roleEditingId = ref<number | null>(null)
const roleName = ref('')
const roleDescription = ref('')
const rolePermissions = ref<string[]>([])
const roleSaving = ref(false)

const editingDefaultAdmin = computed(
  () => roles.value.find((role) => role.id === roleEditingId.value)?.name === 'admin',
)

function startCreateRole() {
  roleEditingId.value = null
  roleName.value = ''
  roleDescription.value = ''
  rolePermissions.value = []
}

function startEditRole(role: RoleView) {
  roleEditingId.value = role.id
  roleName.value = role.name
  roleDescription.value = role.description
  rolePermissions.value = [...role.permissions]
}

function cancelRoleEdit() {
  startCreateRole()
}

function permissionSummary(role: RoleView): string {
  if (role.permissions.length === catalog.value.length) return '全部权限'
  if (role.permissions.length === 0) return '无权限'
  return role.permissions.map((key) => permissionLabels.value.get(key) ?? key).join('、')
}

function roleInUse(roleId: number): boolean {
  return members.value.some((member) => member.role_ids.includes(roleId))
}

async function saveRole() {
  if (roleSaving.value) return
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
    if (roleEditingId.value === null) {
      await api.createRole(payload)
      toast.show(`已创建角色「${name}」`, 'success')
    } else {
      await api.updateRole(roleEditingId.value, payload)
      toast.show(`已更新角色「${name}」`, 'success')
    }
    startCreateRole()
    await reload()
  } catch (error) {
    toast.showError(error)
  } finally {
    roleSaving.value = false
  }
}

async function removeRole(role: RoleView) {
  if (role.name === 'admin' || roleInUse(role.id)) return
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
    if (roleEditingId.value === role.id) startCreateRole()
    await reload()
  } catch (error) {
    toast.showError(error)
  }
}

// ── 成员维护 ──
const editingMemberId = ref<number | null>(null)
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

const deviceOptions = computed(() => {
  const options = new Map(devices.devices.map((device) => [device.device_id, deviceLabel(device)]))
  for (const deviceId of memberDeviceIds.value) {
    if (!options.has(deviceId)) options.set(deviceId, deviceId)
  }
  return [...options.entries()].map(([id, label]) => ({ id, label }))
})

const subjectTypeLabel: Record<string, string> = { user: '用户', application: '应用' }

function resetMemberForm() {
  editingMemberId.value = null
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

function startEditMember(member: MemberView) {
  resetMemberForm()
  editingMemberId.value = member.id
  subjectType.value = member.subject_type
  appSubjectId.value = member.subject_id
  appUsername.value = member.username
  appName.value = member.name
  memberRoles.value = [...member.role_ids]
  allDevices.value = member.all_devices
  memberDeviceIds.value = [...member.device_ids]
}

function onSubjectTypeChange() {
  directoryRequest += 1
  directoryResults.value = []
  directorySearched.value = false
  directorySearching.value = false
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
    if (editingMemberId.value !== null) {
      await api.updateMember(editingMemberId.value, {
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
  const confirmed = await confirmModal({
    title: '删除成员',
    message: `删除成员「${member.username}」？其项目权限将立即失效。`,
    danger: true,
    confirmText: '删除',
  })
  if (!confirmed) return
  try {
    await api.deleteMember(member.id)
    toast.show(`已删除成员「${member.username}」`, 'success')
    if (editingMemberId.value === member.id) resetMemberForm()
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
          <div class="panel-tools">
            <button type="button" class="btn btn-ghost btn-sm" @click="reload">刷新</button>
          </div>
        </div>
        <div class="panel-body flush">
          <EmptyState v-if="members.length === 0" text="暂无项目成员" />
          <div v-else class="table-scroll">
            <table class="table">
              <thead>
                <tr>
                  <th>主体</th>
                  <th>主体标识</th>
                  <th>角色</th>
                  <th>设备范围</th>
                  <th v-if="canWrite" class="col-actions">操作</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="member in members" :key="member.id">
                  <td>
                    <span class="badge badge-blue">{{
                      subjectTypeLabel[member.subject_type]
                    }}</span>
                    <span class="member-name">{{ member.username }}</span>
                    <span v-if="member.name && member.name !== member.username" class="muted">
                      （{{ member.name }}）
                    </span>
                  </td>
                  <td class="mono" :title="member.subject_id">{{ member.subject_id }}</td>
                  <td>
                    <span v-if="member.roles.length === 0" class="muted">无角色</span>
                    <template v-else>
                      <span v-for="role in member.roles" :key="role" class="badge badge-purple">
                        {{ role }}
                      </span>
                    </template>
                  </td>
                  <td :title="deviceScopeText(member)">{{ deviceScopeText(member) }}</td>
                  <td v-if="canWrite" class="col-actions">
                    <div class="btn-row">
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
                        @click="removeMember(member)"
                      >
                        删除
                      </button>
                    </div>
                  </td>
                </tr>
              </tbody>
            </table>
          </div>
        </div>
      </section>

      <section v-if="canWrite" class="panel">
        <div class="panel-head">
          <span class="panel-title">
            {{ editingMemberId === null ? '新增项目成员' : '编辑成员角色与设备范围' }}
          </span>
          <div v-if="editingMemberId !== null" class="panel-tools">
            <button type="button" class="btn btn-ghost btn-sm" @click="resetMemberForm">
              取消编辑
            </button>
          </div>
        </div>
        <div class="panel-body">
          <form @submit.prevent="saveMember">
            <template v-if="editingMemberId === null">
              <div class="field-row">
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
                <div v-if="subjectType === 'application'" class="field">
                  <label for="memberAppId">应用 clientId（主体标识）</label>
                  <input id="memberAppId" v-model="appSubjectId" type="text" autocomplete="off" />
                </div>
                <div v-if="subjectType === 'application'" class="field">
                  <label for="memberAppUsername">应用显示名（用户名）</label>
                  <input
                    id="memberAppUsername"
                    v-model="appUsername"
                    type="text"
                    autocomplete="off"
                  />
                </div>
                <div v-if="subjectType === 'application'" class="field">
                  <label for="memberAppName">名称（可选）</label>
                  <input id="memberAppName" v-model="appName" type="text" autocomplete="off" />
                </div>
              </div>

              <div v-if="subjectType === 'user'" class="directory-search">
                <div class="field">
                  <label for="directoryKeyword">搜索 Casdoor 用户</label>
                  <div class="search-row">
                    <input
                      id="directoryKeyword"
                      v-model="directoryKeyword"
                      type="text"
                      placeholder="用户名、显示名或邮箱"
                      autocomplete="off"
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
                <p v-if="selectedUser" class="selected-user">
                  已选择：<span class="mono">{{ selectedUser.username }}</span>
                  <span class="muted">（{{ selectedUser.name || selectedUser.username }}）</span>
                </p>
                <p v-else-if="directorySearched && directoryResults.length === 0" class="hint">
                  未找到匹配用户
                </p>
                <ul v-if="directoryResults.length > 0" class="directory-list">
                  <li v-for="user in directoryResults" :key="user.id">
                    <div>
                      <span class="mono">{{ user.username }}</span>
                      <span class="muted"> · {{ user.name || user.username }} · {{ user.id }}</span>
                    </div>
                    <button
                      type="button"
                      class="btn btn-ghost btn-sm"
                      :class="{ 'is-picked': selectedUser?.id === user.id }"
                      @click="chooseUser(user)"
                    >
                      {{ selectedUser?.id === user.id ? '已选择' : '选择' }}
                    </button>
                  </li>
                </ul>
              </div>
            </template>
            <p v-else class="hint">
              正在编辑：
              <span class="mono">{{
                members.find((item) => item.id === editingMemberId)?.username
              }}</span>
              ，主体标识不可修改。
            </p>

            <fieldset class="choice-group">
              <legend>项目角色</legend>
              <p v-if="roles.length === 0" class="hint">尚未定义角色，请先在下方创建角色。</p>
              <template v-else>
                <label v-for="role in roles" :key="role.id" class="check-line">
                  <input v-model="memberRoles" type="checkbox" :value="role.id" />
                  <span>
                    {{ role.name }}
                    <span class="muted"> · {{ permissionSummary(role) }}</span>
                  </span>
                </label>
              </template>
            </fieldset>

            <fieldset class="choice-group">
              <legend>设备范围</legend>
              <label class="check-line">
                <input v-model="allDevices" type="checkbox" />
                <span>全部设备（含未来新增设备）</span>
              </label>
              <template v-if="!allDevices">
                <p v-if="deviceOptions.length === 0" class="hint">当前没有可选设备</p>
                <div v-else class="device-choices">
                  <label v-for="option in deviceOptions" :key="option.id" class="check-line">
                    <input v-model="memberDeviceIds" type="checkbox" :value="option.id" />
                    <span
                      >{{ option.label }} <span class="muted mono">{{ option.id }}</span></span
                    >
                  </label>
                </div>
              </template>
            </fieldset>

            <div class="btn-row">
              <button type="submit" class="btn" :disabled="memberSaving">
                {{
                  memberSaving ? '正在保存…' : editingMemberId === null ? '添加成员' : '保存修改'
                }}
              </button>
            </div>
          </form>
        </div>
      </section>

      <section class="panel">
        <div class="panel-head">
          <span class="panel-title">项目角色</span>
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
          <div v-else class="table-scroll">
            <table class="table">
              <thead>
                <tr>
                  <th>角色</th>
                  <th>说明</th>
                  <th>权限</th>
                  <th v-if="canWrite" class="col-actions">操作</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="role in roles" :key="role.id">
                  <td>
                    <span class="mono">{{ role.name }}</span>
                    <span v-if="role.name === 'admin'" class="badge badge-amber">内置</span>
                  </td>
                  <td>{{ role.description || '—' }}</td>
                  <td>{{ permissionSummary(role) }}</td>
                  <td v-if="canWrite" class="col-actions">
                    <div class="btn-row">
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
                        :disabled="role.name === 'admin' || roleInUse(role.id)"
                        :title="
                          role.name === 'admin'
                            ? '默认管理员角色不可删除'
                            : roleInUse(role.id)
                              ? '角色仍被成员使用'
                              : ''
                        "
                        @click="removeRole(role)"
                      >
                        删除
                      </button>
                    </div>
                  </td>
                </tr>
              </tbody>
            </table>
          </div>
        </div>
      </section>

      <section v-if="canWrite" class="panel">
        <div class="panel-head">
          <span class="panel-title">
            {{ roleEditingId === null ? '新建角色' : `编辑角色「${roleName}」` }}
          </span>
          <div v-if="roleEditingId !== null" class="panel-tools">
            <button type="button" class="btn btn-ghost btn-sm" @click="cancelRoleEdit">
              取消编辑
            </button>
          </div>
        </div>
        <div class="panel-body">
          <form @submit.prevent="saveRole">
            <div class="field-row">
              <div class="field">
                <label for="roleName">角色名称</label>
                <input
                  id="roleName"
                  v-model="roleName"
                  type="text"
                  maxlength="64"
                  :disabled="editingDefaultAdmin"
                  autocomplete="off"
                />
                <p v-if="editingDefaultAdmin" class="hint">默认管理员角色不可重命名</p>
              </div>
              <div class="field">
                <label for="roleDescription">说明（可选）</label>
                <input id="roleDescription" v-model="roleDescription" type="text" maxlength="200" />
              </div>
            </div>

            <fieldset class="choice-group">
              <legend>权限</legend>
              <div v-for="group in permissionGroups" :key="group.key" class="permission-group">
                <div class="permission-group-title">{{ group.title }}</div>
                <div class="permission-choices">
                  <label v-for="item in group.items" :key="item.key" class="check-line">
                    <input v-model="rolePermissions" type="checkbox" :value="item.key" />
                    <span>
                      {{ item.label }}
                      <span class="muted mono">{{ item.key }}</span>
                    </span>
                  </label>
                </div>
              </div>
            </fieldset>

            <div class="btn-row">
              <button type="submit" class="btn" :disabled="roleSaving">
                {{ roleSaving ? '正在保存…' : roleEditingId === null ? '创建角色' : '保存修改' }}
              </button>
            </div>
          </form>
        </div>
      </section>
    </StateViews>
  </div>
</template>

<style scoped>
.member-name {
  margin-left: var(--sp-2);
  font-weight: 500;
}

.directory-search {
  margin-bottom: var(--sp-4);
}

.search-row {
  display: flex;
  gap: var(--sp-2);
}

.search-row input {
  flex: 1 1 auto;
  min-width: 0;
}

.selected-user {
  margin-top: var(--sp-2);
  font-size: var(--fs-small);
}

.directory-list {
  list-style: none;
  margin: var(--sp-2) 0 0;
  padding: 0;
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
  max-height: 220px;
  overflow-y: auto;
}

.directory-list li {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--sp-3);
  padding: var(--sp-2) var(--sp-3);
  border-bottom: 1px solid var(--border);
  font-size: var(--fs-small);
}

.directory-list li:last-child {
  border-bottom: none;
}

.is-picked {
  color: var(--accent);
  border-color: var(--accent);
}

.choice-group {
  border: none;
  margin: 0 0 var(--sp-4);
  padding: 0;
  min-width: 0;
}

.choice-group legend {
  margin-bottom: var(--sp-2);
  color: var(--text-secondary);
  font-size: var(--fs-small);
  font-weight: 500;
}

.permission-group {
  margin-bottom: var(--sp-3);
}

.permission-group-title {
  margin-bottom: var(--sp-1);
  color: var(--text);
  font-size: var(--fs-small);
  font-weight: 500;
}

.permission-choices,
.device-choices {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(260px, 1fr));
  gap: var(--sp-1) var(--sp-4);
}

.check-line {
  align-items: flex-start;
}

.check-line .muted {
  font-size: var(--fs-small);
}
</style>
