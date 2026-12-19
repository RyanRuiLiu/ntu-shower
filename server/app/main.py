"""ntu-shower 服务端入口：装配设备网关平面与各领域模块。

## 接口组织（版本化的统一资源树）

对外 HTTP 面统一挂 `/api/v1` 前缀（路径版本化，对外契约的破坏性变更升 v2）；
URL 只表达资源，不表达权限——谁能调用由 OPA 策略决定（RFC 6749 scope 仅表达
OIDC 标准客户端范围；管理台走 Casdoor OIDC 服务端会话，外部调用方持 Casdoor
签发的 access token；项目成员、角色与设备范围保存在项目 SQLite）：

- /api/v1/devices、/api/v1/doors     设备域：精简清单公开；runtime 档案与远程
                                      操作 device:read / device:write；分配/结算/
                                      拍照按 session:write / device:photo
- /api/v1/config                     配置域（config:read / config:write）
- /api/v1/auth                       Casdoor OIDC 登录/回调/注销、后端注销通知、
                                      当前调用方身份与「成员与权限」管理
                                      （access:read / access:write）
- /api/v1/ota、/ota/manifest         发布域：清单与下载公开，发布/下架/重推 ota:write；
                                      manifest 为设备硬编码契约（无前缀，路径冻结）
- /api/v1/audit                      审计域（audit:read）
- /api/v1/stream                     实时推送（公开，可按 device_id 过滤）
- /gateway/device                    设备 WS 网关（设备硬编码契约，路径冻结）
- /problems/{code}                   RFC 9457 问题类型登记表（type URI 的可解析目标）

模块按领域划分（modules/<域>），URL 按资源组织：/devices/* 由 devices、
sessions、bridge、config 各域按资源归属提供端点。网页端（web/dist）挂在根路径，
API 路由先注册，不会被静态文件抢走。

## 入口

生产与完整界面：`python -m app.serve`，或 `uvicorn app.main:create_app --factory`；
默认挂载 `web/dist`，缺构建产物即启动失败。只提供 API（测试、前端开发）：
`uvicorn app.main:create_api_app --factory`，不挂载网页端。
"""

from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.middleware.sessions import SessionMiddleware
from typing_extensions import TypedDict

from app.core import device_automation
from app.core.background import Background
from app.core.config import settings
from app.core.errors import install_error_handlers, problem_responses
from app.core.logging import configure_logging, log_event
from app.core.operation_ids import operation_id_for
from app.core.problems import REGISTRY
from app.core.rate_limit import RateLimitMiddleware
from app.core.version import APP_VERSION
from app.db.base import utcnow
from app.db.session import Database, run_with_session
from app.gateway.routes import router as gateway_router
from app.infrastructure import audit, retention
from app.modules.audit.routes import admin_router as audit_admin_router
from app.modules.auth import access as auth_access
from app.modules.auth.dependencies import install_route_permission_metadata
from app.modules.auth.oidc import OIDC_TX_COOKIE_NAME, OIDC_TX_MAX_AGE_S
from app.modules.auth.routes import router as auth_router
from app.modules.bridge.routes import admin_router as bridge_admin_router
from app.modules.bridge.routes import router as bridge_router
from app.modules.config import notifier as config_notifier
from app.modules.config.routes import admin_router as config_admin_router
from app.modules.device import push as devices_push
from app.modules.device import service as devices_service
from app.modules.device.routes import admin_router as devices_admin_router
from app.modules.device.routes import device_history_router as devices_device_history_router
from app.modules.device.routes import device_read_router as devices_device_read_router
from app.modules.device.routes import device_router as devices_device_router
from app.modules.device.routes import router as devices_router
from app.modules.door.routes import router as doors_router
from app.modules.freelist.routes import router as freelist_router
from app.modules.job.routes import admin_router as jobs_admin_router
from app.modules.ota.routes import admin_router as ota_admin_router
from app.modules.ota.routes import device_router as ota_device_router
from app.modules.ota.routes import router as ota_router
from app.modules.power import service as power_service
from app.modules.power.routes import router as power_router
from app.modules.session import scheduler as sessions_scheduler
from app.modules.session import service as sessions_service
from app.modules.session.routes import router as sessions_router
from app.modules.water.routes import router as water_router
from app.persistence import audit as command_audit_store

#: 要求浏览器每次回来验证的前端资源后缀。
STATIC_SUFFIXES = (".html", ".js", ".css")

#: 网页端构建产物目录：生产组合默认挂载；目录缺失时 StaticFiles 在装配期报错。
DEFAULT_WEB_DIR = Path(__file__).resolve().parent.parent / "web" / "dist"

