<script setup lang="ts">
import { computed, ref } from 'vue'
import { api } from '@/api'
import { NEED_DEVICE } from '@/shared/copy'
import { outcomeText } from '@/shared/outcome'
import { useDevicesStore } from '@/stores/devices'
import { useDoorsStore } from '@/stores/doors'
import { confirmModal } from '@/stores/modal'
import { useToastStore } from '@/stores/toast'
import { DOOR_STATE_LABELS } from '../utils/doorState'

/**
 * 会话操作：拍照留证 + 分配/结算 + 释放喷头。
 *
 * 分配需要喷头号；结算不需要——同一学号在同一设备上只有一条进行中的会话。
 * 学号与密码缺一不可，缺了当场拦，不发给服务端。释放只需喷头号，
 * 使用独立权限 session:release；操作结果走全局通知，进行中由按钮自身表达。
 */
const devices = useDevicesStore()
const doors = useDoorsStore()
const toast = useToastStore()
const deviceActions = computed(() => devices.currentDevice?.actions ?? [])
const canSessions = computed(
  () => deviceActions.value.includes('assign') || deviceActions.value.includes('settle'),
)
const canRelease = computed(() => deviceActions.value.includes('release'))
const canPhoto = computed(() => deviceActions.value.includes('photo'))

const doorNo = ref('')
const releaseDoorNo = ref('')
const certNo = ref('')
const password = ref('')
const busy = ref<'' | 'assign' | 'settle' | 'release' | 'photo'>('')
const photoUrl = ref('')
const hasPhoto = ref(false)

function readCredentials(): { cert: string; password: string } | null {
  const cert = certNo.value.trim()
  const pwd = password.value
  if (!cert || !pwd) {
    toast.showFailure('请填写学号与密码')
    return null
  }
  return { cert, password: pwd }
}

function currentDeviceId(): string | null {
  if (!devices.deviceId) {
    toast.showFailure(NEED_DEVICE)
    return null
  }
  return devices.deviceId
}

async function doAssign() {
  const credentials = readCredentials()
  if (!credentials) return
  const door = Number(doorNo.value)
  if (!door) {
    toast.showFailure('请先填写喷头编号')
    return
  }
  const deviceId = currentDeviceId()
  if (!deviceId) return
  busy.value = 'assign'
  try {
    const result = await api.assign(deviceId, {
      door_no: door,
      cert_no: credentials.cert,
      password: credentials.password,
    })
    toast.show(outcomeText(result), result.status === 'ok' ? 'success' : 'error')
  } catch (error) {
    toast.showError(error)
  } finally {
    busy.value = ''
  }
}

async function doSettle() {
  const credentials = readCredentials()
  if (!credentials) return
  const deviceId = currentDeviceId()
  if (!deviceId) return
  busy.value = 'settle'
  try {
    const result = await api.settle(deviceId, {
      cert_no: credentials.cert,
      password: credentials.password,
    })
    toast.show(outcomeText(result), result.status === 'ok' ? 'success' : 'error')
  } catch (error) {
    toast.showError(error)
  } finally {
    busy.value = ''
  }
}

async function doRelease() {
  const door = Number(releaseDoorNo.value)
  if (!Number.isInteger(door) || door < 1) {
    toast.showFailure('请先填写喷头编号')
    return
  }
  const deviceId = currentDeviceId()
  if (!deviceId) return
  const target = doors.doors.find((item) => item.door_no === door)
  const stateText = target ? DOOR_STATE_LABELS[target.state] : '未在概览中加载'
  let message = `喷头 ${door} 当前状态：${stateText}。`
  if (target?.state === 'paused') {
    message += '释放后浴室 App 会按超时结算规则处理，可能产生费用。'
  } else if (target?.state === 'waiting') {
    message += '等待开阀状态释放不产生费用。'
  } else {
    message += '仅「已暂停」或「等待开阀」状态可以释放。'
  }
  message += '若命令超时未确认清库，提前写入的释放时间不会恢复，设备恢复后可能继续自动结算。'
  const confirmed = await confirmModal({
    title: '确认释放喷头',
    message,
    danger: true,
    confirmText: '确认释放',
  })
  if (!confirmed) return
  busy.value = 'release'
  try {
    const result = await api.release(deviceId, { door_no: door })
    toast.show(outcomeText(result), result.status === 'ok' ? 'success' : 'error')
  } catch (error) {
    toast.showError(error)
  } finally {
    busy.value = ''
  }
}

