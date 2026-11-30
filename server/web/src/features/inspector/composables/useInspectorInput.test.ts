import { describe, expect, it } from 'vitest'
import { touchBodyOf } from './useInspectorInput'

describe('界面检视手势映射', () => {
  it('点击只带坐标', () => {
    expect(touchBodyOf({ kind: 'tap', x: 10, y: 20 })).toEqual({ x: 10, y: 20 })
  })

  it('长按是起点等于终点的滑动，时长照实上报', () => {
    expect(touchBodyOf({ kind: 'long', x: 10, y: 20, durationMs: 1000 })).toEqual({
      x: 10,
      y: 20,
      to_x: 10,
      to_y: 20,
      duration_ms: 1000,
    })
  })

  it('滑动带终点与时长', () => {
    expect(touchBodyOf({ kind: 'swipe', x: 1, y: 2, toX: 3, toY: 4, durationMs: 300 })).toEqual({
      x: 1,
      y: 2,
      to_x: 3,
      to_y: 4,
      duration_ms: 300,
    })
  })
})
