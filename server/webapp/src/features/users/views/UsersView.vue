<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { api } from '@/api'
import type { ScopeOption, UserView } from '@/api/types'
import { confirmModal } from '@/stores/modal'
import { PLACEHOLDER } from '@/shared/constants'
import { problemText } from '@/shared/outcome'
import StateViews from '@/components/StateViews.vue'
import EmptyState from '@/components/EmptyState.vue'
import { fmtFullDateTime } from '@/shared/time'
import { useDevicesStore } from '@/stores/devices'
import { useToastStore } from '@/stores/toast'
import KeysPanel from '../components/KeysPanel.vue'

/**
 * 用户：谁可以用这个系统、有什么权限、对哪些设备。
 *
 * 用户（users）回答"是谁"；密钥（api_keys）回答"能做什么"——权限与设备
 * 作用域都附在密钥上。编辑不在表格行内进行（行内控件会把全表撑高重排）：
 * 点「编辑」把该行值填入下方表单，登记/编辑双模式共用同一组控件。
 * 权限、作用域与禁用的改动即时生效（服务端实时查库，无缓存）。
 */
const toast = useToastStore()
const devices = useDevicesStore()

const scopes = ref<ScopeOption[]>([])
const users = ref<UserView[]>([])
const loading = ref(true)
const loadError = ref('')

const editingUser = ref<string | null>(null)
const formUsername = ref('')
const formName = ref('')
const formPassword = ref('')
const formDisabled = ref(false)
const saving = ref(false)

const keysUser = ref<string | null>(null)

const hasPasswordText = (item: UserView) => (item.has_password ? '可登录' : '仅密钥')

async function reload() {
  try {
    const bundle = await api.users()
    scopes.value = bundle.scopes
    users.value = bundle.users
    // 编辑中刷新：以清单现值重填表单；该用户已不存在则回到登记模式
    if (editingUser.value) {
      const item = users.value.find((row) => row.username === editingUser.value)
      if (item) enterEdit(item)
      else exitEdit()
    }
  } catch (error) {
    loadError.value = problemText(error)
  }
}

async function initialLoad() {
  loading.value = true
  loadError.value = ''
  await reload()
  loading.value = false
}

function enterEdit(item: UserView) {
  editingUser.value = item.username
  formName.value = item.name || ''
  formPassword.value = ''
  formDisabled.value = item.disabled
}

function exitEdit() {
  editingUser.value = null
  formName.value = ''
  formPassword.value = ''
  formDisabled.value = false
}

async function submitUserForm() {
  if (saving.value) return
  const password = formPassword.value
  if (editingUser.value) {
    saving.value = true
    try {
      const payload: { name: string; disabled: boolean; password?: string } = {
        name: formName.value.trim(),
        disabled: formDisabled.value,
      }
      if (password) payload.password = password
      await api.updateUser(editingUser.value, payload)
      toast.show('已保存', 'success')
      exitEdit()
      await reload()
    } catch (error) {
      toast.show(problemText(error), 'error')
    } finally {
      saving.value = false
    }
    return
  }
  const username = formUsername.value.trim()
  if (!username) {
    toast.show('失败 · 请填写用户名', 'error')
    return
  }
  saving.value = true
  try {
    await api.createUser({ username, name: formName.value.trim(), password: password || undefined })
    toast.show('已登记', 'success')
    exitEdit()
    await reload()
  } catch (error) {
    toast.show(problemText(error), 'error')
  } finally {
    saving.value = false
  }
}

async function removeUser(item: UserView) {
  if (
    !(await confirmModal({
      title: '删除用户',
      message: `删除 ${item.username}？其全部密钥将一并删除并立即失效。`,
      danger: true,
      confirmText: '删除',
    }))
  ) {
    return
  }
  try {
    await api.deleteUser(item.username)
    toast.show('已删除', 'success')
    if (keysUser.value === item.username) keysUser.value = null
    await reload()
  } catch (error) {
    toast.show(problemText(error), 'error')
  }
}

function openKeys(item: UserView) {
  keysUser.value = item.username
}

onMounted(initialLoad)
</script>