#: SESSION_SECRET 缺失时的启动错误（OIDC 授权事务 Cookie 的签名密钥）。
ERR_SESSION_SECRET = (
    "SESSION_SECRET 未配置：OIDC 授权事务 Cookie 的签名密钥不能为空。"
    '在 .env / 环境变量里注入一枚随机值（如 `python -c "import secrets; print(secrets.token_urlsafe(32))"`）。'
)

#: OIDC 必需配置缺失时的启动错误前缀。
ERR_OIDC_CONFIG = "OIDC 配置不完整：需要设置 "


def _missing_oidc_settings() -> list[str]:
    """列出 OIDC 必需的配置项；PUBLIC_BASE_URL 用于推导回调地址与 API resource。"""
    required = {
        "OIDC_ISSUER": settings.oidc_issuer,
        "OIDC_CLIENT_ID": settings.oidc_client_id,
        "OIDC_CLIENT_SECRET": settings.oidc_client_secret,
        "PUBLIC_BASE_URL": settings.public_base_url,
        "OPA_URL": settings.opa_url,
        "CASDOOR_ORGANIZATION": settings.casdoor_organization,
    }
    return [name for name, value in required.items() if not value.strip()]


class HealthStatus(TypedDict):
    """存活探针的响应；version 使运维人员可快速确认线上运行版本。"""

    status: str
    name: str
    version: str


class ProblemDoc(BaseModel):
    """问题类型的可解析说明（RFC 9457 type URI 的目标）。"""

    code: str = Field(description="问题类型码（kebab-case，全局唯一）")
    title: str = Field(description="稳定简述，与问题响应体的 title 一致")
    status: int = Field(description="该类型默认的 HTTP 状态码")


def _abort_pending_commands_in_db(session: Session) -> int:
    return command_audit_store.abort_pending(session, utcnow())


async def _abort_pending_commands() -> None:
    """启动时收尾上一进程留下的 pending 命令（审计页不再永久显示进行中）。

    在 lifespan 里调而不是 init_schema：新表的建立归 Alembic（compose 的 migrate
    服务先于应用启动），init_schema 的旧建表阶段它们还不存在。
    """
    aborted = await run_with_session(_abort_pending_commands_in_db)
    if aborted:
        log_event("WARNING", "command.aborted-on-startup", "启动时收尾未完成命令", count=aborted)


def _probe_database(database: Database) -> None:
    with database.new_session() as session:
        session.execute(text("SELECT 1"))


