<script setup lang="ts">
import { RefreshCw } from 'lucide-vue-next'
import { computed } from 'vue'
import { useServerNow } from '@/composables/useServerNow'
import { COPY } from '@/shared/copy'
import { PLACEHOLDER } from '@/shared/constants'
import { deviceNowMs, fmtDateTime, fmtSkew, fmtUptime } from '@/shared/time'
import { useDevicesStore } from '@/stores/devices'
import { WATER_COPY } from '@/features/water/copy'
import { useWaterStore } from '@/stores/water'

/**
 * 设备信息浮层：当前设备是谁、能不能收命令、排障要拿去搜日志的那几项。
 *
 * 顺序即重要程度：先身份（名称、ID），再收命令能力（在线、信任、运行多久），
 * 最后是排障字段（版本、系统、能力、设备钟与偏差、最后上报、来源 IP）。
 * 水控板信息同浮层展示；刷新入口在浮层右上角——概览卡片上的水控标签只读这份缓存。
 *
 * 每一行都渲染，缺值给占位符：不按有没有值增减行数，行数忽多忽少会让人
 * 分不清「这一项没有了」与「这一项没值」。标识、版本、时刻等数值一律等宽字形，
 * 与表格同口径。
 */
const devices = useDevicesStore()
const water = useWaterStore()

/** 每秒跳动的服务端此刻：已运行与设备时间都从它推导。 */
const now = useServerNow()

const caps = computed(() => devices.currentRuntime?.capabilities ?? [])

interface Row {
  k: string
  v: string
  mono?: boolean
  title?: string
}

/** 定值行：随档案与选中设备更新，不随秒针重算。已运行与设备时间在其后单独成行。 */
const headRows = computed<Row[]>(() => {
  const summary = devices.currentDevice
  const diag = devices.currentRuntime
  if (!summary) return [{ k: '设备', v: '未选择' }]
  return [
    { k: '名称', v: summary.name || PLACEHOLDER },
    { k: '设备 ID', v: summary.device_id, mono: true },
    { k: '状态', v: summary.online ? COPY.deviceOnline : COPY.deviceOffline },
    { k: '信任', v: diag ? (diag.trusted ? '已信任' : '未信任') : PLACEHOLDER },
    { k: '应用版本', v: diag ? `${diag.app_version}（版本号 ${diag.version_code}）` : PLACEHOLDER, mono: true },
    { k: '系统版本', v: diag ? diag.os_version || PLACEHOLDER : PLACEHOLDER, mono: true },
    // 空数组是"设备未声明动作集"，不是"没有动作"，措辞要分开
    { k: '设备动作', v: diag ? (caps.value.length > 0 ? `${caps.value.length} 项` : '未声明') : PLACEHOLDER, mono: true },
  ]
})

const tailRows = computed<Row[]>(() => {
  const diag = devices.currentRuntime
  if (!devices.currentDevice) return []
  return [
    { k: '最后上报', v: diag ? fmtDateTime(diag.last_seen_at) : PLACEHOLDER, mono: true },
    { k: '来源 IP', v: diag ? diag.last_ip || PLACEHOLDER : PLACEHOLDER, mono: true },
  ]
})

/* 两个会自己走的值：只更新各自的文本，不重算整份行表 */
const uptimeText = computed(() =>
  devices.currentRuntime ? fmtUptime(devices.currentRuntime.booted_at, now.value) : PLACEHOLDER,
)
const deviceTimeText = computed(() => {
  const diag = devices.currentRuntime
  return diag ? `${fmtDateTime(deviceNowMs(diag.clock_skew_s, now.value))}（${fmtSkew(diag.clock_skew_s)}）` : PLACEHOLDER
})

