/** 领域类型：全部取自 OpenAPI 生成的单一来源，这里只给语义化别名。 */
import type { components } from './schema'

export type DoorView = components['schemas']['DoorView']

/** 设备命令结果：对齐 device.command_result（data 按命令而异，保持开放）。 */
export interface CommandOutcome {
  status: string
  reason_code?: string
  terminal_message?: string
  data?: Record<string, unknown> | null
}

export type DeviceRecord = components['schemas']['DeviceRecord']
export type DeviceListItem = components['schemas']['DeviceListItem']
export type ReleaseRecord = components['schemas']['ReleaseRecord']
export type JobRun = components['schemas']['JobRun']
export type CommandAuditRecord = components['schemas']['CommandAuditRecord']
export type MeView = components['schemas']['MeView']
export type OtaInstallRow = components['schemas']['OtaInstallRow']
export type LinkEventRow = components['schemas']['LinkEventRow']
export type JobsStatus = components['schemas']['JobsStatus']
export type JobStatus = components['schemas']['JobStatus']
export type HoldStatus = components['schemas']['HoldStatus']
export type ScheduledAction = components['schemas']['ScheduledAction']

/** 界面检视：按键与注入通道取请求模型的闭集，不手抄。 */
export type UiKey = components['schemas']['DeviceUiKeyRequest']['key']
export type UiInputChannel = components['schemas']['DeviceUiTextRequest']['channel']
export interface UiTouchRequest {
  x: number
  y: number
  to_x?: number | null
  to_y?: number | null
  duration_ms?: number | null
}

/** 配置：控件形态、归属与读模型全部取自登记表下发，前端不另抄键表。 */
export type ConfigKind = components['schemas']['ConfigKind']
export type ConfigScope = components['schemas']['ConfigScope']
export type ConfigSpecCatalog = components['schemas']['ConfigSpecCatalog']
export type ConfigSpecView = components['schemas']['ConfigSpecView']
export type ConfigGroupOption = components['schemas']['ConfigGroupOption']
export type ConfigSectionOption = components['schemas']['ConfigSectionOption']
export type ConfigValue = number | boolean | string | { [key: string]: string }
export type GlobalConfigView = components['schemas']['GlobalConfigView']
export type GlobalConfigUpdateResult = components['schemas']['GlobalConfigUpdateResult']
export type DeviceConfigView = components['schemas']['DeviceConfigView']
export type DeviceConfigUpdateResult = components['schemas']['DeviceConfigUpdateResult']

/** 语音播报：事件词表、分段形状与读模型取自登记表下发。 */
export type DoorEventKind = components['schemas']['DoorEventKind']
export type VoiceSpecView = components['schemas']['VoiceSpecView']
export type VoiceEventView = components['schemas']['VoiceEventView']
export type VoiceStatusView = components['schemas']['VoiceStatusView']
export type VoiceAssetView = components['schemas']['VoiceAssetView']
export type VoiceRuleView = components['schemas']['VoiceRuleView']
export type VoiceDeliveryView = components['schemas']['VoiceDeliveryView']
export type VoicePreviewView = components['schemas']['VoicePreviewView']
export type VoicePushView = components['schemas']['VoicePushView']
export type TimeWindow = components['schemas']['TimeWindow']
export type VoiceSegment =
  | components['schemas']['AssetSegment']
  | components['schemas']['DigitsSegment']
  | components['schemas']['PauseSegment']
export type ResolvedSegment = components['schemas']['ResolvedSegment']

/** 用户与密钥：权限字典与读模型取自服务端，前端不另抄权限表。 */
export type ScopeOption = components['schemas']['ScopeOption']
export type UserCatalogView = components['schemas']['UserCatalogView']
export type UserView = components['schemas']['UserView']
export type UserKeysView = components['schemas']['UserKeysView']
export type KeyView = components['schemas']['KeyView']
export type KeyIssueResult = components['schemas']['KeyIssueResult']
