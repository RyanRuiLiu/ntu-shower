import {
  createRouter,
  createWebHashHistory,
  type RouteComponent,
  type RouteRecordRaw,
} from 'vue-router'
import OverviewView from '@/features/overview/views/OverviewView.vue'
import ReleasesView from '@/features/releases/views/ReleasesView.vue'
import AuditView from '@/features/audit/views/AuditView.vue'
import DevicesView from '@/features/devices/views/DevicesView.vue'
import InspectorView from '@/features/inspector/views/InspectorView.vue'
import ConfigView from '@/features/config/views/ConfigView.vue'
import AccessView from '@/features/access/views/AccessView.vue'

/**
 * 导航分组。组内相邻渲染，组间一条分隔；公开概览独立成组，管理页按管理对象排列：
 * 成员与权限是管理基础，随后是设备、界面检视、配置、发布与审计。
 * 公开视图（public）对访客可见，管理视图由路由守卫拦回概览。
 */
export const NAV_GROUPS: {
  path: string
  title: string
  public: boolean
  permissions: string[]
  /** 工具型页：内容区全出血，占满顶栏之下的剩余高度 */
  flush?: boolean
  component?: unknown
}[][] = [
  [{ path: 'overview', title: '概览', public: true, permissions: [], component: OverviewView }],
  [
    {
      path: 'members',
      title: '成员与权限',
      public: false,
      permissions: ['access:read'],
      component: AccessView,
    },
    {
      path: 'devices',
      title: '设备',
      public: false,
      permissions: ['device:read'],
      component: DevicesView,
    },
    {
      path: 'inspector',
      title: '界面检视',
      public: false,
      permissions: ['device:write'],
      flush: true,
      component: InspectorView,
    },
    {
      path: 'config',
      title: '配置',
      public: false,
      permissions: ['config:read'],
      component: ConfigView,
    },
    {
      path: 'releases',
      title: '发布',
      public: false,
      permissions: ['ota:read'],
      component: ReleasesView,
    },
    {
      path: 'audit',
      title: '审计',
      public: false,
      permissions: ['audit:read'],
      flush: true,
      component: AuditView,
    },
  ],
]

const routes: RouteRecordRaw[] = [
  { path: '/', redirect: '/overview' },
  ...NAV_GROUPS.flat().map((item): RouteRecordRaw => ({
    path: `/${item.path}`,
    name: item.path,
    component: item.component as RouteComponent,
    meta: {
      title: item.title,
      public: item.public,
      permissions: item.permissions,
      flush: item.flush ?? false,
    },
  })),
  { path: '/:pathMatch(.*)*', redirect: '/overview' },
]

export const router = createRouter({
  history: createWebHashHistory(),
  routes,
})
