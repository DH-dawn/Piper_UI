#!/bin/sh
set -eu
app_dir=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
desktop_dir="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
mkdir -p "$desktop_dir"
quoted_path=$(printf '%s' "$app_dir/start.sh" | sed 's/[\\"`$]/\\&/g')
cat > "$desktop_dir/piper-control-portable.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=Piper 机械臂控制台（便携版）
Comment=Piper CAN control panel
Exec="$quoted_path"
Icon=applications-engineering
Terminal=false
Categories=Science;Engineering;
StartupNotify=true
EOF
printf '%s\n' '已添加到应用程序菜单：Piper 机械臂控制台（便携版）'
