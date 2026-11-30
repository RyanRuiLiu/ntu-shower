<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import type { KeyView, ScopeOption } from '@/api/types'
import DeviceScopeEditor from '@/components/DeviceScopeEditor.vue'
import EmptyState from '@/components/EmptyState.vue'
import { copyText } from '@/composables/copyText'
import { confirmModal } from '@/stores/modal'
import { problemText } from '@/shared/outcome'

import { useToastStore } from '@/stores/toast'
import { api } from '@/api'
import { deviceName } from '@/composables/useDeviceCells'
import { PLACEHOLDER } from '@/shared/constants'
import { fmtFullDateTime } from '@/shared/time'

/**
 * 密钥面板：某用户的密钥清单与签发/编辑表单。
 *
 * 权限（scopes）与设备作用域都附在密钥上；「全部权限」与具体权限互斥
 * （勾 * 即包含现在与未来新增的一切权限，签发前二次确认）。签发的明文
 * 只在本次响应出现一次，收起必须是显式的「确认已保存」。
 */
const props = defineProps<{
  username: string | null
  scopes: ScopeOption[]
  devices: { device_id: string; name?: string }[]
}>()

const toast = useToastStore()

const keys = ref<KeyView[]>([])
const editingKey = ref<KeyView | null>(null)
const keyName = ref('')
const keyScopes = ref<string[]>([])
const keyDeviceScope = ref<string[]>([])
const issuedToken = ref('')
const showIssued = ref(false)
const saving = ref(false)
const loading = ref(false)
const loadError = ref('')
/** 读取请求序号：快速切换用户时，旧响应不得覆盖新用户的密钥。 */
let requestSeq = 0

const wildcardOn = computed(() => keyScopes.value.includes('*'))

const scopeLabel = (scope: string) => props.scopes.find((item) => item.scope === scope)?.label ?? scope

async function loadKeys(username = props.username) {
  if (!username) {
    requestSeq += 1
    keys.value = []
    loading.value = false
    loadError.value = ''
    return
  }
  const seq = ++requestSeq
  loading.value = true
  loadError.value = ''
  try {
    const bundle = await api.userKeys(username)
    if (seq !== requestSeq || username !== props.username) return
    keys.value = bundle.keys
  } catch (error) {
    if (seq !== requestSeq || username !== props.username) return
    keys.value = []
    loadError.value = problemText(error)
  } finally {
    if (seq === requestSeq) loading.value = false
  }
}

watch(
  () => props.username,
  (username) => {
    editingKey.value = null
    issuedToken.value = ''
    showIssued.value = false
    void loadKeys(username)
  },
  { immediate: true },
)

function seedKeyForm(key: KeyView | null) {
  keyName.value = key?.name ?? ''
  keyScopes.value = key ? [...key.scopes] : []
  keyDeviceScope.value = key ? [...key.device_scope] : ['*']
}

function toggleScope(scope: string, on: boolean) {
  const next = new Set(keyScopes.value)
  if (on) next.add(scope)
  else next.delete(scope)
  // 通配与具体权限互斥：勾 * 只存 *（混着是两份语义）
  keyScopes.value = on && scope === '*' ? ['*'] : [...next].filter((item) => item !== '*' || scope === '*')
}

function exitKeyEdit() {
  editingKey.value = null
  seedKeyForm(null)
}

async function submitKey() {
  if (!props.username || saving.value) return
  const scopes = keyScopes.value
  if (scopes.length === 0) {
    toast.show('失败 · 至少选择一个权限', 'error')
    return
  }
  if (keyDeviceScope.value.length === 0) {
    toast.show('失败 · 设备作用域至少选择一台设备，或选择全部设备', 'error')
    return
  }
  const payload = {
    name: keyName.value.trim(),
    scopes,
    device_scope: keyDeviceScope.value,
  }
  saving.value = true
  try {
    if (editingKey.value) {
      await api.updateKey(props.username, editingKey.value.id, payload)
      toast.show('已保存', 'success')
      exitKeyEdit()
      await loadKeys()
      return
    }
    const issued = await api.createKey(props.username, payload)
    issuedToken.value = issued.token
    showIssued.value = true
    keyName.value = ''
    await loadKeys()
  } catch (error) {
    toast.show(problemText(error), 'error')
  } finally {
    saving.value = false
  }
}

