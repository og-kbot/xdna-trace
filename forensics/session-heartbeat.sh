#!/usr/bin/env bash
# session-heartbeat — proves the user session (and thus sway's main loop) is
# consuming events. freeze-watch flags a stall when this file goes stale.
# Lives in the user session slice: if sway/sd-pam dies, the timer dies with it,
# and the heartbeat genuinely stops.
# Must *exercise* sway's IPC main loop rather than merely exist: if sway is
# wedged, swaymsg hangs and this heartbeat goes stale — which is the signal.
HB="${XDG_RUNTIME_DIR:-/run/user/1000}/session-heartbeat"
# Runs from default.target: at login sway may not be up yet — wait for the
# first successful swaymsg before starting to heartbeat, so the session's
# birth isn't mistaken for a stall.
for _ in $(seq 1 120); do
    timeout 5 swaymsg -t get_version >/dev/null 2>&1 && break
    sleep 3
done
while true; do
    if timeout 5 swaymsg -t get_version >/dev/null 2>&1; then
        date +%s > "$HB" 2>/dev/null || true
    fi
    sleep 3
done
