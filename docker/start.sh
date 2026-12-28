#!/bin/sh
set -eu

# Let Xvfb choose a display so a restarted container can reuse its filesystem.
display_file=$(mktemp)
trap 'rm -f "$display_file"' EXIT
Xvfb -displayfd 3 -screen 0 1600x1000x24 -nolisten tcp 3>"$display_file" &
display_pid=$!
for attempt in $(seq 1 50); do
    if [ -s "$display_file" ]; then
        break
    fi
    if ! kill -0 "$display_pid" 2>/dev/null; then
        echo "Xvfb exited before the browser display was ready." >&2
        exit 1
    fi
    sleep 0.2
done
if [ ! -s "$display_file" ]; then
    echo "Timed out waiting for the browser display." >&2
    exit 1
fi
export DISPLAY=":$(cat "$display_file")"
rm -f "$display_file"
trap - EXIT

openbox --sm-disable &
x11vnc -display "$DISPLAY" -localhost -rfbport 5900 -forever -shared -nopw -bg
websockify --web=/usr/share/novnc 6080 127.0.0.1:5900 &
exec python -u web_app.py --host 0.0.0.0 "$@"
