/** API 面：视图只经这里出网，路径与参数由生成类型约束。 */
import { client, unwrap } from './client'
import type {
  ConfigSpecCatalog,
  ConfigValue,
  DeviceConfigUpdateResult,
  DeviceConfigView,
  DeviceListItem,
  DeviceRecord,
  DoorEventKind,
  DoorView,
  GlobalConfigUpdateResult,
  GlobalConfigView,
  KeyIssueResult,
  KeyView,
  LinkEventRow,
  MeView,
  OtaInstallRow,
  ReleaseRecord,
  UiInputChannel,
  UserCatalogView,
  UserKeysView,
  UserView,
  UiKey,
  UiTouchRequest,
  TimeWindow,
  VoiceSegment,
  VoiceAssetView,
  VoiceDeliveryView,
  VoicePreviewView,
  VoicePushView,
  VoiceRuleView,
  VoiceSpecView,
  VoiceStatusView,
} from './types'

/** 规则保存/更新的载荷：事件与时段取登记表词表，分段形状与 OpenAPI 一致。 */
export interface VoiceRulePayload {
  devices: string[]
  certs: string[]
  events: DoorEventKind[]
  time_windows: TimeWindow[]
  segments: VoiceSegment[]
  volume: number
  enabled: boolean
  exempt_cert_nos: string[]
}

interface VoicePreviewBody {
  segments: VoiceSegment[]
  event: DoorEventKind
  cert_no: string
  door_no: number
}

type Query = Record<string, string | number | undefined>

