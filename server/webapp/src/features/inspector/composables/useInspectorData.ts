import { computed, ref, type Ref } from 'vue'
import { api } from '@/api'
import { outcomeText, problemText } from '@/shared/outcome'
import { useDevicesStore } from '@/stores/devices'
import { useToastStore } from '@/stores/toast'
import { boundsOf, parseTree, type NodeBounds, type UiNode } from '../utils/tree'

/**
 * 界面检视的数据面：截图、界面树，以及操作后的自动重取。
 *
 * 画面与树是两份状态，但刷新必须成对：只刷一边会看到不匹配的两份状态。
 * 单飞加尾随合并，连点只补一轮。
 */
export function useInspectorData(autoCapture: Ref<boolean>, autoTree: Ref<boolean>) {
  const devices = useDevicesStore()
  const toast = useToastStore()

  const imageUrl = ref<string | null>(null)
  const deviceWidth = ref(0)
  const deviceHeight = ref(0)
  const nodes = ref<UiNode[]>([])
  const selectedIndex = ref(-1)
  const treeLoaded = ref(false)
  const capturing = ref(false)
  const treeBusy = ref(false)

  const selectedNode = computed(() => (selectedIndex.value >= 0 ? nodes.value[selectedIndex.value] : null))
  const highlight = computed<NodeBounds | null>(() => {
    const box = selectedNode.value ? boundsOf(selectedNode.value) : null
    return box && deviceWidth.value > 0 ? box : null
  })

  async function capture() {
    const deviceId = devices.deviceId
    if (!deviceId || capturing.value) return
    capturing.value = true
    try {
      const result = await api.capture(deviceId)
      if (deviceId !== devices.deviceId) return
      const image = typeof result.data?.image_base64 === 'string' ? result.data.image_base64 : null
      if (result.status !== 'ok' || !image) {
        toast.show(outcomeText(result), 'error')
        return
      }
      imageUrl.value = `data:image/jpeg;base64,${image}`
      // 设备分辨率取自图片原始像素：坐标换算与覆盖层定位的基准
      const probe = new Image()
      probe.onload = () => {
        if (deviceId !== devices.deviceId) return
        deviceWidth.value = probe.naturalWidth
        deviceHeight.value = probe.naturalHeight
      }
      probe.onerror = () => toast.show('画面解码失败', 'error')
      probe.src = imageUrl.value
    } catch (error) {
      if (deviceId !== devices.deviceId) return
      toast.show(problemText(error), 'error')
    } finally {
      capturing.value = false
    }
  }

  async function refreshTree() {
    const deviceId = devices.deviceId
    if (!deviceId || treeBusy.value) return
    treeBusy.value = true
    try {
      const result = await api.dumpTree(deviceId)
      if (deviceId !== devices.deviceId) return
      const xml = typeof result.data?.xml === 'string' ? result.data.xml : null
      if (result.status !== 'ok' || !xml) {
        toast.show(outcomeText(result), 'error')
        return
      }
      nodes.value = parseTree(xml)
      // 默认选中根节点：属性面板从进入起就是满的，不出现"先选再看"的空档
      selectedIndex.value = nodes.value.length > 0 ? 0 : -1
      treeLoaded.value = true
    } catch (error) {
      if (deviceId !== devices.deviceId) return
      toast.show(problemText(error), 'error')
    } finally {
      treeBusy.value = false
    }
  }

  let refreshInFlight = false
  let refreshPending = false

  async function refreshBoth() {
    if (!autoCapture.value && !autoTree.value) return
    if (refreshInFlight) {
      refreshPending = true
      return
    }
    refreshInFlight = true
    try {
      await Promise.all([autoCapture.value && capture(), autoTree.value && refreshTree()].filter(Boolean))
    } finally {
      refreshInFlight = false
      if (refreshPending) {
        refreshPending = false
        void refreshBoth()
      }
    }
  }

  /** 操作改变了界面才重取：failed/rejected 未落到界面，timeout 结果未知照旧重取。 */
  async function act(result: { status: string }) {
    if (result.status === 'ok' || result.status === 'timeout') await refreshBoth()
  }

  /** 切设备只清空上一台的画面与树；采集由按钮触发，不在进页时自动请求。 */
  function resetData() {
    imageUrl.value = null
    deviceWidth.value = 0
    deviceHeight.value = 0
    nodes.value = []
    selectedIndex.value = -1
    treeLoaded.value = false
  }

  return {
    imageUrl,
    deviceWidth,
    deviceHeight,
    nodes,
    selectedIndex,
    treeLoaded,
    capturing,
    treeBusy,
    selectedNode,
    highlight,
    capture,
    refreshTree,
    act,
    resetData,
  }
}
