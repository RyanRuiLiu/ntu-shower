/** 语音页共用的呈现换算：毫秒与字节数的读法。 */

/** 毫秒读数：不足 1 秒用毫秒，其余保留一位小数的秒。 */
export function fmtMs(ms: number | null | undefined): string {
  const value = Number(ms ?? 0)
  return value < 1000 ? `${Math.round(value)} 毫秒` : `${(value / 1000).toFixed(1)} 秒`
}

/** 字节读数：不足 1 MiB 用 KiB，其余保留一位小数的 MiB；最小显示 1 KiB。 */
export function fmtSize(bytes: number | null | undefined): string {
  const value = Number(bytes ?? 0)
  return value < 1024 * 1024
    ? `${Math.max(1, Math.round(value / 1024))} KiB`
    : `${(value / (1024 * 1024)).toFixed(1)} MiB`
}
