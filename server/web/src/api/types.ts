/** 领域类型：全部取自 OpenAPI 生成的单一来源，这里只给语义化别名。 */
import type { components } from './schema'

export type DoorView = components['schemas']['DoorView']

/** 设备命令结果：取自 OpenAPI 组件；可空字段保留为可选，避免前端伪造默认值。 */
export type CommandOutcome = Partial<components['schemas']['CommandOutcome']> & { status: string }

export type DeviceRecord = components['schemas']['DeviceRecord']
export type DeviceListItem = components['schemas']['DeviceListItem']
export type ReleaseRecord = components['schemas']['ReleaseRecord']
export type JobRun = components['schemas']['JobRun']
export type CommandAuditRecord = components['schemas']['CommandAuditRecord']
export type MeView = components['schemas']['MeView']
export type PermissionView = components['schemas']['PermissionView']
export type RoleView = components['schemas']['RoleView']
export type RoleInput = components['schemas']['RoleInput']
export type MemberView = components['schemas']['MemberView']
export type MemberCreateInput = components['schemas']['MemberCreateInput']
export type MemberUpdateInput = components['schemas']['MemberUpdateInput']
export type DeviceScopeView = components['schemas']['DeviceScopeView']
export type DirectoryUserView = components['schemas']['DirectoryUserView']
export type OtaInstallRow = components['schemas']['OtaInstallRow']
export type LinkEventRow = components['schemas']['LinkEventRow']
export type JobsStatus = components['schemas']['JobsStatus']
export type HoldStatus = components['schemas']['HoldStatus']
export type ResumeOutcome = components['schemas']['ResumeOutcome']
export type ScheduledAction = components['schemas']['ScheduledAction']

/** 界面检视：按键与注入通道取自请求模型的闭集，前端不重复定义。 */
export type UiKey = components['schemas']['DeviceUiKeyRequest']['key']
export type UiInputChannel = components['schemas']['DeviceUiTextRequest']['channel']
export type UiTouchRequest = components['schemas']['DeviceUiTouchRequest']

/** 配置：控件形态、归属与读模型均由服务端登记表定义，前端不另行定义键表。 */
export type ConfigSpecCatalog = components['schemas']['ConfigSpecCatalog']
export type ConfigSpecView = components['schemas']['ConfigSpecView']
export type ConfigValue = number | boolean | string | { [key: string]: string }
export type GlobalConfigView = components['schemas']['GlobalConfigView']
export type GlobalConfigUpdateResult = components['schemas']['GlobalConfigUpdateResult']
export type DeviceConfigView = components['schemas']['DeviceConfigView']
export type DeviceConfigUpdateResult = components['schemas']['DeviceConfigUpdateResult']
