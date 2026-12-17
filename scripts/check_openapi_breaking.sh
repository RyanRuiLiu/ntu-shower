#!/bin/sh
# OpenAPI 破坏性变更检查：当前规格与基线分支对比。CI 与本地质量门共用。
# 基线缺少规格文件时跳过：那时没有可比较的旧契约（首次引入 protocol/openapi.json）。
set -eu
cd "$(dirname "$0")/.."

BASE_REF=${OASDIFF_BASE:-origin/main}
SPEC=protocol/openapi.json
OASDIFF_VERSION=v1.41.0

if ! git rev-parse --verify --quiet "$BASE_REF" >/dev/null; then
    echo "oasdiff: 基线 $BASE_REF 不存在，跳过"
    exit 0
fi
if ! git cat-file -e "$BASE_REF:$SPEC" 2>/dev/null; then
    echo "oasdiff: 基线 $BASE_REF 没有 $SPEC（首次引入），跳过"
    exit 0
fi

if ! command -v oasdiff >/dev/null 2>&1; then
    go install "github.com/oasdiff/oasdiff@$OASDIFF_VERSION"
    PATH="$(go env GOPATH)/bin:$PATH"
    export PATH
fi

oasdiff breaking --fail-on ERR --err-ignore scripts/oasdiff-ignore.txt "$BASE_REF:$SPEC" "$SPEC"
