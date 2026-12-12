#!/bin/sh
# 项目质量门的本地入口：对应 CI 的本地可执行部分；actionlint 与 lychee 仅在 CI 执行。
# 用法：sh scripts/check.sh
set -eu
cd "$(dirname "$0")/../server"

PY=.venv/bin/python
LINT_IMPORTS=.venv/bin/lint-imports
if [ -x .venv/Scripts/python.exe ]; then
    PY=.venv/Scripts/python.exe
    LINT_IMPORTS=.venv/Scripts/lint-imports.exe
fi

"$PY" -m ruff format --check app tests
"$PY" -m ruff check app tests
"$PY" -m mypy app --strict
"$LINT_IMPORTS"
# semgrep 用 uvx 隔离运行，不进应用依赖，也不依赖 pre-commit 的配置暂存状态。
# 与 CI 使用同一组规则；一次扫描三端，项目规则单独一段便于定位。
semgrep() {
    uvx --from semgrep==1.189.0 semgrep "$@"
}
semgrep scan \
    --config p/python --config p/security-audit \
    --config p/javascript --config p/typescript --config p/kotlin \
    --exclude '*.vue' --exclude '*.d.ts' \
    app web/src ../android/app/src/main --error --quiet
semgrep scan --config ../.semgrep.yml .. --error --quiet
"$PY" -m pytest -q --cov=app --cov-report=term-missing
# OpenAPI 破坏性变更：与基线分支的已入库规格对比（脚本内处理首次引入的跳过）。
( cd .. && sh scripts/check_openapi_breaking.sh )
# 网页端门禁：eslint、stylelint、vitest + 覆盖率、构建（含 vue-tsc）、
# schema.d.ts 对账。命令链只在 package.json 的 verify 里维护一份。
( cd web && npm run verify )
( cd .. && npx --yes markdownlint-cli2@0.24.2 "*.md" "docs/*.md" "docs/adr/*.md" "deploy/*.md" ".github/*.md" )