/** 水控板行：只显示板信息与应用范围，不展示板自报门数；未读到给状态一行。 */
const waterRows = computed<Row[]>(() => {
  const current = water.forCurrentDevice
  if (!current) {
    const text = water.loading ? WATER_COPY.loading : water.error ? WATER_COPY.failed : WATER_COPY.notRead
    return [{ k: '水控板', v: text, title: water.error || undefined }]
  }
  return current.boards.flatMap((board) => [
    { k: '水控板', v: `${board.name || board.code || board.ip}${board.code ? `（${board.code}）` : ''}` },
    { k: '地址', v: `${board.ip}:${board.port}`, mono: true },
    { k: 'POS', v: String(board.pos), mono: true },
    { k: '喷头数', v: `${board.start}–${board.start + board.count - 1}（${board.count} 个）`, mono: true },
  ])
})

function refreshWater() {
  if (water.loading) return
  void water.refresh().catch(() => {})
}
</script>

<template>
  <div
    class="device-info"
    @click.stop
  >
    <div class="info-rows">
      <div
        v-for="row in headRows"
        :key="row.k"
        class="kv"
      >
        <span class="k">{{ row.k }}</span>
        <span
          class="v"
          :class="{ mono: row.mono }"
          :title="row.title"
        >{{ row.v }}</span>
      </div>
      <div class="kv">
        <span class="k">已运行</span>
        <span class="v mono">{{ uptimeText }}</span>
      </div>
      <div class="kv">
        <span class="k">设备时间</span>
        <span class="v mono">{{ deviceTimeText }}</span>
      </div>
      <div
        v-for="row in tailRows"
        :key="row.k"
        class="kv"
      >
        <span class="k">{{ row.k }}</span>
        <span
          class="v"
          :class="{ mono: row.mono }"
          :title="row.title"
        >{{ row.v }}</span>
      </div>
    </div>

    <!-- 动作名照原样显示：与审计页同一原则，翻译成中文反而搜不到 -->
    <div
      v-if="caps.length > 0"
      class="info-caps"
    >
      <span
        v-for="cap in caps"
        :key="cap"
        class="badge"
      >{{ cap }}</span>
    </div>

    <div class="info-rows water-rows">
      <div
        v-for="(row, index) in waterRows"
        :key="`${row.k}-${index}`"
        class="kv"
        :class="{ 'water-first': index === 0 }"
      >
        <span class="k">{{ row.k }}</span>
        <span
          class="v"
          :class="{ mono: row.mono }"
          :title="row.title"
        >{{ row.v }}</span>
        <!-- 刷新入口在水控板首行行尾：浮层右上角会压到第一行的值 -->
        <button
          v-if="index === 0"
          type="button"
          class="btn btn-ghost btn-sm"
          aria-label="刷新水控板状态"
          title="重新读取当前设备的水控板状态"
          :disabled="water.loading"
          @click="refreshWater"
        >
          <RefreshCw
            :size="14"
            aria-hidden="true"
          />
        </button>
      </div>
    </div>
  </div>
</template>

<style scoped>
/* 位置是运行时几何：顶栏在窄屏会重排成多行网格，锚点不一定贴视口右缘，
   由 [AppTopbar] 测量后写入 --info-left/--info-top，这里只消费 */
.device-info {
  position: fixed;
  left: var(--info-left);
  top: var(--info-top);
  z-index: 40;
  width: min(340px, calc(100vw - 2 * var(--sp-4)));
  max-height: min(560px, calc(100vh - 96px));
  overflow-y: auto;
  padding: var(--sp-4);
  background: var(--elevated);
  border: 1px solid var(--border);
  border-radius: var(--radius);
  box-shadow: var(--shadow-overlay);
}

.device-info .kv .v {
  overflow-wrap: anywhere;
}

.device-info .kv .v.mono {
  font-family: var(--font-mono);
}

/* 水控板首行行尾挂刷新按钮：v 推到右侧，按钮贴其后 */
.water-first .v {
  margin-left: auto;
  flex: none;
}

.water-first .btn {
  flex: none;
  padding: 0 var(--sp-2);
}

.info-caps {
  display: flex;
  flex-wrap: wrap;
  gap: var(--sp-1);
  margin: var(--sp-1) 0 var(--sp-2);
}

.water-rows {
  margin-top: var(--sp-2);
}

.water-first {
  margin-top: var(--sp-2);
  padding-top: var(--sp-3);
  border-top: 1px dashed var(--border);
}
</style>
