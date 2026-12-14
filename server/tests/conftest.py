"""测试隔离与共享夹具：独立临时库、进程级单例清理、标准调用方身份。

五个夹具的组合约定：fresh_db 是根（模板库复制出的独立临时文件），admin_headers
与 ops_headers 在其上登记身份，client 起常驻 portal 的应用（实例全会话共享）；
_reset_process_singletons 与 _isolate_default_db 对每个用例自动生效——后者保证
没声明 fresh_db 的用例也碰不到仓库里的真实库与发布目录。
"""

import os
import shutil
from collections.abc import Iterator
from pathlib import Path

# SESSION_SECRET 必须在 app 模块（含 config.Settings 实例化）导入之前就位：
# create_app 在密钥缺失时拒绝启动，这是生产语义，测试环境同样要给出密钥。
os.environ.setdefault("SESSION_SECRET", "test-session-secret")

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

    生产默认强制校验（见 config.require_device_token），但网关用例关注的是帧协议与
    推导，逐条签发设备凭据只会把无关噪声塞进每个用例。显式关闭属于测试夹具职责，
    不是生产侧的旁路开关；凭据校验本身由 tests/test_auth_endpoints.py 单独验证。
    """
    from app.core import config as config_module

    monkeypatch.setattr(config_module.settings, "require_device_token", False)


@pytest.fixture(autouse=True)
def _reset_process_singletons() -> Iterator[None]:
    """清空进程级单例：跨用例累积产生伪影。

    网关连接表、桥注册表之外，命令等待、事件订阅与按设备分的那组帧锁也是进程内
    状态：应用实例全会话共享（见 client），残留的挂起命令或订阅者会泄漏进下一个用例。

    设备钟偏差同样在此列：它存在模块级字典里，而**它会改变推导结果**（起点由设备报的
    `open_time` 平移而来还是退回观测时刻，取决于有没有偏差）。不清理的话，前一个用例
    留下的偏差会让后一个用例的会话起点凭空平移一段。

    电源计划的进程内状态也一样。在途的重分配任务留着，帧路径的排入就带着上一个用例的
    残影；警告限频标记留着，下一个用例的失败留痕会被误判成"刚说过"。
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
    from app.modules.voice import service as voice_service

    def clear() -> None:
        manager._connections.clear()
        manager._generations.clear()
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
        # 测试关心的是编排而不是按设备换算，注入恒等桩——按设备取值的行为由
        # devices 域自己的测试覆盖。
        sessions_scheduler.register_caps_provider(lambda _session, _device_id: DeviceCaps())
        sessions_service._pending_assigns.clear()
        sessions_service._settled_subscribers.clear()
        # 与组合根一致：结算通知 power 取消尚未完成的 hold 重分配。
        sessions_service.subscribe_settled(power_service.on_session_settled)
        power_service._last_warn_at.clear()
        power_service._install_reboot_at.clear()
        voice_service._tasks.clear()
        # 执行器是进程级单例：清掉上一个用例的 worker/任务，再放行下一个用例。
        device_automation._reset()
        device_automation.start()

    clear()
    yield
    clear()