async function revoke(key: KeyView) {
  if (
    !(await confirmModal({
      title: '吊销密钥',
      message: '吊销这枚密钥？该枚下一次请求即失效，其他密钥不受影响。',
      danger: true,
      confirmText: '吊销',
    }))
  ) {
    return
  }
  try {
    await api.revokeKey(props.username ?? '', key.id)
    toast.show('已吊销', 'success')
    if (editingKey.value?.id === key.id) exitKeyEdit()
    await loadKeys()
  } catch (error) {
    toast.show(problemText(error), 'error')
  }
}

async function copyIssued() {
  await copyText(issuedToken.value)
}
</script>

<template>
  <div class="panel-body">
    <EmptyState
      v-if="!username"
      text="点上方「密钥」查看或签发某用户的密钥"
    />
    <template v-else>
      <div
        v-if="loading"
        class="empty"
      >
        正在加载密钥…
      </div>
      <div
        v-else-if="loadError"
        class="empty"
        role="alert"
      >
        <span>{{ loadError }}</span>
        <button
          type="button"
          class="btn btn-ghost btn-sm"
          @click="loadKeys()"
        >
          重试
        </button>
      </div>
      <template v-else>
        <div class="key-table">
          <EmptyState
            v-if="keys.length === 0"
            text="还没有密钥；用下方表单签发一枚"
          />
          <table
            v-else
            class="table"
          >
            <thead>
              <tr>
                <th>名称</th>
                <th>权限</th>
                <th>设备作用域</th>
                <th>密钥（摘要前 12 位）</th>
                <th>最后使用</th>
                <th>状态</th>
                <th class="col-actions">
                  操作
                </th>
              </tr>
            </thead>
            <tbody>
              <tr
                v-for="key in keys"
                :key="key.id"
              >
                <td>{{ key.name || PLACEHOLDER }}</td>
                <td>
                  <span
                    v-for="scope in key.scopes"
                    :key="scope"
                    class="badge badge-blue"
                  >{{ scopeLabel(scope) }}</span>
                </td>
                <td :title="(key.device_scope ?? []).join(', ')">
                  {{ key.device_scope.includes('*') ? '全部设备' : (key.device_scope || []).length > 0 ? key.device_scope.map(deviceName).join('、') : '无' }}
                </td>
                <td class="mono">
                  {{ key.token_hint }}
                </td>
                <td class="mono">
                  {{ fmtFullDateTime(key.last_used_at) }}
                </td>
                <td>
                  <span
                    class="badge"
                    :class="key.revoked_at ? 'badge-red' : 'badge-green'"
                  >{{ key.revoked_at ? '已吊销' : '在用' }}</span>
                </td>
                <td class="col-actions">
                  <div
                    v-if="!key.revoked_at"
                    class="btn-row"
                  >
                    <button
                      type="button"
                      class="btn btn-ghost btn-sm"
                      @click="
                        editingKey = key;
                        seedKeyForm(key);
                      "
                    >
                      编辑
                    </button>
                    <button
                      type="button"
                      class="btn btn-danger btn-sm"
                      @click="revoke(key)"
                    >
                      吊销
                    </button>
                  </div>
                </td>
              </tr>
            </tbody>
          </table>
        </div>

        <div class="key-form">
          <form @submit.prevent="submitKey">
            <div
              v-if="editingKey"
              class="field"
            >
              <span class="field-label">正在编辑（令牌不变，保存即生效）</span>
              <code class="mono">#{{ editingKey.id }}（{{ editingKey.token_hint }}）</code>
            </div>
            <div class="field">
              <label for="inKeyName">密钥名称（用途）</label>
              <input
                id="inKeyName"
                v-model="keyName"
                type="text"
              >
            </div>
            <div class="field">
              <span class="field-label">权限</span>
              <div class="scope-checks">
                <label
                  v-for="item in scopes"
                  :key="item.scope"
                  class="check-line"
                  :title="item.label"
                >
                  <input
                    type="checkbox"
                    :checked="keyScopes.includes(item.scope)"
                    :disabled="wildcardOn && item.scope !== '*'"
                    @change="toggleScope(item.scope, ($event.target as HTMLInputElement).checked)"
                  >
                  <span>{{ item.label }}</span>
                </label>
              </div>
            </div>
            <div class="field">
              <span class="field-label">设备作用域</span>
              <DeviceScopeEditor
                :devices="devices"
                :model-value="keyDeviceScope"
                @update="keyDeviceScope = $event"
              />
            </div>
            <div class="btn-row">
              <button
                type="submit"
                class="btn btn-sm"
                :disabled="saving || loading || Boolean(loadError)"
              >
                {{ saving ? '正在保存…' : editingKey ? '保存修改' : '签发密钥' }}
              </button>
              <button
                v-if="editingKey"
                type="button"
                class="btn btn-ghost btn-sm"
                @click="
                  exitKeyEdit();
                  seedKeyForm(null);
                "
              >
                取消编辑
              </button>
            </div>
          </form>
          <div
            v-if="showIssued"
            class="field issued"
          >
            <label for="issuedValue">密钥（Authorization: Bearer 用；仅显示一次，确认保存后不再显示）</label>
            <div class="btn-row">
              <input
                id="issuedValue"
                v-model="issuedToken"
                class="mono"
                type="text"
                readonly
              >
              <button
                type="button"
                class="btn btn-ghost btn-sm"
                @click="copyIssued"
              >
                复制
              </button>
            </div>
            <div class="btn-row">
              <button
                type="button"
                class="btn btn-sm"
                @click="
                  showIssued = false;
                  issuedToken = '';
                  toast.show('已确认保存');
                "
              >
                确认已保存
              </button>
            </div>
          </div>
        </div>
      </template>
    </template>
  </div>
