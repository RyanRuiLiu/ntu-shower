import { createRouter, createWebHashHistory, type RouteComponent, type RouteRecordRaw } from 'vue-router'
import OverviewView from '@/features/overview/views/OverviewView.vue'
import ReleasesView from '@/features/releases/views/ReleasesView.vue'
import AuditView from '@/features/audit/views/AuditView.vue'
import DevicesView from '@/features/devices/views/DevicesView.vue'
import InspectorView from '@/features/inspector/views/InspectorView.vue'
import ConfigView from '@/features/config/views/ConfigView.vue'
import VoiceView from '@/features/voice/views/VoiceView.vue'
import UsersView from '@/features/users/views/UsersView.vue'

/**
 * 导航分组。组内相邻渲染，组间一条分隔；分的是作用范围：
 * 前一组作用于当前选中的设备，后一组全局。
 * 公开视图（public）对访客可见，管理视图由路由守卫拦回概览。
 */
export const NAV_GROUPS: {
  path: string
  title: string
  public: boolean
  /** 工具型页：内容区全出血，占满顶栏之下的剩余高度 */
  flush?: boolean
  component?: unknown
}[][] = [
  [{ path: 'overview', title: '概览', public: true, component: OverviewView }],
  [
    { path: 'devices', title: '设备', public: false, component: DevicesView },
    { path: 'inspector', title: '界面检视', public: false, flush: true, component: InspectorView },
    { path: 'config', title: '配置', public: false, component: ConfigView },
    { path: 'voice', title: '语音播报', public: false, component: VoiceView },
    { path: 'users', title: '用户', public: false, component: UsersView },
    { path: 'releases', title: '发布', public: false, component: ReleasesView },
    { path: 'audit', title: '审计', public: false, flush: true, component: AuditView },
  ],
]

const routes: RouteRecordRaw[] = [
  { path: '/', redirect: '/overview' },
  ...NAV_GROUPS.flat().map(
    (item): RouteRecordRaw => ({
      path: `/${item.path}`,
      name: item.path,
      component: item.component as RouteComponent,
      meta: { title: item.title, public: item.public, flush: item.flush ?? false },
    }),
  ),
  { path: '/:pathMatch(.*)*', redirect: '/overview' },
]

export const router = createRouter({
  history: createWebHashHistory(),
  routes,
})
