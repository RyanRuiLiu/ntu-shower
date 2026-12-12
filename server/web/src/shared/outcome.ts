/** 命令结果的呈现：状态中文名与"该显示哪句话"。概览、设备、审计共用。 */
import type { CommandOutcome } from '@/api/types'

export const OUTCOME_BADGE: Record<string, string> = {
  ok: 'badge-green',
  failed: 'badge-red',
  rejected: 'badge-amber',
  timeout: 'badge-amber',
}

/** 命令状态的中文名；未知状态原样返回，空值显示「未完成」。 */
export function statusLabel(status: string | null | undefined): string {
  const labels: Record<string, string> = {
    ok: '成功',
    failed: '失败',
    timeout: '超时',
    rejected: '被拒',
  }
  return (status && labels[status]) || status || '未完成'
}

/** 状态 → 显示前缀："被拒"当句子前缀不通顺，与前缀表分开维护。 */
const OUTCOME_PREFIX: Record<string, string> = {
  ok: '已完成',
  failed: '失败',
  rejected: '被拒',
  timeout: '超时',
}

/**
 * 一条结果里最该显示的那句话，格式 `前缀 · 说明`：设备原文单看分不出成败。
 * `terminal_message` 为空时只显示前缀。
 */
export function outcomeText(result: CommandOutcome): string {
  const prefix = OUTCOME_PREFIX[result.status] || '未完成'
  return result.terminal_message ? `${prefix} · ${result.terminal_message}` : prefix
}

/** HTTP 层失败的文案；与服务端命令结果同格式，同落在通知里。 */
export function problemText(error: unknown): string {
  return `失败 · ${error instanceof Error ? error.message : String(error)}`
}