</template>

<style scoped>
/* 密钥多时表内滚动：编辑/签发表单不被推到列表底部 */
.key-table {
  max-height: 40vh;
  overflow: auto;
  padding-bottom: var(--sp-2);
}

.key-table table {
  min-width: 860px;
  table-layout: fixed;
}

/* fixed 定宽列内恢复折行：徽章与设备作用域名单在列内折行 */
.key-table td {
  white-space: normal;
}

.key-table th:nth-child(1),
.key-table td:nth-child(1) {
  width: 130px;
}

.key-table th:nth-child(3),
.key-table td:nth-child(3) {
  width: 110px;
}

/* 时间戳跨行比对要完整可读：列宽给足且不换行 */
.key-table th:nth-child(5),
.key-table td:nth-child(5) {
  width: 155px;
  white-space: nowrap;
}

.key-table th:nth-child(6),
.key-table td:nth-child(6) {
  width: 64px;
}

.key-table td .badge {
  margin-right: var(--sp-1);
}

.key-form {
  border-top: 1px dashed var(--border);
  padding-top: var(--sp-3);
  margin-top: var(--sp-3);
}

.scope-checks {
  display: flex;
  flex-wrap: wrap;
  gap: var(--sp-1) var(--sp-3);
}

.check-line {
  display: inline-flex;
  align-items: center;
  gap: var(--sp-1);
  color: var(--dim);
  font-size: var(--fs-small);
  cursor: pointer;
}

.check-line input:disabled + span {
  color: var(--muted);
}

.issued input {
  flex: 1;
  min-width: 0;
}
</style>
