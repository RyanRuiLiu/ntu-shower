/** 设备目录与运维档案：两份清单、当前选中设备与推送合并。 */
import { defineStore } from 'pinia'
import { api } from '@/api'
import { statusOf } from '@/api/client'
import { problemText } from '@/shared/outcome'
import type { DeviceListItem, DeviceRecord } from '@/api/types'

const DEVICE_KEY = 'ntu-shower.device'

/**
 * 设备状态的两份档案各司其职：
 *
 * - `devices`：精简清单（公开端点），设备选择器与公开视图用；
 * - `runtime`：运维档案（admin），诊断与管理面用；未登录时为空数组。
 *
 * `device.update` 推送同时改两份里属于该设备的那条，顶栏与各页才会一致。
 */
export const useDevicesStore = defineStore('devices', {
  state: () => ({
    devices: [] as DeviceListItem[],
    runtime: [] as DeviceRecord[],
    deviceId: localStorage.getItem(DEVICE_KEY) || '',
    /** 运维档案的面三态：档案表据此区分"还没装上"与"装上了但没有"。 */
    runtimeStatus: 'loading' as 'loading' | 'ready' | 'error',
    runtimeError: '',
    /** 单台设备档案读取失败：其余设备的档案仍可用。 */
    runtimeFailures: [] as { device_id: string; message: string }[],
  }),
  getters: {
    devicesById(state): Map<string, DeviceListItem> {
      return new Map(state.devices.map((item) => [item.device_id, item]))
    },
    currentDevice(state): DeviceListItem | null {
      return state.devices.find((item) => item.device_id === state.deviceId) ?? null
    },
    currentRuntime(state): DeviceRecord | null {
      return state.runtime.find((item) => item.device_id === state.deviceId) ?? null
    },
  },
  actions: {
    remember() {
      if (this.deviceId) localStorage.setItem(DEVICE_KEY, this.deviceId)
      else localStorage.removeItem(DEVICE_KEY)
    },
    /** 只在"还没选"或"选中设备已消失"时改选择，不顶掉用户正看着的设备。 */
    async refresh() {
      const devices = await api.devices()
      const previous = this.deviceId
      this.devices = devices
      const known = devices.some((item) => item.device_id === previous)
      this.deviceId = known ? previous : (devices[0]?.device_id ?? '')
      if (this.deviceId !== previous) this.remember()
    },
    /**
     * 运维档案整表装载（admin）。未登录或已过期（401/403）清空并返回 false：
     * 管理数据的缺失不打断公开视图，登录由顶栏主动发起。
     *
     * `deviceIds` 指定本次装载的设备；缺省时装载公开清单中的全部设备。
     * 清单尚未到达时先补一次，调用方不再关心顺序。
     */
    async refreshRuntime(deviceIds?: string[]): Promise<boolean> {
      this.runtimeStatus = 'loading'
      this.runtimeError = ''
      this.runtimeFailures = []
      try {
        if (this.devices.length === 0) await this.refresh()
        const ids = deviceIds ?? this.devices.map((item) => item.device_id)
        if (ids.length === 0) {
          this.runtime = []
          this.runtimeFailures = []
          this.runtimeStatus = 'ready'
          this.runtimeError = ''
          return true
        }
        const results = await Promise.allSettled(ids.map((deviceId) => api.deviceRuntime(deviceId)))
        const records: DeviceRecord[] = []
        const failures: { device_id: string; message: string }[] = []
        let unauthorized = 0
        results.forEach((result, index) => {
          const deviceId = ids[index] ?? ''
          if (result.status === 'fulfilled') {
            records.push(result.value)
            return
          }
          const status = statusOf(result.reason)
          if (status === 401 || status === 403) unauthorized += 1
          failures.push({ device_id: deviceId, message: problemText(result.reason) })
        })
        if (records.length === 0 && failures.length > 0 && unauthorized === failures.length) {
          this.runtime = []
          this.runtimeStatus = 'ready'
          return false
        }
        this.runtime = records
        this.runtimeFailures = failures
        this.runtimeStatus = records.length > 0 ? 'ready' : 'error'
        this.runtimeError = records.length > 0 ? '' : (failures[0]?.message ?? '')
        return failures.length === 0
      } catch (error) {
        this.runtimeStatus = 'error'
        this.runtimeError = problemText(error)
        throw error
      }
    },
    /**
     * 当前设备的运维档案（admin）。概览与顶栏只需要这一条；全量由设备页取。
     * 读取失败只让浮层回落占位符：管理数据的缺失不打断公开视图。
     */
    async refreshCurrentRuntime(): Promise<void> {
      const deviceId = this.deviceId
      if (!deviceId) return
      try {
        const record = await api.deviceRuntime(deviceId)
        if (deviceId !== this.deviceId) return
        const index = this.runtime.findIndex((item) => item.device_id === deviceId)
        if (index === -1) this.runtime.push(record)
        else this.runtime[index] = record
      } catch {
        // 会话失效由客户端的 401 广播处理；其余失败由设备信息浮层显示占位符
      }
    },
    selectDevice(deviceId: string) {
      if (this.deviceId === deviceId) return
      this.deviceId = deviceId
      this.remember()
    },
    /** 收到 device.update（精简载荷）：两份状态里属于该设备的那条同步改。 */
    applyUpdate(record: { device_id: string; name: string; online: boolean }) {
      const summary = this.devices.find((item) => item.device_id === record.device_id)
      if (summary) {
        summary.name = record.name
        summary.online = record.online
      } else {
        this.devices.push({
          device_id: record.device_id,
          name: record.name,
          online: record.online,
          retired: false,
          actions: [],
        })
      }
      const runtime = this.runtime.find((item) => item.device_id === record.device_id)
      if (runtime) {
        runtime.name = record.name
        runtime.online = record.online
      }
    },
  },
})
