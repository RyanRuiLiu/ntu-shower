import { defineStore } from 'pinia'
import type { DoorView } from '@/api/types'
import { useDevicesStore } from './devices'
import { useDoorsStore } from './doors'

const RECONNECT_MS = 3000

/** 服务端推送的载荷形状（WS 帧不在 OpenAPI 里，这里是对端契约）。 */
type DoorUpdate = { device_id: string; doors: DoorView[] }
type DeviceUpdate = { device_id: string; name: string; online: boolean }

/**
 * 实时通道：一条单向 WS，推送 door.update 与 device.update。
 *
 * 客户端不发任何帧；断线后固定间隔重连，连上的第一件事是重拉权威数据
 * （推送不含断线窗口内错过的状态）。
 */
export const useStreamStore = defineStore('stream', {
  state: () => ({
    connected: false,
  }),
  actions: {
    start() {
      if (socket || reconnectTimer !== undefined) return
      this.connect()
    },
    stop() {
      clearTimeout(reconnectTimer)
      reconnectTimer = undefined
      clearTimeout(syncRetryTimer)
      syncRetryTimer = undefined
      socket?.close()
      socket = null
    },
    connect() {
      clearTimeout(reconnectTimer)
      reconnectTimer = undefined
      const scheme = location.protocol === 'https:' ? 'wss:' : 'ws:'
      socket = new WebSocket(`${scheme}//${location.host}/api/v1/stream`)
      socket.onopen = () => {
        this.connected = true
        this.syncAuthoritative()
      }
      socket.onmessage = (event) => {
        try {
          this.handle(JSON.parse(event.data) as { type: string; payload: unknown })
        } catch {
          // 解析失败说明协议对不上了，不是能忽略的小事
          console.error('推送消息解析失败', event.data)
        }
      }
      socket.onclose = () => {
        this.connected = false
        socket = null
        reconnectTimer = setTimeout(() => this.connect(), RECONNECT_MS)
      }
      socket.onerror = () => {
        this.connected = false
      }
    },
    handle(message: { type: string; payload: unknown }) {
      const devices = useDevicesStore()
      const doors = useDoorsStore()
      if (message.type === 'door.update') {
        const payload = message.payload as DoorUpdate
        if (payload.device_id === devices.deviceId) doors.setAll(payload.doors)
        return
      }
      if (message.type === 'device.update') {
        devices.applyUpdate(message.payload as DeviceUpdate)
      }
    },
    /** 连上即重拉权威数据；设备清单的拉取失败按重连间隔补试，成功即止——
     *  清单没有别的失败出口，静默失败会让选择器空转成"暂无设备接入"。 */
    syncAuthoritative() {
      void useDoorsStore().refresh().catch(() => {})
      const devices = useDevicesStore()
      devices
        .refresh()
        .then(() => {
          clearTimeout(syncRetryTimer)
          syncRetryTimer = undefined
        })
        .catch(() => {
          clearTimeout(syncRetryTimer)
          syncRetryTimer = setTimeout(() => this.syncAuthoritative(), RECONNECT_MS)
        })
    },
  },
})

let socket: WebSocket | null = null
let reconnectTimer: ReturnType<typeof setTimeout> | undefined
let syncRetryTimer: ReturnType<typeof setTimeout> | undefined
