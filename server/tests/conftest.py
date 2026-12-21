"""测试隔离与共享夹具：独立临时数据库、进程级单例清理与标准调用方身份。

fresh_db 从模板数据库复制独立临时文件，client 启动常驻 portal 的共享应用实例；
admin_headers 与 ops_headers 由测试假 Casdoor 签发 access token；_reset_process_singletons
与 _isolate_default_db 对每个用例自动生效，后者确保未声明 fresh_db 的用例也不会访问
仓库中的真实数据库与发布目录。
"""

import os
import shutil
from collections.abc import Iterator
from pathlib import Path

# 配置环境必须在导入 app 模块（含 config.Settings 实例化）之前提供：
# create_app 在密钥或 OIDC 配置缺失时拒绝启动，测试环境同样须提供。
os.environ.setdefault("SESSION_SECRET", "test-session-secret")
os.environ.setdefault("OIDC_ISSUER", "https://auth.example.test")
os.environ.setdefault("OIDC_CLIENT_ID", "ntu-shower-test")
os.environ.setdefault("OIDC_CLIENT_SECRET", "test-oidc-secret")
os.environ.setdefault("PUBLIC_BASE_URL", "https://shower.example.test")
os.environ.setdefault("OPA_URL", "http://opa.example.test")
os.environ.setdefault("CASDOOR_ORGANIZATION", "ryanliu")

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.core import config as config_module

ADMIN_USER = "admin"
OPS_USER = "ops-user"
TRUSTED_DEVICE_ID = "dev-test-0001"


@pytest.fixture(autouse=True)
def _disable_device_token_in_tests(monkeypatch: pytest.MonkeyPatch) -> None:
    """测试环境统一关闭设备接入凭据校验。

    生产环境默认强制校验（见 config.require_device_token），但网关用例关注帧协议与
    派生逻辑，逐条签发设备凭据只会为每个用例引入无关步骤。显式关闭属于测试夹具职责，
    并非生产侧旁路开关；凭据校验本身由 tests/test_auth_endpoints.py 单独验证。
    """
    from app.core import config as config_module

    monkeypatch.setattr(config_module.settings, "require_device_token", False)


@pytest.fixture(autouse=True)
def _fake_casdoor(monkeypatch: pytest.MonkeyPatch) -> None:
    """把令牌校验器与 Authlib 客户端的 HTTP 传输切换到进程内假 Casdoor。"""
    import httpx2
    from tests.fake_idp import CLIENT_ID, CLIENT_SECRET, FAKE_IDP, FAKE_OPA, ISSUER, OPA_URL, RESOURCE

    from app.modules.auth import authorizer as authz
    from app.modules.auth import directory, oidc

    FAKE_IDP.reset()
    FAKE_OPA.reset()
    transport = httpx2.MockTransport(FAKE_IDP.handle)
    verifier = oidc.TokenVerifier(
        issuer=ISSUER,
        audience=RESOURCE,
        client_id=CLIENT_ID,
        transport=transport,
    )
    monkeypatch.setattr(oidc, "_verifier", verifier)
    opa_transport = httpx2.MockTransport(FAKE_OPA.handle)
    monkeypatch.setattr(authz, "_client", authz.OPAClient(base_url=OPA_URL, transport=opa_transport))
    monkeypatch.setattr(
        directory,
        "_directory",
        directory.CasdoorDirectory(
            issuer=ISSUER,
            client_id=CLIENT_ID,
            client_secret=CLIENT_SECRET,
            organization="ryanliu",
            transport=transport,
        ),
    )
    monkeypatch.setitem(oidc.oauth.casdoor.client_kwargs, "transport", transport)
    oidc.oauth.casdoor.server_metadata.clear()


