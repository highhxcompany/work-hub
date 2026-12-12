#!/usr/bin/env bash
# Builds the Android app (an .aab for Google Play and an .apk for testing) from your live HTTPS site.
# Run this on YOUR computer (needs Node 18+, Java 17+ and internet). Usage:  ./build.sh workhub.yourdomain.com [in.yourname.workhub]
set -euo pipefail
HOST="${1:?Usage: ./build.sh your-domain.com [package.id]}"
PKG="${2:-in.workhub.app}"
cd "$(dirname "$0")"
mkdir -p build && cd build
sed -e "s|__HOST__|$HOST|g" -e "s|__PACKAGE__|$PKG|g" ../twa-manifest.template.json > twa-manifest.json
npx --yes @bubblewrap/cli@latest init --manifest "https://$HOST/manifest.webmanifest" --directory . || true
npx --yes @bubblewrap/cli@latest build
echo
echo "Done. Files: build/app-release-bundle.aab (upload to Play Console) and build/app-release-signed.apk (install to test)."
echo "Now run:  npx @bubblewrap/cli fingerprint list   and put the SHA-256 in WORKHUB_ANDROID_SHA256 on your server,"
echo "so https://$HOST/.well-known/assetlinks.json proves the app and site belong together (removes the browser bar)."
