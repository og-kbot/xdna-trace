#!/usr/bin/env bash
# freeze-watch — capture forensics when the Wayland session stops heartbeating.
#
# Design: the kernel stays alive during the observed freezes (journal kept
# logging while sway was dead). So a root-level watcher that detects a stalled
# user-session heartbeat can snapshot state *during* the freeze:
#   - journal tail (system + user, persistent)
#   - kernel dmesg ring
#   - ftrace ring buffer content (amdxdna:* events — mbox/job/IPC trail)
#   - PSI, task states/wchan for sway / lemond / flm
#
# Snapshots land in /var/log/freeze-forensics/<UTC ts>/ and survive the reboot
# (persistent var). Multiple snapshots per freeze are taken (every 30s) so a
# progressive degradation is visible.
set -u

HB_FILE="/run/user/1000/session-heartbeat"
STALE_SECS=20          # heartbeat interval is 3s; 20s stall == session wedged
SNAP_INTERVAL=30       # seconds between successive snapshots during a freeze
OUT_ROOT="/var/log/freeze-forensics"
TRACE_EVENTS="amdxdna:xdna_job amdxdna:mbox_set_tail amdxdna:mbox_set_head amdxdna:mbox_irq_handle amdxdna:mbox_rx_worker amdxdna:amdxdna_debug_point"
TRACE_KB=8192          # per-CPU ring buffer

log() { printf '%s freeze-watch: %s\n' "$(date -Is)" "$*" >> /var/log/freeze-forensics/watch.log; }

mkdir -p "$OUT_ROOT"
touch "$OUT_ROOT/watch.log"

# --- Always-on amdxdna tracepoint ring buffer --------------------------------
setup_trace() {
    local T=/sys/kernel/tracing
    [ -d "$T/events/amdxdna" ] || { log "no amdxdna tracepoints; trace disabled"; return 1; }
    echo 0 > "$T/tracing_on"
    for ev in $TRACE_EVENTS; do
        echo 1 > "$T/events/$ev/enable" 2>/dev/null || log "failed to enable $ev"
    done
    echo "$TRACE_KB" > "$T/buffer_size_kb"
    echo 1 > "$T/tracing_on"
    log "amdxdna tracepoints armed (${TRACE_KB}KB per-CPU ring)"
}

snapshot_trace() {
    local dst="$1"
    local T=/sys/kernel/tracing
    # Raw trace text preserves everything even if trace-cmd metadata is odd.
    cat "$T/trace" > "$dst/trace-ring.txt" 2>/dev/null
    command -v trace-cmd >/dev/null && trace-cmd snapshot -s 2>/dev/null
}

snapshot_system() {
    local dst="$1"
    dmesg > "$dst/dmesg.txt" 2>/dev/null
    journalctl -b --no-pager > "$dst/journal-system.txt" 2>/dev/null
    journalctl --user -m -b --no-pager > "$dst/journal-user.txt" 2>/dev/null || true
    journalctl -b -o short-precise --grep 'amdxdna|xdna|mbox' --no-pager > "$dst/journal-xdna.txt" 2>/dev/null || true
    # Memory pressure / IO pressure / CPU pressure at freeze time
    for f in memory io cpu; do
        cp "/proc/pressure/$f" "$dst/psi-$f.txt" 2>/dev/null
    done
    # Who is in what state: R (running), D (uninterruptible IO), Z, t (traced/stop)
    ps -eo pid,ppid,user,stat,wchan:32,etimes,comm --sort=pid > "$dst/ps-wchan.txt"
    for p in sway lemond flm labrd Xwayland kitty; do
        pgrep -x "$p" 2>/dev/null | while read -r pid; do
            printf '=== %s (pid %s) ===\n' "$p" "$pid" >> "$dst/proc-status.txt"
            cat "/proc/$pid/status" >> "$dst/proc-status.txt" 2>/dev/null
            cat "/proc/$pid/task/$pid/stack" >> "$dst/task-stack-$p-$pid.txt" 2>/dev/null
        done
    done
    free -h > "$dst/free.txt" 2>/dev/null
    swapon --show > "$dst/swapon.txt" 2>/dev/null
    zramctl > "$dst/zramctl.txt" 2>/dev/null
    # Input-path forensics: i8042 IRQ counters (irq 1 = kbd, 12 = aux/trackpad).
    # If these stop incrementing across successive snapshots, the PS/2
    # controller is provably wedged while USB input stays alive.
    grep -E 'i8042|serio' /proc/interrupts > "$dst/interrupts-i8042.txt" 2>/dev/null
    cp /proc/interrupts "$dst/interrupts-full.txt" 2>/dev/null
    ls -la /dev/input/by-path/ > "$dst/dev-input.txt" 2>/dev/null
    command -v libinput >/dev/null && libinput list-devices > "$dst/libinput-devices.txt" 2>&1
    # NPU device state at freeze time
    for f in fw_version power/runtime_status; do
        printf '%s: ' "$f" >> "$dst/amdxdna-sysfs.txt"
        cat "/sys/bus/pci/drivers/amdxdna/*/0000:c5:00.1/$f" >> "$dst/amdxdna-sysfs.txt" 2>/dev/null \
            || cat "/sys/bus/pci/devices/0000:c5:00.1/$f" >> "$dst/amdxdna-sysfs.txt" 2>/dev/null \
            || echo "?" >> "$dst/amdxdna-sysfs.txt"
    done
    echo "connect-time $(cat /proc/uptime | cut -d' ' -f1)" > "$dst/meta.txt"
}

main() {
    setup_trace
    log "watching $HB_FILE (stale>${STALE_SECS}s => snapshot every ${SNAP_INTERVAL}s)"
    local frozen=0 last_snap=0 armed=0
    while true; do
        local now age
        now=$(date +%s)
        if [ -f "$HB_FILE" ]; then
            age=$(( now - $(stat -c %Y "$HB_FILE" 2>/dev/null || echo "$now") ))
        else
            age=$(( STALE_SECS + 1 ))   # file missing counts as stale
        fi

        # Arm only after one fresh heartbeat: avoids boot/login false stalls.
        if [ "$age" -le "$STALE_SECS" ] && [ "$armed" -eq 0 ]; then
            armed=1
            log "armed (first fresh heartbeat seen)"
        fi

        if [ "$armed" -eq 1 ] && [ "$age" -gt "$STALE_SECS" ]; then
            if [ "$frozen" -eq 0 ]; then
                frozen=1; last_snap=0
                log "SESSION STALL detected (heartbeat age ${age}s) — snapshotting"
            fi
            if [ $(( now - last_snap )) -ge "$SNAP_INTERVAL" ]; then
                local dst="$OUT_ROOT/$(date -u +%Y%m%dT%H%M%SZ)"
                mkdir -p "$dst"
                snapshot_system "$dst"
                snapshot_trace "$dst"
                last_snap=$now
                log "snapshot written: $dst"
            fi
        else
            if [ "$frozen" -eq 1 ]; then
                log "session recovered (heartbeat fresh again)"
                frozen=0
            fi
        fi
        sleep 5
    done
}

main "$@"
