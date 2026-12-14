#!/bin/sh
# Build "Disk Eraser.app" into ~/Applications and put a link to it on the Desktop.
# The app carries its own copy of the code, so later edits in this folder change
# nothing until this script is run again.
#
# A Disk Eraser that is running is stopped first, so that the next start runs the
# new code and not the old tool that happens to be up. While it is erasing a
# disk, nothing is built.
set -eu
PATH=/usr/bin:/bin:/usr/sbin:/sbin
export PATH
HERE=$(cd "$(dirname "$0")" && pwd)
NAME="Disk Eraser"
BUNDLE_ID="local.disk-eraser"
APP="$HOME/Applications/$NAME.app"
LINK="$HOME/Desktop/$NAME"
PORT=${DISK_ERASER_PORT:-8642}      # another port only in this script's own tests
URL="http://127.0.0.1:$PORT"

# Never replace something that is not ours.
if [ -e "$APP" ]; then
    have=$(plutil -extract CFBundleIdentifier raw "$APP/Contents/Info.plist" 2>/dev/null || true)
    if [ "$have" != "$BUNDLE_ID" ]; then
        echo "$APP exists and is not Disk Eraser. Not touching it." >&2
        exit 1
    fi
fi
if [ -e "$LINK" ] || [ -L "$LINK" ]; then
    if [ ! -L "$LINK" ] || [ "$(readlink "$LINK")" != "$APP" ]; then
        echo "$LINK exists and is not the link to Disk Eraser. Not touching it." >&2
        exit 1
    fi
fi

# A Disk Eraser that is running: never during an erase; otherwise stop it.
listeners() {
    lsof -nP -t -iTCP@127.0.0.1:"$PORT" -sTCP:LISTEN 2>/dev/null || true
}
if curl -s --max-time 3 "$URL/" | grep -q "<title>Disk Eraser</title>"; then
    state=$(curl -s --max-time 3 "$URL/api/state" || true)
    if [ -z "$state" ]; then
        echo "Disk Eraser is running but does not answer. Nothing built." >&2
        exit 1
    fi
    if printf '%s' "$state" | grep -q '"job": {"state": "running"'; then
        echo "Disk Eraser is erasing a disk. Nothing built; run this again when it has finished." >&2
        exit 1
    fi
    for pid in $(listeners); do
        kill "$pid" 2>/dev/null || true
    done
    tries=0
    while [ -n "$(listeners)" ]; do
        tries=$((tries + 1))
        if [ "$tries" -gt 50 ]; then
            echo "The running Disk Eraser could not be stopped. Nothing built." >&2
            exit 1
        fi
        sleep 0.1
    done
    echo "Stopped the running Disk Eraser."
fi
# Its launcher, if it is still in the Dock, would go on as the old one.
for pid in $(pgrep -f "$APP/Contents/MacOS/applet" 2>/dev/null || true); do
    kill "$pid" 2>/dev/null || true
done

WORK=$(mktemp -d)
trap 'rm -rf "$WORK"' EXIT
NEW="$WORK/$NAME.app"
osacompile -s -o "$NEW" "$HERE/app/launcher.applescript"      # -s: an applet that stays open
RES="$NEW/Contents/Resources"
mkdir "$RES/eraser"
cp "$HERE/start.sh" "$RES/start.sh"
chmod 755 "$RES/start.sh"
cp "$HERE"/eraser/*.py "$HERE/eraser/page.html" "$RES/eraser/"
cp "$HERE/app/icon.icns" "$RES/applet.icns"
rm -f "$RES/Assets.car"
plutil -remove CFBundleIconName "$NEW/Contents/Info.plist" 2>/dev/null || true
plutil -replace CFBundleIdentifier -string "$BUNDLE_ID" "$NEW/Contents/Info.plist"
plutil -replace CFBundleName -string "$NAME" "$NEW/Contents/Info.plist"
plutil -replace NSRemovableVolumesUsageDescription -string "Disk Eraser erases the external disk you choose." "$NEW/Contents/Info.plist"
if ! codesign --force --sign - "$NEW" 2>"$WORK/codesign.txt"; then
    cat "$WORK/codesign.txt" >&2
    echo "The app could not be signed. Nothing changed." >&2
    exit 1
fi

# Put the new app in place; the old one is only thrown away once that has worked.
mkdir -p "$HOME/Applications"
OLD="$WORK/old.app"
if [ -e "$APP" ]; then
    mv "$APP" "$OLD"
fi
if ! mv "$NEW" "$APP"; then
    if [ -e "$OLD" ]; then
        mv "$OLD" "$APP"
    fi
    echo "The new app could not be put in place. The old one is back." >&2
    exit 1
fi
[ -L "$LINK" ] || ln -s "$APP" "$LINK"
echo "Built $APP"
echo "Link  $LINK"
