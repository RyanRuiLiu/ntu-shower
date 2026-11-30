<script setup lang="ts">
import { nextTick, onMounted, ref, useTemplateRef, watch } from 'vue'
import { useRoute } from 'vue-router'
import AppModal from '@/components/AppModal.vue'
import AppToast from '@/components/AppToast.vue'
import AppTopbar from '@/components/AppTopbar.vue'
import { ApiError } from '@/api/client'
import { COPY } from '@/shared/copy'
import { useDevicesStore } from '@/stores/devices'
import { useDoorsStore } from '@/stores/doors'
import { useSessionStore } from '@/stores/session'
import { useStreamStore } from '@/stores/stream'
import { useToastStore } from '@/stores/toast'

const session = useSessionStore()
const devices = useDevicesStore()
const doors = useDoorsStore()
const toast = useToastStore()
const route = useRoute()
const loginDialog = useTemplateRef<HTMLDialogElement>('loginDialog')

const username = ref('')
const password = ref('')
const loginError = ref('')
const submitting = ref(false)

function openLogin() {
  loginError.value = ''
  loginDialog.value?.showModal()
  // 焦点直接落在用户名：打开即输入，不用多敲一次 Tab
  void nextTick(() => document.getElementById('loginUser')?.focus())
}

async function submitLogin() {
  if (submitting.value) return
  submitting.value = true
  loginError.value = ''
  try {
    await session.login(username.value.trim(), password.value)
    loginDialog.value?.close()
    username.value = ''
    password.value = ''
  } catch (error) {
    loginError.value = error instanceof ApiError ? error.message : String(error)
  } finally {
    submitting.value = false
  }
}

/** 有效会话掉了才打断：toast 说明原因，并打开登录框接住接下来的操作。 */
watch(
  () => session.expiredCount,
  (count) => {
    if (count > 0) {
      toast.show(COPY.sessionExpired, 'error')
      openLogin()
    }
  },
)

/**
 * 设备上下文的两条从属数据随选择变化：喷头现态（公开）与当前设备的运维档案（admin）。
 * 放在 App 层而不是各页面里：顶栏切设备在任何页面都可用，页面内的 watcher 会漏掉
 * 「在别的页面切完再回来」的路径。
 */
watch(
  () => devices.deviceId,
  (deviceId) => {
    if (!deviceId) return
    void doors.refresh().catch(() => {})
    if (session.active) void devices.refreshCurrentRuntime().catch(() => {})
  },
  { immediate: true },
)

/** 会话建立或恢复后补当前设备档案；全量档案由设备页按需装载。 */
watch(
  () => session.active,
  (active) => {
    if (active) void devices.refreshCurrentRuntime().catch(() => {})
  },
)

onMounted(async () => {
  session.listen()
  await session.ensureReady()
  // 公开数据对访客同样装载；运维档案按会话与设备选择由上方 watcher 装载
  await devices.refresh().catch(() => {})
  useStreamStore().start()
})
</script>

<template>
  <template v-if="session.ready">
    <AppTopbar @login="openLogin" />

    <main
      class="content"
      :class="{ flush: route.meta.flush }"
    >
      <RouterView />
    </main>

    <AppToast />
    <AppModal />

    <dialog ref="loginDialog">
      <div class="dialog-title">
        登录
      </div>
      <form @submit.prevent="submitLogin">
        <div class="field">
          <label for="loginUser">用户名</label>
          <input
            id="loginUser"
            v-model="username"
            type="text"
            autocomplete="username"
            required
          >
        </div>
        <div class="field">
          <label for="loginPassword">口令</label>
          <input
            id="loginPassword"
            v-model="password"
            type="password"
            autocomplete="current-password"
            required
          >
        </div>
        <p
          v-if="loginError"
          class="field-error"
          role="alert"
        >
          {{ loginError }}
        </p>
        <!-- 主操作居右（对话框的终端位置），取消在其左 -->
        <div class="btn-row">
          <button
            type="button"
            class="btn btn-ghost"
            @click="loginDialog?.close()"
          >
            取消
          </button>
          <button
            type="submit"
            class="btn"
            :disabled="submitting"
          >
            登录
          </button>
        </div>
      </form>
    </dialog>
  </template>
</template>
