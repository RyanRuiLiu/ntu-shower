/**
 * 全应用共享的服务端时钟：一个 1 秒定时器，所有需要“现在”的组件订阅同一个 ref。
 *
 * 定时器只在有订阅者时运行；最后一个组件卸载后停止。
 */
import { onScopeDispose, readonly, ref, type Ref } from 'vue'
import { serverNowMs } from '@/api/client'

const now = ref(serverNowMs())
let subscribers = 0
let timer: number | undefined

function start() {
  if (timer !== undefined) return
  timer = window.setInterval(() => {
    now.value = serverNowMs()
  }, 1000)
}

function stop() {
  if (timer === undefined) return
  window.clearInterval(timer)
  timer = undefined
}

/** 订阅共享的服务端时钟；组件卸载时自动退订，最后一个订阅者退出后定时器停止。 */
export function useServerNow(): Readonly<Ref<number>> {
  subscribers += 1
  now.value = serverNowMs()
  start()
  onScopeDispose(() => {
    subscribers -= 1
    if (subscribers === 0) stop()
  })
  return readonly(now)
}
