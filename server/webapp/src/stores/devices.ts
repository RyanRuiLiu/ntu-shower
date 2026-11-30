import { defineStore } from 'pinia'
import { api } from '@/api'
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
  }),
  getters: {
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
     */
    async refreshRuntime(): Promise<boolean> {
      try {
        this.runtime = await Promise.all(this.devices.map((item) => api.deviceRuntime(item.device_id)))
      } catch (error) {
        const status = (error as { status?: number }).status
        if (status === 401 || status === 403) {
          this.runtime = []
          return false
        }
        throw error
      }
      return true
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
