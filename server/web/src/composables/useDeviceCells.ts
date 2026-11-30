/** 跨视图同义单元格：「设备」列与不透明标识，全站一种外观。 */
import { esc } from '@/shared/dom'
import { PLACEHOLDER } from '@/shared/constants'
import { useDevicesStore } from '@/stores/devices'

/** 设备显示名的唯一算法：名称缺失回退设备 ID。 */
export function deviceLabel(device: { device_id: string; name?: string }): string {
  return device.name || device.device_id
}

/** 设备显示名（纯文本）：名称缺失回退设备 ID；HTML 单元格由它派生。 */
export function deviceName(deviceId: string | null | undefined): string {
  if (!deviceId) return PLACEHOLDER
  const store = useDevicesStore()
  const device = store.devicesById.get(deviceId)
  return device ? deviceLabel(device) : deviceId
}

/** 设备名：显示名 + 悬停给设备 ID，单行不折。 */
export function deviceCell(deviceId: string | null | undefined, className = ''): string {
  if (!deviceId) return PLACEHOLDER
  const extra = className ? ` ${esc(className)}` : ''
  return `<span class="nowrap${extra}" title="${esc(deviceId)}">${esc(deviceName(deviceId))}</span>`
}

/** 学号、身份标识等不透明标识：统一等宽字形，单行不折。 */
export function codeCell(value: string | null | undefined): string {
  return `<code class="nowrap">${esc(value ?? PLACEHOLDER)}</code>`
}
