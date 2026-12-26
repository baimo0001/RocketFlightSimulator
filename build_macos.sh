#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"

python="${PYTHON:-.venv/bin/python}"
arch="$("$python" -c 'import platform; print(platform.machine())')"
if [[ "$(uname -s)" != Darwin || ( "$arch" != arm64 && "$arch" != x86_64 ) ]]; then
    echo 'Use a native arm64 or x86_64 Python environment on macOS.' >&2
    exit 1
fi

# Only an explicit request submits a build to Apple. No credentials in the repository.
identity=""
if [[ $# -gt 0 ]]; then
    if [[ $# != 1 || "$1" != --notarize || -z "${RFS_MAC_IDENTITY:-}" || -z "${RFS_NOTARY_PROFILE:-}" ]]; then
        echo 'Use --notarize with RFS_MAC_IDENTITY and RFS_NOTARY_PROFILE.' >&2
        exit 2
    fi
    identity="$RFS_MAC_IDENTITY"
    if [[ "$identity" != "Developer ID Application: "* ]] || ! security find-identity -v -p codesigning | grep -F "\"$identity\"" >/dev/null; then
        echo 'Missing Developer ID Application identity.' >&2
        exit 2
    fi
    set -- --codesign-identity "$identity"
fi
export MPLBACKEND=TkAgg
"$python" -m tools.ci.bundle_docs
"$python" -m tools.bundle_fonts build/plot-index
"$python" -m PyInstaller --noconfirm --onedir --windowed "$@" --name RocketFlightSimulator \
    --target-architecture "$arch" --osx-bundle-identifier io.github.baimo0001.rocketflightsimulator \
    --hidden-import matplotlib.backends.backend_pdf --hidden-import matplotlib.backends.backend_svg \
    --hidden-import matplotlib.backends.backend_ps --hidden-import matplotlib.backends.backend_pgf \
    --add-data 'examples:examples' --collect-data jsonschema_specifications --collect-data scipy.stats --add-data 'build/user-manual/docs:docs' \
    --add-data 'build/user-manual/README.md:.' --add-data 'LICENSE:.' --add-data 'build/user-manual/CHANGELOG.md:.' --add-data 'THIRD_PARTY_NOTICES.md:.' \
    --add-data 'build/plot-index:rocket/assets/mpl' --add-data 'rocket/assets:rocket/assets' app.py

app='dist/RocketFlightSimulator.app'
version="$("$python" -c 'from rocket import __version__; print(__version__)')"
"$python" - "$app/Contents/Info.plist" "$version" <<'PY'
import pathlib
import plistlib
import sys

path = pathlib.Path(sys.argv[1])
with path.open('rb') as stream:
    info = plistlib.load(stream)
info['CFBundleName'] = info['CFBundleDisplayName'] = 'RocketFlightSimulator'
version = sys.argv[2]
info['CFBundleShortVersionString'] = version.split('.dev')[0].split('rc')[0]
info['CFBundleVersion'] = version.replace('.dev', 'd').replace('rc', 'fc')
info['RFSVersion'] = version
with path.open('wb') as stream:
    plistlib.dump(info, stream)
PY
[[ "$(lipo -archs "$app/Contents/MacOS/RocketFlightSimulator")" == "$arch" ]]
xattr -cr "$app"
if [[ -n "$identity" ]]; then
    codesign --force --options runtime --timestamp --sign "$identity" "$app"
    codesign --verify --deep --strict "$app"
    submission="$(mktemp -d)"
    trap 'rm -f "$submission/upload.zip" "$submission/result.json"; rmdir "$submission"' EXIT
    ditto -c -k --keepParent "$app" "$submission/upload.zip"
    xcrun notarytool submit "$submission/upload.zip" --keychain-profile "$RFS_NOTARY_PROFILE" \
        --wait --output-format json > "$submission/result.json"
    "$python" -c 'import json,sys; r=json.load(open(sys.argv[1])); print(r["id"],r["status"]); sys.exit(r["status"]!="Accepted")' "$submission/result.json"
    xcrun stapler staple "$app"
    xcrun stapler validate "$app"
    spctl --assess --type execute --verbose "$app"
else
    codesign --force --sign - "$app"
fi
codesign --verify --deep --strict "$app"
mkdir -p release
ditto -c -k --sequesterRsrc --keepParent "$app" "release/RocketFlightSimulator-macOS-$arch-v$version.zip"
