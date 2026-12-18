# ADR-0026: 网页管理台重写为 Vue 3 单页

- 状态：Accepted
- 日期：2026-11-30
- 决策者：项目负责人
- 取代：ADR-0017 中「网页端是零构建静态文件」一项；其余部署决策不变

## 背景

旧网页端是零构建 ES 模块单页（`index.html` + `views/` 视图切换）。八类视图的规模下它的
维护成本已经见顶：无类型（接口形状漂移只能靠运行时发现）、无组件化（跨视图复用靠复制）、
无单测（纯函数逻辑只能手点）、无构建门禁（漏导入靠 eslint no-undef 事后拦——2026-11-10
的生产事故正是这一类）。交互一致性（通知、空态、错误态、令牌纪律）依赖人工对齐。

## 决策

- **技术栈**：Vue 3（`<script setup>`）+ Vite + TypeScript strict + Pinia + vue-router
  （hash 模式）+ openapi-fetch。源码在 `server/web/`，构建产物 `dist/` 由服务端托管
  在根路径（运行镜像多阶段构建里生成，见 Dockerfile）。
- **契约生成链**：服务端 `tools.export_openapi` 把 OpenAPI 规格导出到 `protocol/openapi.json`
  （pytest 守其与应用一致）；`server/web` 的 `npm run openapi` 从入库规格生成 `src/api/schema.d.ts`
  （CI web job 重新生成并 `git diff --exit-code`）。视图不直接出网，网络访问只经
  `src/api/index.ts`。
- **门禁随代码**：eslint + stylelint（令牌纪律）+ vitest（纯函数单测）+ `npm run build`
  （内含 vue-tsc 类型门禁），CI web job 与 `scripts/check.sh` 逐条对应。
- **旧树删除**：`server/web` 整体移除，不保留过渡层——同一时刻只有一份网页端，不存在
  「哪边是现役」的问题。
- **API 公开面不动**：小程序与 flash-app 是同一批端点的消费方，本决策不涉及任何接口
  形状变更。

## 备选方案

- **继续采用零构建手写方案**：类型与单元测试的缺口无法解决，规模继续增长只会进一步恶化。
- **保留旧树并行、逐页切换**：兼容层是负债（同一事实两处维护），切换期两套交互口径
  并存，违背「不兜底」的项目约定。
- **Taro + React 跨端方案**：在 ADR-0017 时期已评估并删除（两个页面的规模撑不起接入
  成本），本决策下页面规模依旧不需要它。

## 后果

- 引入 Node 构建步骤：镜像构建增加一个 stage；本地启动服务端前需在 `server/web` 构建一次
  （开发用 Vite dev server 时代理到后端，不受影响）。
- 换来类型完整性（接口形状漂移在 vue-tsc/schema 对账两层暴露）、纯函数单测、
  组件化与统一交互口径。
- `server/web/core/contract.js` 生成物随旧树退役；`sync_contracts.py` 不再产出网页端
  常量，网页端取数全部走生成的类型。
- 旧 `test_web_apis.py`（网页取数 URL 与 openapi 逐条对账，2026-11-22 审计页 404 事故的
  钉子）由类型链取代：`client.GET('/api/v1/…')` 的路径字面量在 vue-tsc 处对 schema.d.ts
  校验，schema.d.ts 又被逐字节守卫锚回应用——URL 漂移在构建期即红。旧
  `test_web_styles.py` 的标记语义契约（内联样式、运行时几何只写自定义属性、动作列、
  按钮组件体系、表格时刻、设备名单一实现、看板按 job 分组）迁到网页端的
  `src/fitness.test.ts`。