def create_app(*, web_dir: Path | None = DEFAULT_WEB_DIR) -> FastAPI:
    """装配完整应用。

    `web_dir` 是要挂载的网页端构建产物目录；`None` 表示只提供 API（测试与前端
    开发）。传目录时由 StaticFiles 在装配期校验其存在，缺产物即启动失败，不做
    静默退化。
    """
    # 先装配日志：此后的初始化失败才有痕迹可查
    configure_logging(settings.log_level)
    Path(settings.ota_dir).mkdir(parents=True, exist_ok=True)

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        # 数据库是全应用唯一的会话来源；表结构归 Alembic（compose 的 migrate
        # 服务先于应用启动）。在此执行一次探活：数据库无法打开或不可写时立即失败，不延后至首个请求。
        _app.state.database = Database(settings.effective_database_url)
        await run_in_threadpool(_probe_database, _app.state.database)
        await run_with_session(auth_access.ensure_system_roles)
        await run_with_session(auth_access.ensure_bootstrap_admin, settings.bootstrap_admin_subject)
        # 间隔任务统一装配：各模块只提供「一轮做什么」，生命周期集中在这一个对象上。
        background.interval("power", power_service.TICK_INTERVAL_S, power_service.tick_once)
        background.interval(
            "sessions-reconcile", sessions_scheduler.RECONCILE_INTERVAL_S, sessions_scheduler.reconcile_once
        )
        background.interval("audit-prune", retention.PRUNE_INTERVAL_S, retention.prune_once)
        # 库维护：设备夜间关机后的静默窗口里归还滚动删除留下的空闲页（VACUUM）
        background.interval("maintenance", retention.VACUUM_INTERVAL_S, retention.maybe_vacuum)
        await _abort_pending_commands()
        # 设备自动化执行器是会话/电源状态变更的唯一串行边界：先于所有后台任务启动。
        # 续期阈值按设备取（[devices_service.device_caps] 从 facts 换算），上行合同
        # 由组合根装配——未装配时调度器拒绝启动，不静默退回默认值。
        sessions_scheduler.register_caps_provider(devices_service.device_caps)
        device_automation.start()
        power_service.start()
        background.start()
        # 事件驱动型任务保持自己的模型：按设备惰性起 worker，不占统一循环。
        sessions_scheduler.start()
        yield
        # 部署关闭的 1001 不在这里发：uvicorn 的 shutdown 先对全部连接发 1012、
        # 之后才进 lifespan——此处发码永远晚于它（2026-11-22 生产实证）。发码
        # 序列在部署入口 app/serve.py 的 Server 子类里，先于 uvicorn 的收尾。
        await sessions_scheduler.stop()
        await background.stop()
        await power_service.stop()
        await device_automation.stop()
        _app.state.database.dispose()

    # 调试 UI（/docs、/redoc）不对外：对外契约是 /openapi.json（外部调用方以其
    # 生成客户端），调试面没有消费方，暴露它只会泄露接口拓扑（OWASP API8）。
    # info.description 是外部调用方唯一的接口说明入口，描述认证方式与错误形状；
    # openapi.json 的其余部分只描述端点本身，不说明调用所需的认证信息。
    app = FastAPI(
        title="NTU Shower",
        version=APP_VERSION,
        description=(
            "浴室中控系统的对外 API。\n\n"
            "## 认证\n\n"
            "账号与凭据统一由 Casdoor 管理。公开访问限于 `GET /api/v1/devices`（精简清单）、"
            "`GET /api/v1/doors`、`GET /ota/manifest`、"
            "`GET /api/v1/ota/releases/{version}/download`、OIDC 登录/回调/注销与"
            "后端注销端点、`/healthz` 及 `/problems/{problem_code}`；"
            "`POST /api/v1/devices/enroll` 使用设备注册令牌。其余 API 端点要求 "
            "`Authorization: Bearer <Casdoor access token>` 或管理台服务端会话 Cookie；"
            "`GET /api/v1/auth/me` 仅要求已认证身份。\n\n"
            "外部调用方在 Casdoor 通过 OAuth 2.0 客户端凭据或授权码流程取得 access token，"
            f"请求令牌时以 RFC 8707 `resource={settings.oidc_resource}` 指定本 API 为受众；"
            "OAuth `scope` 仅表达标准客户端范围，不承载业务权限。\n\n"
            "管理台网页走 Casdoor OpenID Connect 登录（Authorization Code + PKCE S256），"
            "由服务端建立不透明会话 Cookie；退出登录通过 RP-Initiated Logout 回到 Casdoor，"
            "Casdoor 亦通过 OIDC Back-Channel Logout 通知撤销本地会话。\n\n"
            "## 授权\n\n"
            "身份由 Casdoor 认证；业务授权由唯一策略决策点 Open Policy Agent（OPA）判定。"
            "项目成员、角色与设备范围保存在项目 SQLite，由管理台「成员与权限」维护；"
            "会话与 Bearer token 共用同一策略执行路径。OPA 不可用时默认拒绝并返回 503。"
            "各端点所需权限见扩展字段 `x-required-permission`，资源范围见 "
            "`x-resource-scope`（`global` / `fleet` / `device` / `device-filter`）。\n\n"
            "## 错误\n\n"
            "非 2xx 响应一律 RFC 9457 problem+json：`type`（可分支的错误类别 URI）、"
            "`title`（稳定简述）、`detail`（本次的具体中文说明）。\n\n"
            "## WebSocket\n\n"
            "OpenAPI 不描述 WebSocket 端点，本节即两条 WebSocket 通道的全部契约；"
            "两者均经 WSS 接入（与 HTTPS 同端口、同证书）。\n\n"
            "- 推送通道 `wss://<host>/api/v1/stream`：面向网页端与外部订阅方，公开，"
            "无需认证。查询参数 `device_id`（可选）：指定后仅推送该设备的事件。\n"
            "  连接为服务端单向推送：客户端不得发送任何帧，服务端将任何来帧视为断开"
            "信号；链路保活由传输层 ping/pong 承担。帧为 JSON 文本，形状统一为"
            ' `{"type": "<事件类型>", "payload": {...}}`：\n'
            "  - `door.update`——喷头现态变化；payload 为该设备的完整现态"
            "（与 `GET /doors` 单台结果同构）；\n"
            "  - `device.update`——设备在场或档案变化；payload 为精简档案"
            "（device_id、name、online、retired）加 `at` 时间戳。\n"
            "  推送为尽力而为：服务端队列满时丢弃事件，断线窗口内的状态不随事件补发。"
            "恢复职责在客户端——重连后先调用 `GET /doors` 取全量现态，此后以推送为准。\n"
            "- 设备通道 `wss://<host>/gateway/device`：设备端拨入专用，路径冻结；"
            "帧结构带帧级协议版本，JSON Schema 见仓库 `protocol/schema/*.json`。"
        ),
        lifespan=lifespan,
        docs_url=None,
        redoc_url=None,
        generate_unique_id_function=operation_id_for,
    )
    install_error_handlers(app)
    audit.install_audit(app)
    # 配置保存 → 设备推送 + 定时器重算：两个订阅者各司一职，组合根装配（写侧
    # 不 import 任何订阅方，见 modules/config/notifier.py 的模块注释）。
    config_notifier.register(devices_push.on_config_change)
    config_notifier.register(sessions_scheduler.on_config_change)
    # 结算成功 → power 取消该学号尚未完成的 hold 重分配。写侧不 import power，
    # 订阅关系在组合根装配（与 config_notifier 同型）。
    sessions_service.subscribe_settled(power_service.on_session_settled)

    app.include_router(gateway_router)
    app.include_router(doors_router)
    app.include_router(sessions_router)
    app.include_router(devices_router)
    app.include_router(devices_admin_router)
    app.include_router(devices_device_router)
    # 字面量 /devices/link-events 必须先于 device_read_router 的 /{device_id} 注册，
    # 否则会被设备详情路由截走（Starlette 按注册顺序匹配，见 devices/routes.py）。
    app.include_router(devices_device_history_router)
    app.include_router(devices_device_read_router)
    app.include_router(freelist_router)
    app.include_router(power_router)
    app.include_router(config_admin_router)
    app.include_router(ota_router)
    app.include_router(ota_admin_router)
    app.include_router(ota_device_router)
    app.include_router(bridge_router)
    app.include_router(bridge_admin_router)
    app.include_router(audit_admin_router)
    app.include_router(jobs_admin_router)
    app.include_router(water_router)
    app.include_router(auth_router)
    install_route_permission_metadata(app)

    @app.get("/healthz", tags=["meta"], summary="存活探针")
    def health() -> HealthStatus:
        return {"status": "ok", "name": "ntu-shower", "version": APP_VERSION}

    @app.get(
        "/problems/{problem_code}",
        tags=["meta"],
        summary="问题类型说明",
        response_model=ProblemDoc,
        responses=problem_responses(404, 422),
    )
    def problem_doc(problem_code: str) -> ProblemDoc:
        """RFC 9457 type URI 的可解析目标：返回问题类型的稳定登记信息。

        问题响应体的 `type` 成员（/problems/<code>）指到这里；未登记的 code 按未
        找到的资源处理（404 problem+json）。
        """
        for problem in REGISTRY:
            if problem.code == problem_code:
                return ProblemDoc(code=problem.code, title=problem.title, status=problem.status)
        raise StarletteHTTPException(status_code=404)

    # 网页端挂在根路径：Vue3 单页的构建产物（默认 web/dist，由镜像构建期
    # npm run build 生成）。挂在全部 API 路由之后，未匹配路径才落到这里；
    # StaticFiles 对不存在的文件抛 404，经统一错误面回 problem+json——接口错误
    # 与未知路径都不伪装成 200 的 HTML。web_dir=None 是只提供 API 的组合
    # （测试与前端开发）；传目录时仍是 Starlette 的装配期校验。
    if web_dir is not None:
        app.mount("/", StaticFiles(directory=str(web_dir), html=True), name="web")

    # 前端资源要求浏览器每次都回来验一遍：no-cache 不是"不缓存"，而是带 ETag
    # 协商，没变 304，变了才重新下载。实时状态 API 则一律 no-store：不带任何缓存
    # 头时客户端（微信 iOS 的 wx.request 尤其激进）会启发式缓存 GET，下拉刷新
    # 拿到的是旧数据而 WS 推送才是新的——两份数据源打架，表现就是"刷新了但数据不动"。
    @app.middleware("http")
    async def revalidate_web_assets(request: Request, call_next: Callable[[Request], Awaitable[Response]]) -> Response:
        response = await call_next(request)
        if request.url.path.endswith(STATIC_SUFFIXES):
            response.headers["Cache-Control"] = "no-cache"
        elif request.url.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"
        return response

    # Authlib OIDC 授权事务 Cookie 使用 Starlette SessionMiddleware，与管理台服务端
    # 会话（web_sessions）分离。必须最后注册：add_middleware 越晚注册越靠外。
    if not settings.session_secret:
        raise RuntimeError(ERR_SESSION_SECRET)
    missing_oidc = _missing_oidc_settings()
    if missing_oidc:
        message = f"{ERR_OIDC_CONFIG}{'、'.join(missing_oidc)}"
        raise RuntimeError(message)
    app.add_middleware(
        SessionMiddleware,
        secret_key=settings.session_secret,
        session_cookie=OIDC_TX_COOKIE_NAME,
        max_age=OIDC_TX_MAX_AGE_S,
        same_site="lax",
        https_only=True,
    )

    # 限流在最外层：在会话解析、审计与业务逻辑之前拒绝超限请求。add_middleware
    # 越晚加越靠外，所以放在最后注册。
    if settings.rate_limit_enabled:
        app.add_middleware(RateLimitMiddleware)

    return app


background = Background()


def create_api_app() -> FastAPI:
    """只提供 API 的组合：不挂载网页端，用于服务端测试与前端开发。

    生产与本地完整界面走 `create_app()`（默认挂载 web/dist）。
    """
    return create_app(web_dir=None)
