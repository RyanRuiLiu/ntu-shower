"""配置：全部来自环境变量（.env），不在代码里硬编码任何环境值。"""

from pathlib import Path

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

BASE_DIR = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=str(BASE_DIR / ".env"), env_file_encoding="utf-8", extra="ignore")

    db_path: str = str(BASE_DIR / "data/ntu-shower.db")
    #: 显式的数据库连接串（环境变量 DATABASE_URL）。留空时由 db_path 推导。
    #: 迁移工具与数据转换脚本用同一份来源，避免「迁移打的库和应用连的库」分叉。
    database_url: str = ""
    max_ota_bytes: int = 50 * 1024 * 1024  # OTA 上传/存储的单文件上限
    ota_dir: str = str(BASE_DIR / "ota_releases")  # APK 发布文件目录

    @field_validator("db_path", "ota_dir")
    @classmethod
    def anchor_paths(cls, value: str) -> str:
        """把相对环境值锚定到 server/：从其他目录启动也写同一份数据。"""
        path = Path(value)
        return str(path if path.is_absolute() else BASE_DIR / path)

    # ── 日志 ──
    # 应用日志级别（DEBUG/INFO/WARNING/ERROR）；uvicorn 的访问日志按其默认配置
    # 输出到 stdout（部署入口见 server/app/serve.py）
    log_level: str = "INFO"

    # ── 审计保留（NIST SP 800-92：按运维需要定保留期并执行）──
    # api_call 审计行的保留天数，过期行由每日清理任务删除
    audit_retention_days: int = 90

    # ── OTA 发布保留 ──
    # 磁盘上至多保留最近 N 个发布（新版登记时裁旧）。0.4.2 这类上一版要留作回滚点，
    # 因此 N 不能是 1；发布文件一个 ~1MB，无上限的积累没有意义。
    ota_release_keep: int = 5

    # ── 对外地址 ──
    # 对外基址：用于生成问题类型绝对引用、OIDC 回调地址、注销回跳地址与 API 资源标识。
    public_base_url: str = ""

    # ── 命令等待上限（秒）──
    # 是环境值：测试需要注入短超时，硬编码会导致依赖超时的用例无意义等待一分钟
    assign_timeout_s: float = 60.0
    settle_timeout_s: float = 60.0
    photo_timeout_s: float = 15.0

    # ── ADB 桥接 ──
    # 回环监听端口基址（每台设备顺延取用）。是环境值：测试与并行实例需要
    # 不同的端口段，硬编码会让"本机已占用该端口"变成测试失败。
    bridge_base_port: int = 15555

    # ── 命令确认等待 ──
    config_ack_timeout_s: float = 15.0  # 等待设备 config.update_ack 的时限
    #: 调试通道的 SSH 目标（部署侧事实，随部署改，不是运维旋钮）。曾是配置键，
    #: 2026-11-17 移入部署配置——调试卡片经 bridge 状态端点读到它。
    bridge_ssh_target: str = "<user>@<server-host>"

    # ── 入口限流 ──
    # 按凭据/地址分桶的请求限流（口径见 core/rate_limit.py）。测试套件在同一进程里
    # 发出成百上千请求，由测试夹具关闭，行为另由 tests/test_rate_limit.py 直接验证。
    rate_limit_enabled: bool = True

    # ── Casdoor OIDC（OAuth 2.0 / OpenID Connect）──
    #: Casdoor 签发者标识（iss），用于发现文档与令牌校验。
    oidc_issuer: str = ""
    #: 管理台 OIDC 客户端标识；回调地址、注销回跳地址与 API 资源标识由 public_base_url 推导。
    oidc_client_id: str = ""
    #: 管理台 OIDC 客户端密钥。
    oidc_client_secret: str = ""
    #: Casdoor 组织名，用于管理台搜索用户目录。
    casdoor_organization: str = ""
    #: Open Policy Agent Data API 基址（例如 http://opa:8181）。
    opa_url: str = ""
    #: 首位项目管理员所属的 Casdoor 用户 id；为空时不登记引导管理员。
    bootstrap_admin_subject: str = ""

    # ── 管理台会话 ──
    #: OIDC 授权事务 Cookie 签名密钥（Starlette SessionMiddleware）；由环境变量注入。
    session_secret: str = ""
    #: 会话空闲超时（秒），服务端按 web_sessions.last_seen_at 判定。
    session_idle_s: int = 30 * 24 * 60 * 60
    #: 会话绝对超时（秒），服务端按 web_sessions.created_at 判定。
    session_absolute_s: int = 90 * 24 * 60 * 60
    # 设备接入令牌校验默认强制开启。只在测试夹具里显式关闭——生产不留
    # 「不带凭据也能连」的旁路，这是安全默认值而不是长期双轨。
    require_device_token: bool = True
    # 设备自注册的 claim 令牌（AWS IoT fleet provisioning by claim 同型）：APK 构建期
    # 内置一枚全队共享的注册令牌，设备首次连接凭它换每台自己的接入凭据；信任位照旧
    # 由管理员在档案上点——注册只回答「这是我们的程序」，不等于信任。留空即注册
    # 通道关闭（fail closed）。泄露时轮换：换一枚重新构建 APK，库里凭据不受影响。
    device_enroll_token: str = ""

    @property
    def effective_database_url(self) -> str:
        """应用与迁移共用的连接串：显式值优先，否则由 db_path 推导。

        `as_posix()`：Windows 下的反斜杠路径放入 `sqlite:///` 会被解析为 URL 的一部分，
        与 `Path` 解析出的文件不一致；统一使用正斜杠，保证两端指向同一数据库。
        """
        return self.database_url or f"sqlite:///{Path(self.db_path).as_posix()}"

    @property
    def oidc_redirect_uri(self) -> str:
        """管理台 OIDC 回调地址（由对外基址推导）。"""
        return f"{self.public_base_url.rstrip('/')}/api/v1/auth/callback"

    @property
    def oidc_post_logout_redirect_uri(self) -> str:
        """RP-Initiated Logout 完成后回到管理台根地址（由对外基址推导）。"""
        return f"{self.public_base_url.rstrip('/')}/"

    @property
    def oidc_resource(self) -> str:
        """API 资源标识（RFC 8707 resource 参数，即 access token 的 aud）。"""
        return self.public_base_url.rstrip("/")


settings = Settings()
