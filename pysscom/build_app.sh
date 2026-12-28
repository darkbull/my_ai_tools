#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

APP_NAME="PySSCOM"
ENTRY_FILE="pysscom.py"
ICON_PNG="icon.png"
BUILD_DIR="$SCRIPT_DIR/build"
DIST_DIR="$SCRIPT_DIR/dist"
ICONSET_DIR="$BUILD_DIR/icon.iconset"
ICON_ICNS="$BUILD_DIR/icon.icns"

# 优先使用项目内的虚拟环境（如果存在）
if [[ -x "$SCRIPT_DIR/.venv/bin/python3" ]]; then
  PYTHON_BIN="$SCRIPT_DIR/.venv/bin/python3"
elif [[ -x "$SCRIPT_DIR/venv/bin/python3" ]]; then
  PYTHON_BIN="$SCRIPT_DIR/venv/bin/python3"
else
  PYTHON_BIN="$(command -v python3 || true)"
fi

if [[ -z "$PYTHON_BIN" ]]; then
  echo "错误: 未找到 python3，请先安装 Python 3。" >&2
  exit 1
fi

if [[ ! -f "$ENTRY_FILE" ]]; then
  echo "错误: 未找到入口文件 $ENTRY_FILE" >&2
  exit 1
fi

# 检查依赖
MISSING_PKGS=()
"$PYTHON_BIN" -c "import PyInstaller" 2>/dev/null || MISSING_PKGS+=("pyinstaller")
"$PYTHON_BIN" -c "import PyQt6" 2>/dev/null || MISSING_PKGS+=("PyQt6")
"$PYTHON_BIN" -c "import serial" 2>/dev/null || MISSING_PKGS+=("pyserial")

if [[ ${#MISSING_PKGS[@]} -gt 0 ]]; then
  echo "错误: 当前 Python 环境 ($PYTHON_BIN) 缺少依赖: ${MISSING_PKGS[*]}" >&2
  echo "请先执行: \"$PYTHON_BIN\" -m pip install ${MISSING_PKGS[*]}" >&2
  exit 1
fi

# 从 pysscom.py 自动读取版本号
APP_VERSION="$("$PYTHON_BIN" - << 'EOF'
import ast
from pathlib import Path

tree = ast.parse(Path("pysscom.py").read_text(encoding="utf-8"))
vals = {}
for node in tree.body:
    if isinstance(node, ast.Assign):
        for t in node.targets:
            if isinstance(t, ast.Name) and t.id in ("VERSION_MAJOR", "VERSION_MINOR", "VERSION_DATE"):
                vals[t.id] = ast.literal_eval(node.value)
major = vals.get("VERSION_MAJOR", 0)
minor = vals.get("VERSION_MINOR", 0)
date = vals.get("VERSION_DATE", "")
print(f"{major}.{minor}.{date}" if date else f"{major}.{minor}")
EOF
)"

echo "==> 开始打包 $APP_NAME v$APP_VERSION"
echo "==> Python: $PYTHON_BIN"

# 清理旧构建产物
rm -rf "$BUILD_DIR" "$DIST_DIR/$APP_NAME" "$DIST_DIR/$APP_NAME.app" "$SCRIPT_DIR/$APP_NAME.spec"
mkdir -p "$BUILD_DIR" "$DIST_DIR"

# 使用 macOS 自带 sips + iconutil 将 icon.png 转换为 icon.icns
ICON_ARGS=()
DATA_ARGS=()
if [[ -f "$ICON_PNG" ]]; then
  DATA_ARGS+=(--add-data "$ICON_PNG:.")
  if command -v sips >/dev/null 2>&1 && command -v iconutil >/dev/null 2>&1; then
    echo "==> 正在生成 macOS 图标 ($ICON_ICNS)..."
    mkdir -p "$ICONSET_DIR"
    for size in 16 32 128 256 512; do
      sips -z "$size" "$size" "$ICON_PNG" --out "$ICONSET_DIR/icon_${size}x${size}.png" >/dev/null
      double=$((size * 2))
      sips -z "$double" "$double" "$ICON_PNG" --out "$ICONSET_DIR/icon_${size}x${size}@2x.png" >/dev/null
    done
    iconutil -c icns "$ICONSET_DIR" -o "$ICON_ICNS"
    ICON_ARGS+=(--icon "$ICON_ICNS")
  else
    echo "提示: 未找到 sips 或 iconutil，跳过 .icns 生成（仅内置 icon.png）。"
  fi
fi

# 执行 PyInstaller 打包（macOS .app 推荐使用 --onedir + --windowed）
echo "==> 正在运行 PyInstaller..."
"$PYTHON_BIN" -m PyInstaller \
  --name "$APP_NAME" \
  --windowed \
  --onedir \
  --noconfirm \
  --clean \
  --osx-bundle-identifier "com.local.pysscom" \
  --hidden-import "serial.tools.list_ports" \
  "${ICON_ARGS[@]}" \
  "${DATA_ARGS[@]}" \
  "$ENTRY_FILE"

APP_BUNDLE="$DIST_DIR/$APP_NAME.app"
INFO_PLIST="$APP_BUNDLE/Contents/Info.plist"

# 写入版本号到 Info.plist
if [[ -f "$INFO_PLIST" && -x "/usr/libexec/PlistBuddy" ]]; then
  /usr/libexec/PlistBuddy -c "Set :CFBundleShortVersionString $APP_VERSION" "$INFO_PLIST" 2>/dev/null \
    || /usr/libexec/PlistBuddy -c "Add :CFBundleShortVersionString string $APP_VERSION" "$INFO_PLIST"
  /usr/libexec/PlistBuddy -c "Set :CFBundleVersion $APP_VERSION" "$INFO_PLIST" 2>/dev/null \
    || /usr/libexec/PlistBuddy -c "Add :CFBundleVersion string $APP_VERSION" "$INFO_PLIST"
fi

echo ""
echo "✅ 打包完成！"
echo "   应用路径: $APP_BUNDLE"
echo "   版本信息: v$APP_VERSION"
echo "   应用大小: $(du -sh "$APP_BUNDLE" | awk '{print $1}')"
echo ""
echo "提示："
echo "  - 直接启动: open \"$APP_BUNDLE\""
echo "  - 安装到应用程序: cp -R \"$APP_BUNDLE\" /Applications/"
echo "  - 若 macOS 提示损坏或无法验证: xattr -cr \"$APP_BUNDLE\""
