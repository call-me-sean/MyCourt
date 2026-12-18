#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/.."
version=1.0
name="MyCourt｜球场集锦剪辑.app"
stage=$(mktemp -d "$PWD/.mycourt-build.XXXXXXXX")
trap 'rm -rf "$stage"' EXIT
bundle="$stage/$name"
app="$bundle/Contents"
res="$app/Resources"
mkdir -p "$app/MacOS" "$app/Helpers" "$res"
cat > "$app/Info.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
<key>CFBundleExecutable</key><string>Court</string>
<key>CFBundleIdentifier</key><string>local.xiaomu.courtcuts</string>
<key>CFBundleDisplayName</key><string>MyCourt｜球场集锦剪辑</string>
<key>CFBundleName</key><string>MyCourt｜球场集锦剪辑</string>
<key>CFBundleShortVersionString</key><string>$version</string>
<key>CFBundleVersion</key><string>$version</string>
<key>CFBundleIconFile</key><string>Court</string>
<key>CFBundlePackageType</key><string>APPL</string>
<key>LSMinimumSystemVersion</key><string>14.0</string>
<key>NSHighResolutionCapable</key><true/>
<key>NSDocumentsFolderUsageDescription</key><string>读取进球片段，保存勾选记录和剪辑日志。</string>
<key>NSMoviesFolderUsageDescription</key><string>读取所选球局原片，导出本机集锦。</string>
</dict></plist>
PLIST
cp mac/{home.html,select.html,target.html,Court.icns} "$res/"
swiftc -swift-version 5 -target "$(uname -m)-apple-macos14.0" \
  -module-cache-path "$stage/modules" mac/main.swift -o "$app/MacOS/Court"
swiftc -swift-version 5 -target "$(uname -m)-apple-macos14.0" -parse-as-library \
  -module-cache-path "$stage/modules" mac/PortraitDetector.swift -o "$app/Helpers/PortraitDetector"
codesign --force --sign - "$app/Helpers/PortraitDetector"
codesign --force --sign - "$bundle"
codesign --verify --deep --strict "$bundle"
if [[ -e "$name" ]]; then
  if [[ -L "$name" || "$(plutil -extract CFBundleIdentifier raw "$name/Contents/Info.plist")" != local.xiaomu.courtcuts ]]; then
    echo "同名文件无法确认为 MyCourt，已停止替换。" >&2
    exit 1
  fi
  mv "$name" "$stage/previous.app"
fi
if ! mv "$bundle" "$name"; then
  if [[ -d "$stage/previous.app" ]]; then
    mv "$stage/previous.app" "$name" || { trap - EXIT; echo "请从 $stage 恢复原应用。" >&2; }
  fi
  exit 1
fi
echo "MyCourt $version 已构建到 $PWD/$name"
