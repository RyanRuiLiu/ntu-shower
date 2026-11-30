/**
 * 语音试听播放链：按解析出的分段顺序播放，音频与停顿穿插；
 * token 令新的预览立刻打断旧的，避免两段音频叠着播。
 */
import type { ResolvedSegment } from '@/api/types'

let token = 0
let audio: HTMLAudioElement | null = null
let finishCurrent: (() => void) | null = null

function sleep(ms: number): Promise<void> {
  return new Promise((resolve) => {
    window.setTimeout(() => resolve(), ms)
  })
}

function playUrl(url: string, my: number): Promise<void> {
  return new Promise((resolve) => {
    if (!url || my !== token) return resolve()
    const clip = new Audio(url)
    audio = clip
    const done = () => {
      if (finishCurrent === done) finishCurrent = null
      resolve()
    }
    finishCurrent = done
    clip.onended = done
    clip.onerror = done
    clip.play().catch(done)
  })
}


/** 播放前先 stopPreview：同刻只能有一段试听；停止时结算正在等待的播放。 */
export function stopPreview(): void {
  token += 1
  audio?.pause()
  audio = null
  const done = finishCurrent
  finishCurrent = null
  done?.()
}

export async function playResolved(list: ResolvedSegment[]): Promise<void> {
  stopPreview()
  const my = token
  for (const segment of list) {
    if (my !== token) return
    if (segment.kind === 'pause') {
      await sleep(segment.ms ?? 0)
    } else if (segment.clip?.url) {
      await playUrl(segment.clip.url, my)
    }
  }
}
