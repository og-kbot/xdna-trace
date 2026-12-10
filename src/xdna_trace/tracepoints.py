"""Tracepoint capability probe — SPEC A.1.5.

Reads /sys/kernel/tracing/events/amdxdna/*/format (live host only) to
detect which events exist. Mismatch against the parser's expected set
is explicit drift, never a silent misparse. The format files describe
the binary ring-buffer layout, not `trace-cmd report` text — this
probe is drift detection, not a dynamic parser.
"""
import os

# Injectable root (SPEC doctor v0.5): tests and doctor's fixture checks
# override via XDNA_TRACE_SYSFS_ROOT; default is the live tracefs.
SYSFS_ROOT = os.environ.get(
    "XDNA_TRACE_SYSFS_ROOT", "/sys/kernel/tracing"
)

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

    Returns (formats, unknown): formats is a dict {event:
    format_text} for KNOWN_EVENTS present; unknown is the sorted list
    of events this kernel has that the parser does not know — the
    tracepoint class evolved. Unknown events are captured (they are
    real events; the parser will skip and count them) but reported so
    the operator knows the kernel is newer than the parser.

    Raises TracepointDrift only for events the parser NEEDS that are
    missing — that breaks parsing outright.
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
    if missing:
        kernel = os.uname().release
        raise TracepointDrift(
            f"tracepoint drift on kernel {kernel} — parser-required "
            f"events missing: " + ", ".join(missing)
        )
    base = os.path.join(sysfs_root, "events", SUBSYSTEM)
    formats = {
        name: open(os.path.join(base, name, "format")).read()
        for name in found if name in expected
    }
    return formats, unknown
