#!/usr/bin/env bash
# 构建 dsh-runtime-arm64 运行时包（施工指南 §6 W5/W6）。
#
# 流程（对齐上游 dsh-go）：
#   1) tooling/setup-toolchain.sh 安装 Temurin JDK17 / Flutter 3.47.7 / Android SDK；
#   2) runtime/build-runtime.sh <arch> 产出 rootfs / Node / DSH 运行时；
#   3) 打成 dsh-runtime-<arch>.tar.zst 并生成 sha256。
#
# 前置条件：WSL / Linux CI，bash、git、zstd、sha256sum 可用。
# 上游源码位置：默认 third_party/dsh-go（修剪后的 vendored 副本）；若修剪副本缺构建上下文，
# 用 DSH_GO_SRC 指向完整 dsh-go checkout（生产机 /tmp/dsh-go 即完整 depth1 clone）。
#
# 诚实记录：指南正文写的 `source tooling/env.sh` 在上游当前 HEAD 不存在；环境变量由
# setup-toolchain.sh 自身导出，env.sh 若存在则额外 source，缺失不报错。
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SRC="${DSH_GO_SRC:-$REPO_ROOT/third_party/dsh-go}"
ARCH="${1:-arm64-v8a}"
OUT_DIR="$REPO_ROOT/build/dsh-runtime"
OUT="$OUT_DIR/dsh-runtime-${ARCH}.tar.zst"

echo "[dsh-runtime-build] src=$SRC arch=$ARCH"

if [ ! -d "$SRC/tooling" ]; then
  echo "[dsh-runtime-build] ERROR: 上游 tooling 目录不存在：$SRC" >&2
  echo "  完整 checkout 示例：DSH_GO_SRC=/tmp/dsh-go bash scripts/dsh-runtime-build.sh" >&2
  exit 1
fi

# 1) 工具链
bash "$SRC/tooling/setup-toolchain.sh"
if [ -f "$SRC/tooling/env.sh" ]; then
  # shellcheck disable=SC1091
  source "$SRC/tooling/env.sh"
fi

# 2) 构建运行时
bash "$SRC/runtime/build-runtime.sh" "$ARCH"

# 3) 打包 + 校验
mkdir -p "$OUT_DIR"
RUNTIME_OUT="$SRC/runtime/out"
if [ ! -d "$RUNTIME_OUT" ]; then
  echo "[dsh-runtime-build] ERROR: 未找到构建产物目录 $RUNTIME_OUT" >&2
  exit 1
fi
tar -C "$RUNTIME_OUT" -cf - . | zstd -19 -o "$OUT"
sha256sum "$OUT" | tee "${OUT}.sha256"

echo "[dsh-runtime-build] built: $OUT"
