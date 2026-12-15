#!/bin/bash
# Run from a checkout on macOS.
set -euo pipefail
cd "$(dirname "$0")"
for tool in uv ffmpeg ffprobe swiftc codesign; do
  command -v "$tool" >/dev/null || { echo "缺少 $tool，请按 README.md 安装依赖。" >&2; exit 1; }
done
xcrun --find swiftc >/dev/null
encoders=$(ffmpeg -hide_banner -encoders 2>/dev/null)
[[ "$encoders" == *libx264* ]] || { echo "FFmpeg 需要支持 libx264。" >&2; exit 1; }

if [[ ! -x .venv/bin/python ]]; then
  uv venv --python 3.11 .venv
fi
.venv/bin/python -c 'import sys; sys.exit(0 if sys.version_info[:2] == (3, 11) else "请使用 Python 3.11 的 .venv")'
uv pip install --python .venv/bin/python -r requirements.txt

bash mac/build.sh
