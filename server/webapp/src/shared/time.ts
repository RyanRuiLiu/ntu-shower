/**
 * 时间与时长格式化。基准是"现在减开始时刻"，"现在"取 `serverNowMs()`——
 * 设备时刻已按服务端钟校准，用浏览器时钟去减会把时长整体算偏一个固定值。
 */
import { PLACEHOLDER } from './constants'
import { serverNowMs } from '@/api/client'

export { serverNowMs }

const pad2 = (n: number): string => String(n).padStart(2, '0')

function parse(value: string | number | null | undefined): Date | null {
  if (value === null || value === undefined || value === '') return null
  const at = new Date(value)
  return Number.isNaN(at.getTime()) ? null : at
}

/** 时刻 → `HH:MM:SS`；顶栏时钟用（传入 `serverNowMs()`），缺值给占位符。 */
export function fmtTime(value: string | number | null | undefined): string {
  const at = parse(value)
  return at ? `${pad2(at.getHours())}:${pad2(at.getMinutes())}:${pad2(at.getSeconds())}` : PLACEHOLDER
}

/** 服务端此刻的 `HH:MM:SS`。单独给入口，避免调用方顺手拼成本机时间。 */
export function fmtServerTimeNow(): string {
  return fmtTime(serverNowMs())
}

/** 时刻 → `MM-DD HH:MM:SS`；只用于现态面板，表格历史记录一律用 `fmtFullDateTime`。 */
export function fmtDateTime(value: string | number | null | undefined): string {
  const at = parse(value)
  return at
    ? `${pad2(at.getMonth() + 1)}-${pad2(at.getDate())} ${pad2(at.getHours())}:${pad2(at.getMinutes())}:${pad2(at.getSeconds())}`
    : PLACEHOLDER
}

/** 时刻 → `YYYY-MM-DD HH:MM:SS`。表格要跨月跨年比对，不带年份排不出先后。 */
export function fmtFullDateTime(value: string | null | undefined): string {
  const at = parse(value)
  return at
    ? `${at.getFullYear()}-${pad2(at.getMonth() + 1)}-${pad2(at.getDate())} ${pad2(at.getHours())}:${pad2(at.getMinutes())}:${pad2(at.getSeconds())}`
    : PLACEHOLDER
}

/** 秒 → `2m30s` / `45s`，与小程序 `formatDuration` 同形。零值给 `0s`：刚分配的喷头确实是 0。 */
export function fmtDuration(seconds: number): string {
  const total = Number.isFinite(seconds) ? Math.max(0, Math.floor(seconds)) : 0
  const minutes = Math.floor(total / 60)
  const rest = total % 60
  return minutes > 0 ? `${minutes}m${pad2(rest)}s` : `${rest}s`
}

/** 从开机时刻算"已运行多久"，给到分钟。面板是点开扫一眼的东西，秒级跳动没有意义。 */
export function fmtUptime(bootedAt: string | null | undefined): string {
  const at = parse(bootedAt)
  if (!at) return PLACEHOLDER
  const total = Math.max(0, Math.floor((serverNowMs() - at.getTime()) / 1000))
  const days = Math.floor(total / 86400)
  const hours = Math.floor((total % 86400) / 3600)
  const minutes = Math.floor((total % 3600) / 60)
  if (days > 0) return `${days} 天 ${hours} 小时`
  if (hours > 0) return `${hours} 小时 ${minutes} 分`
  return `${minutes} 分`
}

/**
 * 设备端墙钟此刻的读数（毫秒）。偏差的符号约定是「服务端时刻 − 设备时刻」
 * （服务端 `core/device_clock.py`），所以设备此刻 = 服务端此刻 − 偏差。
 * 用服务端此刻推算而不是设备报来的原值：原值只在那一帧到达时有效。
 */
export function deviceNowMs(skewSeconds: number | null | undefined): number {
  return serverNowMs() - (Number(skewSeconds) || 0) * 1000
}

/**
 * 偏差的人读说法：`准` / `慢 6 秒` / `快 1 分 30 秒`。正值表示设备慢——
 * 它落在服务端时刻之前。小于 1 秒当对准：这个量级以下显示小数没有意义。
 */
export function fmtSkew(skewSeconds: number | null | undefined): string {
  const skew = Number(skewSeconds) || 0
  const total = Math.round(Math.abs(skew))
  if (total < 1) return '准'
  const hours = Math.floor(total / 3600)
  const minutes = Math.floor((total % 3600) / 60)
  const seconds = total % 60
  const parts: string[] = []
  if (hours > 0) parts.push(`${hours} 小时`)
  if (minutes > 0) parts.push(`${minutes} 分`)
  // 小时级偏差下秒没有意义，省掉它免得行太长
  if (seconds > 0 && hours === 0) parts.push(`${seconds} 秒`)
  return `${skew > 0 ? '慢' : '快'} ${parts.join(' ')}`
}
