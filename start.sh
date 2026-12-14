#!/bin/sh
# Start Disk Eraser if it is not already running, then open its page.
# Works from the project folder and from inside Disk Eraser.app.
HERE=$(cd "$(dirname "$0")" && pwd) || exit 1
URL=http://127.0.0.1:8642/
PATH=/usr/bin:/bin:/usr/sbin:/sbin
export PATH

case "$HERE" in
    *.app/Contents/Resources) VAR="$HOME/Library/Logs/Disk Eraser" ;;
    *) VAR="$HERE/var" ;;
esac

ours() {
    /usr/bin/curl -s --max-time 2 "$URL" | /usr/bin/grep -q "<title>Disk Eraser</title>"
}

if ! ours; then
    /bin/mkdir -p "$VAR" || exit 1
    cd "$HERE" || exit 1
    DISK_ERASER_VAR="$VAR" /usr/bin/nohup /usr/bin/python3 -B -E -s -m eraser.server >> "$VAR/server.out" 2>&1 &
    tries=0
    until ours; do
        tries=$((tries + 1))
        if [ "$tries" -gt 25 ]; then
            echo "Disk Eraser did not start. See $VAR/server.out" >&2
            exit 1
        fi
        /bin/sleep 0.2
    done
fi

[ -n "${DISK_ERASER_NO_PAGE:-}" ] || /usr/bin/open "$URL"
