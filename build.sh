#!/bin/sh
# 在 .venv 中安装 PyInstaller，把项目打包成单个可执行文件 dist/jetbrains-mocha-accent。
set -eu

NAME=jetbrains-mocha-accent
SOURCE=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)
VENV=$SOURCE/.venv
OUTPUT=$SOURCE/dist/$NAME

case "${1:-}" in
    "") ;;
    --clean)
        rm -rf "$VENV" "$SOURCE/build" "$OUTPUT"
        echo "已删除 .venv、build 和 dist/$NAME。"
        exit 0
        ;;
    -h | --help)
        echo "用法: ./build.sh [--clean]"
        echo "生成 dist/$NAME；--clean 删除虚拟环境和打包产物。"
        exit 0
        ;;
    *)
        echo "未知参数: $1" >&2
        exit 2
        ;;
esac

if [ "$(uname -s)" != Linux ] || [ "$(uname -m)" != x86_64 ]; then
    echo "只支持 Linux x86-64。" >&2
    exit 1
fi
PYTHON=$(command -v python3) || {
    echo "找不到 python3。" >&2
    exit 1
}
if ! "$PYTHON" -c 'import sys; sys.exit(sys.version_info < (3, 10))'; then
    echo "需要 Python 3.10 或更高版本。" >&2
    exit 1
fi
if ! "$PYTHON" -c 'import ensurepip, venv' 2>/dev/null; then
    echo "缺少 venv 模块（Debian/Ubuntu: sudo apt install python3-venv）。" >&2
    exit 1
fi
if ! "$PYTHON" -c 'import tkinter' 2>/dev/null; then
    echo "缺少 Tkinter，打包桌面界面需要它（Debian/Ubuntu: sudo apt install python3-tk）。" >&2
    exit 1
fi

if [ ! -x "$VENV/bin/python" ]; then
    "$PYTHON" -m venv "$VENV"
fi
"$VENV/bin/python" -m pip install --quiet --disable-pip-version-check "pyinstaller>=6,<7"

# PyInstaller 只能解析英文的 ldconfig 输出。
LC_ALL=C.UTF-8 "$VENV/bin/python" -m PyInstaller --noconfirm --clean --onefile --log-level WARN \
    --name "$NAME" \
    --distpath "$SOURCE/dist" --workpath "$SOURCE/build" --specpath "$SOURCE/build" \
    --add-data "$SOURCE/jetbrains_mocha_accent/data:jetbrains_mocha_accent/data" \
    "$SOURCE/main.py"
rm -rf "$SOURCE/build"

echo "已生成 $OUTPUT"