@pytest.fixture(autouse=True)
def _reset_process_singletons() -> Iterator[None]:
    """清空进程级单例，避免跨用例累积产生干扰。

    网关连接表、桥注册表之外，命令等待、事件订阅与按设备划分的帧锁同样属于进程内
    状态：应用实例在整个测试会话中共享（见 client），残留的挂起命令或订阅者会影响下一个用例。

    设备钟偏差同样属于此列：其值存于模块级字典，且**会改变派生结果**（起点由设备上报的
    `open_time` 平移得出，或回退至观测时刻，取决于是否存在偏差）。若不清除，前一个用例
    遗留的偏差会使后一个用例的会话起点发生额外平移。

    电源计划的进程内状态同样需要清理：残留的进行中重分配任务会使帧路径排入任务时携带
    上一用例的状态；残留的告警限频标记会使下一个用例的失败记录被误判为"已报告过"。
    """
    from app.contracts import DeviceCaps
    from app.core import device_automation, device_clock, events
    from app.core.connections import manager
    from app.modules.bridge.manager import registry
    from app.modules.device import commands as device_actions
    from app.modules.door import service as doors_service
    from app.modules.power import service as power_service
    from app.modules.session import scheduler as sessions_scheduler
    from app.modules.session import service as sessions_service

    def clear() -> None:
        manager._connections.clear()
        manager._generations.clear()
        manager._connected_at.clear()
        registry.reset()
        doors_service._device_locks.clear()
        device_actions._pending.clear()
        device_actions._config_pending.clear()
        device_actions._channel_waiting.clear()
        device_actions._channel_locks.clear()
        events._subscribers.clear()
        device_clock.clear()
        sessions_scheduler._workers.clear()
        sessions_scheduler._attempted.clear()
        # 与组合根一致：caps 提供器必须先于 start 装配（未装配即拒绝启动）。
        # 测试关注编排逻辑而非按设备换算，因此注入恒等桩；按设备取值的行为由
        # devices 域的测试覆盖。
        sessions_scheduler.register_caps_provider(lambda _session, _device_id: DeviceCaps())
        sessions_service._pending_assigns.clear()
        sessions_service._settled_subscribers.clear()
        # 与组合根一致：结算通知 power 取消尚未完成的 hold 重分配。
        sessions_service.subscribe_settled(power_service.on_session_settled)
        power_service._last_warn_at.clear()
        power_service._install_reboot_at.clear()
        # 执行器是进程级单例：清除上一个用例的 worker 与任务，再放行下一个用例。
        device_automation._reset()
        device_automation.start()

    clear()
    yield
    clear()


@pytest.fixture(autouse=True)
def _isolate_default_db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """未声明 fresh_db 的用例同样无法访问仓库中的真实数据库与发布目录。

    部分通路会将"写入审计记录"作为附带副作用（后台任务的 `_record` 日志与审计表双写），
    仅验证编排而不校验数据库内容的用例也会写入数据库；而 db_path 仅由 fresh_db 补丁，
    未使用该夹具的用例会将这些记录写入默认路径（开发数据库）。调度器测试每轮约泄漏 23 条审计
    记录至 `data/ntu-shower.db`，累积后在网页端表现为"后台任务全部失败"。

    因此隔离设为默认行为：每个用例的数据库与发布目录首先指向一次性临时文件。需要表结构的
    用例仍须显式使用 fresh_db；临时文件没有表，遗漏时会立即失败（`no such table`），
    而非静默写入错误位置。fresh_db 显式依赖本夹具，覆盖顺序因此确定。
    """
    monkeypatch.setattr(config_module.settings, "db_path", str(tmp_path / "undeclared.db"))
    monkeypatch.setattr(config_module.settings, "ota_dir", str(tmp_path / "undeclared-ota"))


@pytest.fixture(scope="session")
def _schema_template(tmp_path_factory: pytest.TempPathFactory) -> str:
    """会话级空库模板：表结构只建一次，之后每个用例复制这份文件。

    表结构走 **alembic upgrade head**，与生产建库同一来源——此前用 metadata
    create_all，约束（如 job_runs 的枚举 CHECK）取的是模型当前值，而生产库取的
    是迁移冻结值，两者漂移在任何测试里都不可见（2026-11-20 二楼事故的深层原因）。
    每用例执行一遍迁移要 15 毫秒以上，而结果完全相同；复制一个已完成迁移的空库
    文件是亚毫秒级操作，隔离性不变（每个用例仍是独立文件）。
    """
    base = tmp_path_factory.mktemp("schema-template")
    path = str(base / "template.db")
    server_dir = Path(__file__).resolve().parents[1]

    from alembic import command
    from alembic.config import Config

    os.environ["DATABASE_URL"] = f"sqlite:///{path}"
    try:
        alembic_cfg = Config(str(server_dir / "alembic.ini"))
        alembic_cfg.set_main_option("script_location", str(server_dir / "migrations"))
        command.upgrade(alembic_cfg, "head")
    finally:
        os.environ.pop("DATABASE_URL", None)
    return path


@pytest.fixture(scope="session")
def app(tmp_path_factory: pytest.TempPathFactory) -> FastAPI:
    """测试应用：挂载一个最小静态目录。

    生产组合要求 `web/dist` 存在；测试不依赖前端构建，用临时目录提供挂载点，
    其余路由与生产完全一致。
    """
    from app.main import create_app

    # 限流桶是进程内共享的：测试套件在一个会话里发出成百上千请求，会让限流本身
    # 成为随机失败源。这里关闭，限流行为由 tests/test_rate_limit.py 直接装配验证。
    config_module.settings.rate_limit_enabled = False
    web_dir = tmp_path_factory.mktemp("web-dist")
    (web_dir / "index.html").write_text("<!doctype html><title>test</title>", encoding="utf-8")
    return create_app(web_dir=web_dir)


@pytest.fixture(scope="session")
def openapi_spec(app: FastAPI) -> dict:
    """对外契约（/openapi.json）：test_permissions 以它对账字典与端点映射。"""
    return app.openapi()


