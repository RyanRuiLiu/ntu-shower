"""ADR 索引与文件集合的对账。

索引是读者找到决策的唯一入口；新增 ADR 而漏更索引，等于让它从目录里消失。
"""

import re
from pathlib import Path

ADR_DIR = Path(__file__).resolve().parents[2] / "docs" / "adr"
INDEX = ADR_DIR / "README.md"

_LINK = re.compile(r"\((\d{4}-[a-z0-9-]+\.md)\)")


def _files() -> set[str]:
    return {path.name for path in ADR_DIR.glob("*.md") if path.name != INDEX.name}


def _indexed() -> set[str]:
    return set(_LINK.findall(INDEX.read_text(encoding="utf-8")))


def test_every_adr_file_is_indexed() -> None:
    missing = sorted(_files() - _indexed())
    assert not missing, f"ADR 文件未进索引：{missing}"


def test_every_indexed_link_has_a_file() -> None:
    dangling = sorted(_indexed() - _files())
    assert not dangling, f"索引指向不存在的文件：{dangling}"