async function doPhoto() {
  const deviceId = currentDeviceId()
  if (!deviceId) return
  busy.value = 'photo'
  try {
    const result = await api.photo(deviceId)
    // 先看命令成没成，再看画面在不在：只看 image 字段会把"拍到了但没图"显示成成功
    if (result.status !== 'ok') {
      toast.show(outcomeText(result), 'error')
      return
    }
    const image = result.data?.image_base64
    if (!image) {
      toast.showFailure('设备未返回画面')
      return
    }
    photoUrl.value = `data:image/jpeg;base64,${image}`
    hasPhoto.value = true
  } catch (error) {
    toast.showError(error)
  } finally {
    busy.value = ''
  }
}
</script>

<template>
  <div class="actions">
    <section v-if="canPhoto" class="panel">
      <div class="panel-head">
        <span class="panel-title">拍照</span>
      </div>
      <div class="panel-body">
        <button type="button" class="btn" :disabled="busy !== ''" @click="doPhoto">
          {{ busy === 'photo' ? '正在拍照…' : '拍照' }}
        </button>
        <div class="photo-box">
          <span v-if="!hasPhoto" class="muted">点击「拍照」获取现场画面</span>
          <img v-if="hasPhoto" :src="photoUrl" alt="设备摄像头画面" />
        </div>
      </div>
    </section>

    <section v-if="canSessions" class="panel">
      <div class="panel-head">
        <span class="panel-title">分配 / 结算</span>
      </div>
      <div class="panel-body">
        <div class="field">
          <label for="inDoor">喷头编号（仅分配时需要）</label>
          <input id="inDoor" v-model="doorNo" type="number" min="1" />
        </div>
        <div class="field">
          <label for="inSid">学号</label>
          <input id="inSid" v-model="certNo" type="text" />
        </div>
        <div class="field">
          <label for="inPwd">密码（浴室密码）</label>
          <input id="inPwd" v-model="password" type="password" />
        </div>
        <div class="btn-row">
          <button type="button" class="btn" :disabled="busy !== ''" @click="doAssign">
            {{ busy === 'assign' ? '正在分配…' : '分配喷头' }}
          </button>
          <button type="button" class="btn btn-ghost" :disabled="busy !== ''" @click="doSettle">
            {{ busy === 'settle' ? '正在结算…' : '结算' }}
          </button>
        </div>
      </div>
    </section>

    <section v-if="canRelease" class="panel">
      <div class="panel-head">
        <span class="panel-title">释放喷头</span>
      </div>
      <div class="panel-body">
        <div class="field">
          <label for="inReleaseDoor">喷头编号</label>
          <input id="inReleaseDoor" v-model="releaseDoorNo" type="number" min="1" />
        </div>
        <p class="muted">
          仅「已暂停」或「等待开阀」状态可释放；释放由浴室 App 自身超时结算流程完成。
        </p>
        <div class="btn-row">
          <button type="button" class="btn" :disabled="busy !== ''" @click="doRelease">
            {{ busy === 'release' ? '正在释放…' : '释放喷头' }}
          </button>
        </div>
      </div>
    </section>
  </div>
</template>

<style scoped>
.actions {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(min(320px, 100%), 1fr));
  gap: var(--sp-4);
}

.photo-box {
  margin-top: var(--sp-2);
  min-height: 60px;
  display: flex;
  align-items: center;
  justify-content: center;
}

.photo-box img {
  max-width: 100%;
  border-radius: var(--radius-sm);
}
</style>