<template>
  <div class="page">
    <StateViews
      :status="loading ? 'loading' : loadError ? 'error' : 'ready'"
      :error-text="loadError"
      @retry="initialLoad"
    >
      <section class="panel">
        <div class="panel-head">
          <span class="panel-title">用户名单</span>
          <span
            v-if="users.length > 0"
            class="panel-note"
          >共 {{ users.length }} 条</span>
          <div class="panel-tools">
            <button
              type="button"
              class="btn btn-ghost btn-sm"
              @click="initialLoad"
            >
              刷新
            </button>
          </div>
        </div>
        <div class="panel-body flush">
          <EmptyState
            v-if="users.length === 0"
            text="暂无用户；使用下方表单登记用户"
          />
          <div
            v-else
            class="table-scroll users-table-scroll"
          >
            <table
              class="table"
            >
              <thead>
                <tr>
                  <th>用户名</th>
                  <th>显示名</th>
                  <th>状态</th>
                  <th>登录方式</th>
                  <th>最近登录</th>
                  <th class="col-actions">
                    操作
                  </th>
                </tr>
              </thead>
              <tbody>
                <tr
                  v-for="item in users"
                  :key="item.username"
                  :class="{ 'is-selected': editingUser === item.username }"
                >
                  <td class="mono">
                    {{ item.username }}
                  </td>
                  <td>{{ item.name || PLACEHOLDER }}</td>
                  <td>
                    <span
                      class="badge"
                      :class="item.disabled ? 'badge-red' : 'badge-green'"
                    >{{ item.disabled ? '已禁用' : '在用' }}</span>
                  </td>
                  <td>{{ hasPasswordText(item) }}</td>
                  <td class="mono">
                    {{ fmtFullDateTime(item.last_login_at) }}
                  </td>
                  <td class="col-actions">
                    <div class="btn-row">
                      <button
                        type="button"
                        class="btn btn-ghost btn-sm"
                        @click="enterEdit(item)"
                      >
                        编辑
                      </button>
                      <button
                        type="button"
                        class="btn btn-ghost btn-sm"
                        @click="openKeys(item)"
                      >
                        密钥
                      </button>
                      <button
                        type="button"
                        class="btn btn-danger btn-sm"
                        @click="removeUser(item)"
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

      <div class="users-lower">
        <section class="panel">
          <div class="panel-head">
            <span class="panel-title">{{ editingUser ? '编辑用户' : '登记用户' }}</span>
            <div class="panel-tools">
              <button
                v-if="editingUser"
                type="button"
                class="btn btn-ghost btn-sm"
                @click="exitEdit"
              >
                取消编辑
              </button>
            </div>
          </div>
          <div class="panel-body">
            <form @submit.prevent="submitUserForm">
              <div
                v-if="!editingUser"
                class="field"
              >
                <label for="inUsername">用户名（唯一；外部系统登记一个专用名，管理员登台用另取）</label>
                <input
                  id="inUsername"
                  v-model="formUsername"
                  type="text"
                  class="mono"
                  spellcheck="false"
                >
              </div>
              <div
                v-else
                class="field"
              >
                <span class="field-label">用户名（不可修改）</span>
                <code class="mono">{{ editingUser }}</code>
              </div>
              <div class="field">
                <label for="inName">显示名（用途或人名）</label>
                <input
                  id="inName"
                  v-model="formName"
                  type="text"
                >
              </div>
              <div class="field">
                <label for="inPassword">口令（留空不动；设置后该用户即可登录管理台）</label>
                <input
                  id="inPassword"
                  v-model="formPassword"
                  type="password"
                  autocomplete="new-password"
                >
              </div>
              <div class="field">
                <label class="check-line">
                  <input
                    v-model="formDisabled"
                    type="checkbox"
                  >
                  <span>禁用该用户（其全部密钥与会话立即失效）</span>
                </label>
              </div>
              <div class="btn-row">
                <button
                  type="submit"
                  class="btn btn-sm"
                  :disabled="saving"
                >
                  {{ saving ? '正在保存…' : editingUser ? '保存修改' : '登记' }}
                </button>
              </div>
            </form>
          </div>
        </section>

        <section class="panel">
          <div class="panel-head">
            <span class="panel-title">密钥<span
              v-if="keysUser"
              class="panel-note"
            >：{{ keysUser }}</span></span>
          </div>
          <KeysPanel
            :username="keysUser"
            :scopes="scopes"
            :devices="devices.devices"
          />
        </section>
      </div>
    </StateViews>
  </div>
</template>

<style scoped>
.users-lower {
  display: grid;
  grid-template-columns: minmax(300px, 420px) minmax(0, 1fr);
  gap: var(--sp-4);
  align-items: start;
}

/* 名单过长时表内滚动：编辑表单与密钥面板不被推到列表底部 */
.users-table-scroll {
  max-height: 55vh;
  overflow: auto;
}

@media (max-width: 1200px) {
  .users-lower {
    grid-template-columns: 1fr;
  }
}
</style>
