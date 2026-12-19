/** 登录会话：登录态、用户信息、初始校准与过期广播。 */
import { defineStore } from 'pinia'
import { api } from '@/api'
import { onUnauthorized } from '@/api/client'
import type { DeviceScopeView } from '@/api/types'
import { useDevicesStore } from './devices'

let readyPromise: Promise<void> | null = null

/**
 * 会话：登录态与项目权限集合是全局的单一事实。
 *
 * `active` 只由这里的动作翻转——HTTP 客户端在 401 时广播（`listen` 注册）；
 * `permissions` 由服务端从项目成员角色聚合后返回，视图通过 `canAccess` 判定
 * 管理面可见性；最终授权仍由服务端 OPA 策略判定。
 */
export const useSessionStore = defineStore('session', {
  state: () => ({
    active: false,
    subject: '',
    subjectType: '',
    username: '',
    name: '',
    roles: [] as string[],
    permissions: [] as string[],
    deviceScope: { all_devices: false, device_ids: [] } as DeviceScopeView,
    /** 初始校准是否完成：完成前导航与守卫都不渲染，避免按未定状态闪现。 */
    ready: false,
    /** 有效会话过期的次数（0 = 未发生）。App 监听它引导重新登录；
     *  访客自身的 401 不计数——只有"曾登录过"的会话掉了才值得打断。 */
    expiredCount: 0,
  }),
  getters: {
    guest: (state) => state.ready && !state.active,
    canAccess:
      (state) =>
      (required: string[]): boolean =>
        required.every((permission) => state.permissions.includes(permission)),
    inDeviceScope:
      (state) =>
      (deviceId: string): boolean =>
        Boolean(deviceId) &&
        (state.deviceScope.all_devices || state.deviceScope.device_ids.includes(deviceId)),
  },
  actions: {
    /** 挂接 HTTP 客户端的 401 广播；App 装配时调用一次。 */
    listen() {
      onUnauthorized(() => {
        this.expire()
      })
    },
    expire() {
      if (!this.active) return
      this.active = false
      this.clearIdentity()
      this.expiredCount += 1
      // 运维档案随会话一起失效：不能让管理面数据（水控行等）留在访客视图里
      useDevicesStore().runtime = []
      useDevicesStore().runtimeFailures = []
    },
    clearIdentity() {
      this.subject = ''
      this.subjectType = ''
      this.username = ''
      this.name = ''
      this.roles = []
      this.permissions = []
      this.deviceScope = { all_devices: false, device_ids: [] }
    },
    /**
     * 校准登录态并只做一次；路由守卫与装配都等它——守卫拿到的必须是
     * 最终登录态，而不是校准完成前的中间值。
     */
    ensureReady(): Promise<void> {
      readyPromise ??= this.init()
      return readyPromise
    },
    async init() {
      try {
        const me = await api.me()
        this.subject = me.subject
        this.subjectType = me.subject_type
        this.username = me.username
        this.name = me.name
        this.roles = me.roles
        this.permissions = me.permissions
        this.deviceScope = {
          all_devices: me.device_scope.all_devices,
          device_ids: [...me.device_scope.device_ids],
        }
        this.active = true
      } catch {
        this.active = false
        this.clearIdentity()
      } finally {
        this.ready = true
      }
    },
    /** 跳转到 Casdoor 登录入口，携带当前哈希路由作为登录后回跳地址。 */
    login() {
      const hash = window.location.hash
      const next = hash.startsWith('#/') ? `/${hash}` : '/'
      window.location.assign(`/api/v1/auth/login?next=${encodeURIComponent(next)}`)
    },
    /** 跳转到服务端注销入口。 */
    logout() {
      window.location.assign('/api/v1/auth/logout')
    },
  },
})
