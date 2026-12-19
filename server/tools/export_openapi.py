"""把当前应用的 OpenAPI 规格导出到 `protocol/openapi.json`。

网页端的 `src/api/schema.d.ts` 由这份规格经 openapi-typescript 生成
（`server/web` 的 `npm run openapi`），新鲜度由两端各自把守：

- 服务端 `tests/test_contract_sync.py` 断言入库规格与 `app.openapi()` 一致；
- CI 的 web job 从入库规格重新生成 schema.d.ts 并 `git diff --exit-code`。

改了接口形状后：`cd server && python -m tools.export_openapi`，再在
`server/web` 执行 `npm run openapi`。规格内容与运行时凭据无关，导入应用所需的
非空配置在此处注入仅存在于导出进程的占位值；导出走只提供 API 的组合，不依赖
网页端构建产物。
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

os.environ.setdefault("SESSION_SECRET", "openapi-export-only")
os.environ.setdefault("OPA_URL", "https://opa.example.test")
os.environ.setdefault("CASDOOR_ORGANIZATION", "ryanliu")
os.environ.setdefault("OIDC_ISSUER", "https://auth.example.test")
os.environ.setdefault("OIDC_CLIENT_ID", "ntu-shower-test")
os.environ.setdefault("OIDC_CLIENT_SECRET", "test-oidc-secret")
os.environ.setdefault("PUBLIC_BASE_URL", "https://shower.example.test")

from app.main import create_api_app

app = create_api_app()

REPO_ROOT = Path(__file__).resolve().parents[2]
TARGET = REPO_ROOT / "protocol" / "openapi.json"


def main() -> int:
    spec = json.dumps(app.openapi(), ensure_ascii=False, indent=1) + "\n"
    TARGET.write_text(spec, encoding="utf-8", newline="\n")
    print(f"已写出 {TARGET}（{len(app.openapi().get('paths', {}))} 条路径）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
