<script setup lang="ts">
/** 应用外壳：顶栏、路由页面与全局模态、通知的装配点。 */
import { onMounted, watch } from 'vue'
import { useRoute } from 'vue-router'
import AppModal from '@/components/AppModal.vue'
import AppToast from '@/components/AppToast.vue'
import AppTopbar from '@/components/AppTopbar.vue'
import { COPY } from '@/shared/copy'
import { problemText } from '@/shared/outcome'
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

/** 有效会话过期时提示重新登录，登录入口位于顶栏。 */
watch(
  () => session.expiredCount,
  (count) => {
    if (count > 0) toast.show(COPY.sessionExpired, 'error')
  },
)

/** 初始装配完成前设备选择变化由装配流程统一处理，避免重复拉取。 */
let contextReady = false

function refreshDeviceContext() {
  const deviceId = devices.deviceId
  if (!deviceId) {
    // 没有设备时喷头状态没有可查对象：结束加载态，使概览显示空态而非永久加载。
    doors.setAll([])
    return
  }
  void doors.refresh().catch(() => {})
  if (session.canAccess(['device:read']) && session.inDeviceScope(deviceId)) {
    void devices.refreshCurrentRuntime().catch(() => {})
  }
}

/**
 * 挂载于 App 层而非各页面，因为顶栏可在任意页面切换设备；页面内 watcher 会遗漏
 * 在别的页面切换后再返回的路径。
 */
watch(
  () => devices.deviceId,
  () => {
    if (contextReady) refreshDeviceContext()
  },
)

/** 会话建立或恢复后补当前设备档案；全量档案由设备页按需装载。 */
watch(
  () => session.active,
  (active) => {
    if (contextReady && active) refreshDeviceContext()
  },
)

onMounted(async () => {
  session.listen()
  await session.ensureReady()
  // 公开数据对访客同样装载；运维档案由 refreshDeviceContext 按会话与设备范围装载
  try {
    await devices.refresh()
  } catch (error) {
    // 设备清单是喷头状态的取数前提：清单失败时使概览显示可重试错误，而非停留在加载中。
    doors.fail(problemText(error))
    contextReady = true
    useStreamStore().start()
    return
  }
  contextReady = true
  refreshDeviceContext()
  useStreamStore().start()
})
</script>

<template>
  <template v-if="session.ready">
    <AppTopbar />

    <main class="content" :class="{ flush: route.meta.flush }">
      <RouterView />
    </main>

    <AppToast />
    <AppModal />
  </template>
</template>
