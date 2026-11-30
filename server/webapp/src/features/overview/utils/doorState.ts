/** 喷头状态词与概览 KPI 卡片配置：概览页与喷头卡片共用，同一状态只有一份中文。 */
export const DOOR_STATE_LABELS = {
  free: '空闲',
  selected: '已选中',
  waiting: '等待开阀',
  paused: '已暂停',
  bathing: '淋浴中',
  disabled: '已禁用',
  repair: '维修中',
} as const

export interface KpiState {
  key: 'total' | keyof typeof DOOR_STATE_LABELS
  label: string
  tone: string
}

export const KPI_STATES: KpiState[] = [
  { key: 'total', label: '总喷头', tone: 'tone-gray' },
  { key: 'free', label: DOOR_STATE_LABELS.free, tone: 'tone-green' },
  { key: 'selected', label: DOOR_STATE_LABELS.selected, tone: 'tone-purple' },
  { key: 'waiting', label: DOOR_STATE_LABELS.waiting, tone: 'tone-blue' },
  { key: 'bathing', label: DOOR_STATE_LABELS.bathing, tone: 'tone-amber' },
  { key: 'paused', label: DOOR_STATE_LABELS.paused, tone: 'tone-orange' },
]
