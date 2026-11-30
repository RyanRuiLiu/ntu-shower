import { defineStore } from 'pinia'
import { api } from '@/api'
import { serverNowMs } from '@/api/client'
import type { CommandOutcome } from '@/api/types'
import { COPY, NEED_DEVICE } from '@/shared/copy'
import { outcomeText, problemText } from '@/shared/outcome'
import { useDevicesStore } from '@/stores/devices'
import { WATER_COPY } from '@/features/water/copy'

/** 一块板的状态：waterList 板信息 + F4 B1 配置 + 截断到喷头数的门状态。 */
export interface WaterDoorStatus {
  door_no: number
  status: number
  allopen_s: number
  bath_s: number
}

export interface WaterBoard {
  name?: string
  code?: string
  ip: string
  port: number
  pos: number
  start: number
  count: number
  doors: WaterDoorStatus[]
}

export interface RefreshResult {
  ok: boolean
  message: string
}

/**
 * 水控板状态的唯一一份缓存。
 *
 * 只缓存最近一次 water.status 的结果；`forDevice` 按当前选中设备判定归属，
 * 换设备后旧结果自动失效，不跨设备复用。
 */
export const useWaterStore = defineStore('water', {
  state: () => ({
    deviceId: '',
    at: '',
    boards: [] as WaterBoard[],
    error: '',
    loading: false,
  }),
  getters: {
    /** 当前设备的水控状态；未刷新或属于别的设备时返回 null。 */
    forCurrentDevice(state): { boards: WaterBoard[]; at: string } | null {
      const devices = useDevicesStore()
      return state.deviceId === devices.deviceId && state.at
        ? { boards: state.boards, at: state.at }
        : null
    },
  },
  actions: {
    /** 逻辑门号 → 板 + 板内门；只查当前设备最近一次刷新。 */
    doorFor(doorNo: number): { board: WaterBoard; door: WaterDoorStatus } | null {
      const current = this.forCurrentDevice
      if (!current) return null
      for (const board of current.boards) {
        const door = (board.doors ?? []).find((item) => item.door_no === doorNo)
        if (door) return { board, door }
      }
      return null
    },
    async refresh(deviceId?: string): Promise<RefreshResult> {
      const devices = useDevicesStore()
      const id = deviceId ?? devices.deviceId
      if (!id) return { ok: false, message: NEED_DEVICE }
      if (this.loading && this.deviceId === id) return { ok: false, message: WATER_COPY.refreshing }
      this.deviceId = id
      this.loading = true
      this.error = ''
      try {
        const result = await api.waterStatus(id)
        if (id !== devices.deviceId) return { ok: false, message: COPY.deviceSwitched }
        if (result.status !== 'ok') {
          const message = outcomeText(result)
          this.error = message
          this.at = ''
          this.boards = []
          return { ok: false, message }
        }
        const boards = (result.data?.boards ?? []) as WaterBoard[]
        this.boards = boards
        this.at = new Date(serverNowMs()).toISOString()
        this.error = ''
        return { ok: true, message: WATER_COPY.refreshed(boards.length) }
      } catch (error) {
        if (id !== devices.deviceId) return { ok: false, message: COPY.deviceSwitched }
        const message = problemText(error)
        this.error = message
        this.at = ''
        this.boards = []
        return { ok: false, message }
      } finally {
        this.loading = false
      }
    },
    async open(doorNo: number): Promise<RefreshResult & { status?: number }> {
      return this.control('open', doorNo)
    },
    async close(doorNo: number): Promise<RefreshResult & { status?: number }> {
      return this.control('close', doorNo)
    },
    /** 授权/断水后重读状态，把"按钮还差一步"这类差别说出来。 */
    async control(action: 'open' | 'close', doorNo: number): Promise<RefreshResult & { status?: number }> {
      const devices = useDevicesStore()
      const id = devices.deviceId
      try {
        const result =
          action === 'open'
            ? await api.waterOpen(id, doorNo)
            : await api.waterClose(id, doorNo)
        if (id !== devices.deviceId) return { ok: false, message: COPY.deviceSwitched }
        if (result.status !== 'ok') return { ok: false, message: outcomeText(result as CommandOutcome) }
        await this.refresh(id)
        const found = this.doorFor(doorNo)
        return { ok: true, message: WATER_COPY.refreshing, status: found?.door.status }
      } catch (error) {
        return { ok: false, message: problemText(error) }
      }
    },
  },
})
