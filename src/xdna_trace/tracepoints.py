"""Tracepoint capability probe — SPEC A.1.5.

Reads /sys/kernel/tracing/events/amdxdna/*/format (live host only) to
detect which events exist. Mismatch against the parser's expected set
is explicit drift, never a silent misparse. The format files describe
the binary ring-buffer layout, not `trace-cmd report` text — this
probe is drift detection, not a dynamic parser.
"""
import os

SYSFS_ROOT = "/sys/kernel/tracing"

SUBSYSTEM = "amdxdna"
KNOWN_EVENTS = (
    "amdxdna_debug_point",
    "mbox_irq_handle",
    "mbox_rx_worker",
    "mbox_set_head",
    "mbox_set_tail",
    "xdna_job",
)


class TracepointDrift(Exception):
    """Tracepoint set on this kernel differs from the parser's
    expected set (SPEC A.1.5: never a silent misparse)."""


def list_events(sysfs_root=SYSFS_ROOT):
    """Names of tracepoints under events/<SUBSYSTEM>/.

    Raises PermissionError when tracefs itself is unreadable (it is
    mode 0700 root:root on most distros) — the caller can distinguish
    that from a genuinely absent driver.
    """
    base = os.path.join(sysfs_root, "events", SUBSYSTEM)
    return sorted(
        d for d in os.listdir(base)
        if os.path.isfile(os.path.join(base, d, "format"))
    )


def probe(sysfs_root=SYSFS_ROOT):
    """Check the amdxdna tracepoint set against KNOWN_EVENTS.

    Returns a dict {event: format_text} for the events present.
    Raises TracepointDrift if the set differs from KNOWN_EVENTS
    (missing events break the parser; unknown events mean the
    tracepoint class evolved).
    """
    try:
        found = list_events(sysfs_root)
    except PermissionError:
        raise TracepointDrift(
            f"cannot read {sysfs_root}/events/{SUBSYSTEM}: permission "
            "denied — tracefs is root-only on most distros; "
            "re-run with sudo",
        ) from None
    except OSError:
        found = []
    if not found:
        raise TracepointDrift(
            f"no amdxdna tracepoints under {sysfs_root}/events/{SUBSYSTEM}; "
            "is the driver loaded?"
        )
    expected = set(KNOWN_EVENTS)
    present = set(found)
    missing = sorted(expected - present)
    unknown = sorted(present - expected)
    if missing or unknown:
        parts = []
        if missing:
            parts.append("missing: " + ", ".join(missing))
        if unknown:
            parts.append("unknown (kernel tracepoint drift): " + ", ".join(unknown))
        kernel = os.uname().release
        raise TracepointDrift(
            f"tracepoint drift on kernel {kernel} — " + "; ".join(parts)
        )
    base = os.path.join(sysfs_root, "events", SUBSYSTEM)
    return {
        name: open(os.path.join(base, name, "format")).read()
        for name in found
    }
