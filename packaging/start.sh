#!/bin/sh
set -eu
app_dir=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
log_dir="${XDG_STATE_HOME:-$HOME/.local/state}/piper-control"
mkdir -p "$log_dir"
unset PYTHONHOME PYTHONPATH QT_PLUGIN_PATH QT_QPA_PLATFORM_PLUGIN_PATH
exec "$app_dir/PiperControl" "$@" >> "$log_dir/startup.log" 2>&1
