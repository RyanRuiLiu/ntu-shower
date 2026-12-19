import { createPinia } from 'pinia'
import { createApp } from 'vue'
import App from './App.vue'
import { router } from './router'
import { useSessionStore } from './stores/session'

import './styles/tokens.css'
import './styles/base.css'
import './styles/layout.css'
import './styles/components.css'

const app = createApp(App)
app.use(createPinia())
app.use(router)

/** 访客与无管理面权限的已登录用户只进公开视图：深链到管理页一律落回概览。 */
router.beforeEach(async (to) => {
  const session = useSessionStore()
  await session.ensureReady()
  if (session.guest && !to.meta.public) return '/overview'
  const required = (to.meta.permissions as string[] | undefined) ?? []
  if (!session.canAccess(required)) return '/overview'
})

app.mount('#app')