@pytest.fixture(autouse=True)
def _isolate_default_db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """没带 fresh_db 的用例也碰不到仓库里的真实库与发布目录。

    有些通路把"审计落库"当副作用顺手发生（后台任务的 `_record` 日志与审计表同路双写），
    只验编排、不断言库内容的用例于是也在写库；而 db_path 只有 fresh_db 补丁，没带它的
    用例就把这些行写进了默认路径——开发库。调度器测试每跑一轮漏约 23 行审计进
    `data/ntu-shower.db`，攒起来在网页端像"后台任务全失败"。

    所以隔离下沉为默认：每个用例的库与发布目录都先指到一次性临时文件。需要表结构的
    用例仍必须显式带 fresh_db——临时文件没有表，漏带会当场炸（`no such table`），
    而不是静默写错地方。fresh_db 显式依赖本夹具，覆盖顺序因此是确定的。
    """
    monkeypatch.setattr(config_module.settings, "db_path", str(tmp_path / "undeclared.db"))
    monkeypatch.setattr(config_module.settings, "ota_dir", str(tmp_path / "undeclared-ota"))
    monkeypatch.setattr(config_module.settings, "voice_dir", str(tmp_path / "undeclared-voice"))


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
    """换到独立临时库并建好全部表。

    显式依赖 _isolate_default_db：先落到的"未声明"路径之上，再覆盖成本用例的
    test.db——覆盖顺序靠夹具依赖钉死，不靠同一作用域内的声明次序。

    表结构来自会话级模板的整文件复制（见 _schema_template）：隔离性与逐用例
    建表完全等价，成本从 15 毫秒降到亚毫秒。桥端口换到测试段，命令超时收紧到
    0.3 秒，依赖超时的用例不白等；发布目录同入临时区，测试写下的 APK 不会
    碰到真实文件。
    """
    path = str(tmp_path / "test.db")
    monkeypatch.setattr(config_module.settings, "db_path", path)
    # 桥端口按 xdist worker 分段：多 worker 并行时共用同一固定端口，A worker 的
    # TCP 客户端会连进 B worker 的桥，帧串位表现为 nonce 错乱（xdist 官方约定
    # worker 编号在 PYTEST_XDIST_WORKER，形如 gw3）。每段 10 个端口，当前
    # bridge 测试的独特设备数 ≤3，余量充分；无 xdist 时回到 gw0 即原端口。
    worker = os.environ.get("PYTEST_XDIST_WORKER", "gw0")
    monkeypatch.setattr(
        config_module.settings,
        "bridge_base_port",
        25655 + int(worker.removeprefix("gw")) * 10,
    )
    monkeypatch.setattr(config_module.settings, "ota_dir", str(tmp_path / "ota_releases"))
    monkeypatch.setattr(config_module.settings, "voice_dir", str(tmp_path / "voice"))
    monkeypatch.setattr(config_module.settings, "assign_timeout_s", 0.3)
    monkeypatch.setattr(config_module.settings, "settle_timeout_s", 0.3)
    monkeypatch.setattr(config_module.settings, "photo_timeout_s", 0.3)
    # 目录存在性由 create_app 在装配时保证一次；共享应用后每个用例自己补
    Path(config_module.settings.ota_dir).mkdir(parents=True, exist_ok=True)
    shutil.copyfile(_schema_template, path)
    return path


@pytest.fixture
def admin_headers(fresh_db: str) -> dict[str, str]:
    """管理台调用方：全部权限密钥（*）——面板即操作台，代操作全部动作。"""
    from app.db.session import Database
    from app.modules.auth import crud

    database = Database(f"sqlite:///{Path(fresh_db).as_posix()}")
    try:
        with database.new_session() as session:
            crud.create_user(session, ADMIN_USER, "测试管理员")
            issued = crud.issue_key(session, ADMIN_USER, "测试密钥", ["*"], ["*"])
    finally:
        database.dispose()
    assert issued is not None
    _, token = issued
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def ops_headers(fresh_db: str) -> dict[str, str]:
    """用户面调用方：sessions:write + devices:photo，作用域通配。

    同时登记一台已信任设备 dev-test-0001：用户面操作类接口的守卫链要求设备
    存在且已信任，需要现成目标的用例直接用常量 TRUSTED_DEVICE_ID。
    """
    from app.db.base import utcnow
    from app.db.session import Database
    from app.modules.auth import crud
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
            crud.create_user(session, OPS_USER, "测试用")
            issued = crud.issue_key(session, OPS_USER, "测试密钥", ["sessions:write", "devices:photo"], ["*"])
    finally:
        database.dispose()
    assert issued is not None
    _, token = issued
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def client(fresh_db: str, app: FastAPI) -> Iterator[TestClient]:
    """应用客户端：with 上下文持有常驻事件循环（portal）。

    应用实例由会话级 `app` 夹具构建一次、全会话共享：应用对数据库路径无状态
    （连接在请求时按 settings 解析），逐用例换库文件已提供隔离，重建实例纯属
    每个用例几十毫秒的白花开销。

    常驻 portal 是必须的：处理请求的循环上注册了需要跨请求存活的资源（如 ADB 桥
    的本地 TCP 监听器），每次请求自建临时 portal 会让它们随循环一起消失。
    """
    with TestClient(app) as c:
        yield c