@pytest.fixture
def fresh_db(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    _schema_template: str,
    _isolate_default_db: None,
) -> str:
    """切换至独立临时数据库并创建全部表。

    显式依赖 _isolate_default_db：先覆盖"未声明"路径，再覆盖为本用例的
    test.db；覆盖顺序由夹具依赖确定，不依赖同一作用域内的声明次序。

    表结构来自会话级模板的整文件复制（见 _schema_template）：隔离性与逐用例建表完全等价，
    耗时从 15 毫秒降至亚毫秒。桥接端口切换至测试段，命令超时收紧至 0.3 秒，避免依赖超时的
    用例无效等待；发布目录同样指向临时区域，测试写入的 APK 不会触及真实文件。
    """
    path = str(tmp_path / "test.db")
    monkeypatch.setattr(config_module.settings, "db_path", path)
    # 桥接端口按 xdist worker 分段：多 worker 并行时若共用固定端口，worker A 的
    # TCP 客户端会连接至 worker B 的桥，帧错位表现为 nonce 错乱（xdist 官方约定
    # worker 编号位于 PYTEST_XDIST_WORKER，形如 gw3）。每段 10 个端口，当前
    # bridge 测试的独特设备数 ≤3，余量充足；无 xdist 时使用 gw0 即原端口。
    worker = os.environ.get("PYTEST_XDIST_WORKER", "gw0")
    monkeypatch.setattr(
        config_module.settings,
        "bridge_base_port",
        25655 + int(worker.removeprefix("gw")) * 10,
    )
    monkeypatch.setattr(config_module.settings, "ota_dir", str(tmp_path / "ota_releases"))
    monkeypatch.setattr(config_module.settings, "assign_timeout_s", 0.3)
    monkeypatch.setattr(config_module.settings, "settle_timeout_s", 0.3)
    monkeypatch.setattr(config_module.settings, "photo_timeout_s", 0.3)
    # 目录存在性由 create_app 在装配时保证一次；应用实例共享后每个用例自行创建。
    Path(config_module.settings.ota_dir).mkdir(parents=True, exist_ok=True)
    shutil.copyfile(_schema_template, path)
    return path


@pytest.fixture
def admin_headers(fresh_db: str) -> dict[str, str]:
    """管理台调用方：项目管理员，拥有全部权限与全部设备范围。"""
    from tests import identity

    _ = fresh_db
    return identity.issue_headers(
        ADMIN_USER,
        ["*"],
        {"all_devices": True, "device_ids": []},
        display_name="测试管理员",
    )


@pytest.fixture
def ops_headers(fresh_db: str) -> dict[str, str]:
    """用户面调用方：session:write 与 device:photo 权限，全部设备范围。

    同时登记一台已受信设备 dev-test-0001：用户面操作类接口的鉴权链要求设备
    存在且已受信，需要现成目标的用例直接使用常量 TRUSTED_DEVICE_ID。
    """
    from tests import identity

    from app.db.base import utcnow
    from app.db.session import Database
    from app.modules.device import crud as devices_store

    database = Database(f"sqlite:///{Path(fresh_db).as_posix()}")
    try:
        with database.new_session() as session:
            devices_store.register(
                session,
                device_id=TRUSTED_DEVICE_ID,
                app_version="0.4.13",
                version_code=57,
                os_version="4.4.4",
                capabilities=[],
                ip="127.0.0.1",
                booted_at=utcnow(),
                seen_at=utcnow(),
            )
            devices_store.set_trusted(session, TRUSTED_DEVICE_ID, True)
    finally:
        database.dispose()
    return identity.issue_headers(
        OPS_USER,
        ["session:write", "device:photo"],
        {"all_devices": True, "device_ids": []},
        client_id="测试客户端",
        display_name="测试用",
    )


@pytest.fixture
def release_headers(fresh_db: str) -> dict[str, str]:
    """拥有独立 session:release 权限的调用方，全部设备范围。"""
    from tests import identity

    _ = fresh_db
    return identity.issue_headers(
        "releaser",
        ["session:release"],
        {"all_devices": True, "device_ids": []},
        display_name="释放测试",
    )


@pytest.fixture
def client(fresh_db: str, app: FastAPI) -> Iterator[TestClient]:
    """应用客户端：with 上下文持有常驻事件循环（portal）。

    应用实例由会话级 `app` 夹具构建一次并在整个测试会话中共享：应用对数据库路径无状态
    （连接按请求依据 settings 解析），逐用例切换数据库文件已提供隔离，重建实例仅会增加
    每个用例数十毫秒的无意义开销。

    常驻 portal 为必需条件：处理请求的循环上注册了需要跨请求存活的资源（如 ADB 桥
    的本地 TCP 监听器），若每次请求创建临时 portal，这些资源会随循环一起消失。

    客户端基址使用 HTTPS，与生产部署的 Secure Cookie 条件一致。
    """
    with TestClient(app, base_url="https://testserver") as c:
        yield c
