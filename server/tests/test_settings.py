"""应用配置：相对路径与环境值统一锚定到 server/。"""

from pathlib import Path

from app.core.config import BASE_DIR, Settings


def test_relative_paths_anchor_to_server_root() -> None:
    """相对路径不随启动目录漂移，避免在仓库根生成 data/ 与 ota_releases/。"""
    settings = Settings(db_path="data/test.db", ota_dir="ota", voice_dir="voice")

    assert Path(settings.db_path) == BASE_DIR / "data/test.db"
    assert Path(settings.ota_dir) == BASE_DIR / "ota"
    assert Path(settings.voice_dir) == BASE_DIR / "voice"


def test_absolute_paths_are_kept(tmp_path: Path) -> None:
    """生产环境注入的绝对路径原样保留。"""
    db_path = tmp_path / "test.db"
    ota_dir = tmp_path / "ota"
    voice_dir = tmp_path / "voice"
    settings = Settings(db_path=str(db_path), ota_dir=str(ota_dir), voice_dir=str(voice_dir))

    assert Path(settings.db_path) == db_path
    assert Path(settings.ota_dir) == ota_dir
    assert Path(settings.voice_dir) == voice_dir