export const api = {
  async me(): Promise<MeView> {
    return unwrap(client.GET('/api/v1/users/me'))
  },

  async login(username: string, password: string): Promise<void> {
    await unwrap(client.POST('/api/v1/auth/login', { body: { username, password } }))
  },

  async logout(): Promise<void> {
    await unwrap(client.POST('/api/v1/auth/logout'))
  },

  async doors(deviceId?: string): Promise<DoorView[]> {
    return unwrap(
      client.GET('/api/v1/doors', { params: { query: deviceId ? { device_id: deviceId } : {} } }),
    )
  },

  async devices(): Promise<DeviceListItem[]> {
    return unwrap(client.GET('/api/v1/devices'))
  },

  async deviceRuntime(deviceId: string): Promise<DeviceRecord> {
    return unwrap(
      client.GET('/api/v1/devices/{device_id}', { params: { path: { device_id: deviceId } } }),
    )
  },

  async waterStatus(deviceId: string) {
    return unwrap(
      client.GET('/api/v1/devices/{device_id}/water', {
        params: { path: { device_id: deviceId } },
      }),
    )
  },

  async photo(deviceId: string) {
    return unwrap(
      client.POST('/api/v1/devices/{device_id}/photo', {
        params: { path: { device_id: deviceId } },
      }),
    )
  },

  async assign(deviceId: string, body: { door_no: number; cert_no: string; password: string }) {
    return unwrap(
      client.POST('/api/v1/devices/{device_id}/assign', {
        params: { path: { device_id: deviceId } },
        body,
      }),
    )
  },

  async settle(deviceId: string, body: { cert_no: string; password: string }) {
    return unwrap(
      client.POST('/api/v1/devices/{device_id}/settle', {
        params: { path: { device_id: deviceId } },
        body,
      }),
    )
  },

  // ── 设备档案与远程命令 ──
  async patchDevice(
    deviceId: string,
    body: { name?: string; trusted?: boolean; retired?: boolean },
  ) {
    return unwrap(
      client.PATCH('/api/v1/devices/{device_id}', {
        params: { path: { device_id: deviceId } },
        body,
      }),
    )
  },

  async saveDeviceOrder(order: string[]) {
    return unwrap(client.PATCH('/api/v1/devices', { body: { order } }))
  },

  async deviceLogs(deviceId: string, kind: 'device' | 'crash' | 'ota') {
    return unwrap(
      client.GET('/api/v1/devices/{device_id}/logs', {
        params: { path: { device_id: deviceId }, query: { kind } },
      }),
    )
  },

  async deviceLogLive(deviceId: string, kind: 'device' | 'crash' | 'ota') {
    return unwrap(
      client.GET('/api/v1/devices/{device_id}/logs/live', {
        params: { path: { device_id: deviceId }, query: { kind } },
      }),
    )
  },

  async exec(deviceId: string, command: string) {
    return unwrap(
      client.POST('/api/v1/devices/{device_id}/exec', {
        params: { path: { device_id: deviceId } },
        body: { command },
      }),
    )
  },

  async appRestart(deviceId: string) {
    return unwrap(
      client.POST('/api/v1/devices/{device_id}/restart-app', {
        params: { path: { device_id: deviceId } },
      }),
    )
  },

  async reboot(deviceId: string) {
    return unwrap(
      client.POST('/api/v1/devices/{device_id}/reboot', {
        params: { path: { device_id: deviceId } },
      }),
    )
  },

  async bathRestart(deviceId: string) {
    return unwrap(
      client.POST('/api/v1/devices/{device_id}/restart-bath', {
        params: { path: { device_id: deviceId } },
      }),
    )
  },

  async clockSet(deviceId: string, datetime: string) {
    return unwrap(
      client.POST('/api/v1/devices/{device_id}/clock-set', {
        params: { path: { device_id: deviceId } },
        body: { datetime },
      }),
    )
  },

  // ── 界面检视 ──
  async capture(deviceId: string) {
    return unwrap(
      client.POST('/api/v1/devices/{device_id}/capture', {
        params: { path: { device_id: deviceId } },
      }),
    )
  },

  async dumpTree(deviceId: string) {
    return unwrap(
      client.POST('/api/v1/devices/{device_id}/ui-dump', {
        params: { path: { device_id: deviceId } },
      }),
    )
  },

  async uiTouch(deviceId: string, body: UiTouchRequest) {
    return unwrap(
      client.POST('/api/v1/devices/{device_id}/ui-touch', {
        params: { path: { device_id: deviceId } },
        body,
      }),
    )
  },

  async uiKey(deviceId: string, key: UiKey) {
    return unwrap(
      client.POST('/api/v1/devices/{device_id}/ui-key', {
        params: { path: { device_id: deviceId } },
        body: { key },
      }),
    )
  },

  async uiInput(deviceId: string, text: string, channel: UiInputChannel) {
    return unwrap(
      client.POST('/api/v1/devices/{device_id}/ui-input', {
        params: { path: { device_id: deviceId } },
        body: { text, channel },
      }),
    )
  },

  async freelist(deviceId: string) {
    return unwrap(
      client.GET('/api/v1/devices/{device_id}/freelist', {
        params: { path: { device_id: deviceId } },
      }),
    )
  },

  async saveFreelist(deviceId: string, students: string[]) {
    return unwrap(
      client.PUT('/api/v1/devices/{device_id}/freelist', {
        params: { path: { device_id: deviceId } },
        body: { students },
      }),
    )
  },

  // ── 调试桥 ──
  async bridgeStatus(deviceId: string) {
    return unwrap(
      client.GET('/api/v1/devices/{device_id}/bridge', {
        params: { path: { device_id: deviceId } },
      }),
    )
  },

  async bridgeOpen(deviceId: string) {
    return unwrap(
      client.POST('/api/v1/devices/{device_id}/bridge/open', {
        params: { path: { device_id: deviceId } },
      }),
    )
  },

  async bridgeClose(deviceId: string) {
    return unwrap(
      client.POST('/api/v1/devices/{device_id}/bridge/close', {
        params: { path: { device_id: deviceId } },
      }),
    )
  },

  // ── 今晚延长服务 ──
  async holdStatus(deviceId: string) {
    return unwrap(
      client.GET('/api/v1/devices/{device_id}/hold', { params: { path: { device_id: deviceId } } }),
    )
  },

  async hold(deviceId: string) {
    return unwrap(
      client.POST('/api/v1/devices/{device_id}/hold', {
        params: { path: { device_id: deviceId } },
      }),
    )
  },

  async resume(deviceId: string) {
    return unwrap(
      client.POST('/api/v1/devices/{device_id}/resume', {
        params: { path: { device_id: deviceId } },
      }),
    )
  },

  async waterOpen(deviceId: string, doorNo: number) {
    return unwrap(
      client.POST('/api/v1/devices/{device_id}/water/open', {
        params: { path: { device_id: deviceId } },
        body: { door_no: doorNo },
      }),
    )
  },

  async waterClose(deviceId: string, doorNo: number) {
    return unwrap(
      client.POST('/api/v1/devices/{device_id}/water/close', {
        params: { path: { device_id: deviceId } },
        body: { door_no: doorNo },
      }),
    )
  },

  // ── 配置 ──
  async configSpec(): Promise<ConfigSpecCatalog> {
    return unwrap(client.GET('/api/v1/config/spec'))
  },

  async globalConfig(): Promise<GlobalConfigView> {
    return unwrap(client.GET('/api/v1/config'))
  },

  async saveGlobalConfig(config: Record<string, ConfigValue>): Promise<GlobalConfigUpdateResult> {
    return unwrap(client.PUT('/api/v1/config', { body: { config } }))
  },

  async deviceConfig(deviceId: string): Promise<DeviceConfigView> {
    return unwrap(
      client.GET('/api/v1/devices/{device_id}/config', {
        params: { path: { device_id: deviceId } },
      }),
    )
  },

  async saveDeviceConfig(
    deviceId: string,
    config: Record<string, ConfigValue>,
  ): Promise<DeviceConfigUpdateResult> {
    return unwrap(
      client.PUT('/api/v1/devices/{device_id}/config', {
        params: { path: { device_id: deviceId } },
        body: { config },
      }),
    )
  },

  // ── 语音播报 ──
  async voiceSpec(): Promise<VoiceSpecView> {
    return unwrap(client.GET('/api/v1/voice/spec'))
  },

  async voiceStatus(): Promise<VoiceStatusView> {
    return unwrap(client.GET('/api/v1/voice/status'))
  },

  async voiceRules(): Promise<VoiceRuleView[]> {
    return unwrap(client.GET('/api/v1/voice/rules'))
  },

  async createVoiceRule(body: VoiceRulePayload): Promise<VoiceRuleView> {
    return unwrap(client.POST('/api/v1/voice/rules', { body }))
  },

  async updateVoiceRule(id: number, body: VoiceRulePayload): Promise<VoiceRuleView> {
    return unwrap(
      client.PUT('/api/v1/voice/rules/{rule_id}', { params: { path: { rule_id: id } }, body }),
    )
  },

  async patchVoiceRule(id: number, body: { enabled: boolean }): Promise<VoiceRuleView> {
    return unwrap(
      client.PATCH('/api/v1/voice/rules/{rule_id}', { params: { path: { rule_id: id } }, body }),
    )
  },

  async deleteVoiceRule(id: number): Promise<unknown> {
    return unwrap(
      client.DELETE('/api/v1/voice/rules/{rule_id}', { params: { path: { rule_id: id } } }),
    )
  },

  async voiceDeliveries(): Promise<VoiceDeliveryView[]> {
    return unwrap(client.GET('/api/v1/voice/deliveries'))
  },

  async previewVoiceRule(body: VoicePreviewBody): Promise<VoicePreviewView> {
    return unwrap(client.POST('/api/v1/voice/preview', { body }))
  },

  async pushVoiceRule(id: number, deviceId: string): Promise<VoicePushView> {
    return unwrap(
      client.POST('/api/v1/voice/rules/{rule_id}/push', {
        params: { path: { rule_id: id } },
        body: { device_id: deviceId },
      }),
    )
  },

  async voiceAssets(): Promise<VoiceAssetView[]> {
    return unwrap(client.GET('/api/v1/voice/assets'))
  },

  async uploadVoiceAsset(body: {
    name: string
    file: File
    digit: string
    unit: string
  }): Promise<VoiceAssetView> {
    const form = new FormData()
    form.set('name', body.name)
    form.set('file', body.file)
    form.set('digit', body.digit)
    form.set('unit', body.unit)
    // body 只用于按 OpenAPI 请求体校验字段；multipart 的实际内容由 bodySerializer 决定
    return unwrap(
      client.POST('/api/v1/voice/assets', {
        body: { name: body.name, file: body.file.name, digit: body.digit, unit: body.unit },
        bodySerializer: () => form,
      }),
    )
  },

  async renameVoiceAsset(id: string, name: string): Promise<unknown> {
    return unwrap(
      client.PATCH('/api/v1/voice/assets/{asset_id}', {
        params: { path: { asset_id: id } },
        body: { name },
      }),
    )
  },

  async deleteVoiceAsset(id: string): Promise<unknown> {
    return unwrap(
      client.DELETE('/api/v1/voice/assets/{asset_id}', { params: { path: { asset_id: id } } }),
    )
  },

  // ── 用户与密钥 ──
  async users(): Promise<UserCatalogView> {
    return unwrap(client.GET('/api/v1/users'))
  },

  async createUser(body: { username: string; name: string; password?: string }): Promise<UserView> {
    return unwrap(client.POST('/api/v1/users', { body }))
  },

  async updateUser(
    username: string,
    body: { name?: string; disabled?: boolean; password?: string },
  ): Promise<UserView> {
    return unwrap(client.PUT('/api/v1/users/{username}', { params: { path: { username } }, body }))
  },

  async deleteUser(username: string): Promise<unknown> {
    return unwrap(client.DELETE('/api/v1/users/{username}', { params: { path: { username } } }))
  },

  async userKeys(username: string): Promise<UserKeysView> {
    return unwrap(client.GET('/api/v1/users/{username}/keys', { params: { path: { username } } }))
  },

  async createKey(
    username: string,
    body: { name: string; scopes: string[]; device_scope: string[] },
  ): Promise<KeyIssueResult> {
    return unwrap(
      client.POST('/api/v1/users/{username}/keys', { params: { path: { username } }, body }),
    )
  },

  async updateKey(
    username: string,
    keyId: number,
    body: { name: string; scopes: string[]; device_scope: string[] },
  ): Promise<KeyView> {
    return unwrap(
      client.PUT('/api/v1/users/{username}/keys/{key_id}', {
        params: { path: { username, key_id: keyId } },
        body,
      }),
    )
  },

  async revokeKey(username: string, keyId: number): Promise<unknown> {
    return unwrap(
      client.DELETE('/api/v1/users/{username}/keys/{key_id}', {
        params: { path: { username, key_id: keyId } },
      }),
    )
  },

  // ── 发布 ──
  async releases(): Promise<ReleaseRecord[]> {
    return unwrap(client.GET('/api/v1/ota/releases'))
  },

  async uploadRelease(body: {
    version: string
    versionCode: number
    file: File
    force: boolean
    target: string
  }): Promise<{ version: string; notified_devices: string[] }> {
    const form = new FormData()
    form.set('version', body.version)
    form.set('version_code', String(body.versionCode))
    form.set('file', body.file)
    if (body.force) form.set('force', 'true')
    if (body.target.trim()) form.set('target', body.target.trim())
    // body 只用于按 OpenAPI 请求体校验字段；multipart 的实际内容由 bodySerializer 决定
    return unwrap(
      client.POST('/api/v1/ota/releases', {
        body: {
          version: body.version,
          version_code: body.versionCode,
          file: body.file.name,
          force: body.force,
          target: body.target.trim() || 'all',
        },
        bodySerializer: () => form,
      }),
    )
  },

  async deleteRelease(version: string): Promise<{ version: string; deleted: boolean }> {
    return unwrap(
      client.DELETE('/api/v1/ota/releases/{version}', { params: { path: { version } } }),
    )
  },

  async rearmRelease(version: string, deviceId: string): Promise<{ rearmed: boolean }> {
    return unwrap(
      client.POST('/api/v1/ota/releases/{version}/rearm', {
        params: { path: { version } },
        body: { device_id: deviceId },
      }),
    )
  },

  // ── 审计 ──
  async auditCalls(query: Query) {
    return unwrap(client.GET('/api/v1/audit/calls', { params: { query } }))
  },

  async auditCommands(query: Query) {
    return unwrap(client.GET('/api/v1/audit/commands', { params: { query } }))
  },

  async auditJobRuns(query: Query) {
    return unwrap(client.GET('/api/v1/audit/job-runs', { params: { query } }))
  },

  async otaInstalls(query: Query): Promise<OtaInstallRow[]> {
    return unwrap(client.GET('/api/v1/ota/installs', { params: { query } }))
  },

  async linkEvents(query: Query): Promise<LinkEventRow[]> {
    return unwrap(client.GET('/api/v1/devices/link-events', { params: { query } }))
  },

  async jobsStatus() {
    return unwrap(client.GET('/api/v1/jobs/status'))
  },
}
