/**
 * HTTP 客户端：全站唯一的出网口。
 *
 * - 凭据使用同源会话 Cookie（HttpOnly，浏览器自动携带）；
 * - 服务端错误统一采用 RFC 9457 问题详情，此处解析为带 `status` 的 `ApiError`，
 *   `message` 为可直接展示的中文（优先采用 detail，缺失时采用 title）；
 * - 每个响应的 `Date` 头用于校准服务端时钟偏差：所有"现在"都取
 *   `serverNowMs()`，与设备日志对齐时不受本机时钟影响。
 */
import createClient from 'openapi-fetch'
import type { paths } from './schema'

let skewMs = 0

/** 服务端当前时刻（毫秒）；已扣除本机与服务端的时钟偏差。 */
export function serverNowMs(): number {
  return Date.now() - skewMs
}

function syncClock(response: Response): void {
  const header = response.headers.get('date')
  if (!header) return
  const serverTime = new Date(header).getTime()
  if (!Number.isNaN(serverTime)) skewMs = Date.now() - serverTime
}

/** 带 HTTP 状态码的接口错误；`message` 已可直接展示。 */
export class ApiError extends Error {
  readonly status: number

  constructor(status: number, message: string) {
    super(message)
    this.status = status
  }
}

/** 从任意错误值读 HTTP 状态码；只有带数值 `status` 的对象才有状态。 */
export function statusOf(error: unknown): number | undefined {
  if (typeof error !== 'object' || error === null) return undefined
  const status = (error as { status?: unknown }).status
  return typeof status === 'number' ? status : undefined
}

/** 401 回调槽位：session store 注册回调，客户端不反向依赖任何 store。 */
let unauthorizedHandler: (() => void) | null = null

/** 注册会话过期回调；后注册的覆盖先注册的。 */
export function onUnauthorized(handler: () => void): void {
  unauthorizedHandler = handler
}

const fetching: typeof fetch = async (input, init) => {
  const response = await fetch(input, init)
  syncClock(response)
  if (response.status === 401) unauthorizedHandler?.()
  return response
}

export const client = createClient<paths>({
  baseUrl: '',
  credentials: 'same-origin',
  fetch: fetching,
})

type Problem = { title?: string; detail?: string }

/** 把 openapi-fetch 的 `{ data, error, response }` 解包成数据或 `ApiError`。204 的 data 为 null。 */
export async function unwrap<T>(
  result: Promise<{ data?: T; error?: Problem; response: Response }>,
): Promise<T> {
  const { data, error, response } = await result
  if (response.ok) return data as T
  const problem = (error ?? {}) as Problem
  throw new ApiError(response.status, problem.detail || problem.title || `HTTP ${response.status}`)
}
