#!/bin/bash
# Run from a checkout on macOS. Keep downloads and the compiled app out of Git.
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

mkdir -p models
model=models/yolov8n.pt
sha=f59b3d833e2ff32e194b5bb8e08d211dc7c5bdf144b90d2c8412c47ccfc83b36
verify() {
  echo "$sha  $1" | shasum -a 256 -c -
}
if [[ -f "$model" ]]; then
  verify "$model" || { echo "本地模型校验失败，请先检查或移走 $model。" >&2; exit 1; }
else
  download=$(mktemp models/download.XXXXXXXX)
  trap 'rm -f "$download"' EXIT
  curl -fLSs --retry 2 https://github.com/ultralytics/assets/releases/download/v8.4.0/yolov8n.pt -o "$download"
  verify "$download"
  mv "$download" "$model"
fi
bash mac/build.sh
