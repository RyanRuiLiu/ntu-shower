import { defineStore } from 'pinia'
import { api } from '@/api'
import type { DoorView } from '@/api/types'
import { useDevicesStore } from './devices'

/**
 * 当前选中设备的喷头现态。在线标志不在门域数据里，取自设备清单的
 * `currentDevice`——同一事实只有一个来源。
 *
 * 面的三态由 `status` 承载：loading（首装中）/ ready / error——空数组本身
 * 不区分"还没装上"与"装上了但没有"，视图因此不会把加载失败画成空态。
 */
export const useDoorsStore = defineStore('doors', {
  state: () => ({
    doors: [] as DoorView[],
    online: false,
    status: 'loading' as 'loading' | 'ready' | 'error',
    errorText: '',
  }),
  actions: {
    setAll(doors: DoorView[]) {
      this.doors = doors
      this.status = 'ready'
      this.errorText = ''
      this.setOnline(Boolean(useDevicesStore().currentDevice?.online))
    },
    setOnline(online: boolean) {
      this.online = online
    },
    fail(message: string) {
      this.status = 'error'
      this.errorText = message
    },
    /** 拉一次当前设备的现态；等待期间用户切了设备，慢响应不覆盖新选择。 */
    async refresh() {
      const devices = useDevicesStore()
      const id = devices.deviceId
      try {
        const doors = await api.doors(id || undefined)
        if (devices.deviceId === id) this.setAll(doors)
      } catch (error) {
        if (devices.deviceId === id) {
          const message = error instanceof Error ? error.message : String(error)
          this.fail(message)
        }
        throw error
      }
    },
  },
})
