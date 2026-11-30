import { createRouter, createWebHashHistory, type RouteComponent, type RouteRecordRaw } from 'vue-router'
import OverviewPage from '@/features/overview/OverviewPage.vue'
import ReleasesPage from '@/features/releases/ReleasesPage.vue'
import AuditPage from '@/features/audit/AuditPage.vue'
import DevicesPage from '@/features/devices/DevicesPage.vue'
import InspectorPage from '@/features/inspector/InspectorPage.vue'
import ConfigPage from '@/features/config/ConfigPage.vue'
import VoicePage from '@/features/voice/VoicePage.vue'
import UsersPage from '@/features/users/UsersPage.vue'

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
  [{ path: 'overview', title: '概览', public: true, component: OverviewPage }],
  [
    { path: 'devices', title: '设备', public: false, component: DevicesPage },
    { path: 'inspector', title: '界面检视', public: false, flush: true, component: InspectorPage },
    { path: 'config', title: '配置', public: false, component: ConfigPage },
    { path: 'voice', title: '语音播报', public: false, component: VoicePage },
    { path: 'users', title: '用户', public: false, component: UsersPage },
    { path: 'releases', title: '发布', public: false, component: ReleasesPage },
    { path: 'audit', title: '审计', public: false, flush: true, component: AuditPage },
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
