"""Tracepoint capability probe

Reads /sys/kernel/tracing/events/amdxdna/*/format (live host only) to
detect which events exist. Mismatch against the parser's expected set
is explicit drift, never a silent misparse. The format files describe
the binary ring-buffer layout, not `trace-cmd report` text — this
probe is drift detection, not a dynamic parser.
"""
import os
import re

from . import paths

DEFAULT_SYSFS_ROOT = "/sys/kernel/tracing"


def _sysfs_root(euid=None):
    """Root ignores the test seam; non-root may inject a fake tree."""
    return paths.seam_path("XDNA_TRACE_SYSFS_ROOT", DEFAULT_SYSFS_ROOT, euid)


# Injectable root : tests and doctor's fixture checks override the
# module attribute; environment seams are ignored for root. Remember
# the seam value supplied at import so a privileged entry point can
# revoke it if a non-root import later gains euid 0.
_SYSFS_ROOT_FROM_ENV = paths.import_seam_value("XDNA_TRACE_SYSFS_ROOT")
SYSFS_ROOT = _sysfs_root()


def _refresh_for_root(euid=None):
    """Force the hardcoded root default when a privileged entry runs."""
    global SYSFS_ROOT
    SYSFS_ROOT = paths.force_root_default(
        SYSFS_ROOT, _SYSFS_ROOT_FROM_ENV, DEFAULT_SYSFS_ROOT, euid,
        env_name="XDNA_TRACE_SYSFS_ROOT",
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

# Fields the parser requires per event (never a silent
# misparse). A kernel that renames or drops these fields keeps the
# event NAME but breaks attribution — probe() must catch that even
# though the event set looks unchanged (the v7.2 amdxdna tracing
# rework is exactly this case).
#
# xdna_job: kernel 7.3.8 renamed the format field `hwctx` to
# `name` (print fmt unchanged: "%s seq#:%llu"). The text parser
# keys on the printed string, so either field name satisfies the
# requirement; a format with neither is real drift.
REQUIRED_FIELDS = {
    "xdna_job": ("hwctx", "name"),
}


class TracepointDrift(Exception):
    """Tracepoint set on this kernel differs from the parser's
    expected set (never a silent misparse)."""


def list_events(sysfs_root=None):
    """Names of tracepoints under events/<SUBSYSTEM>/.

    Raises PermissionError when tracefs itself is unreadable (it is
    mode 0700 root:root on most distros) — the caller can distinguish
    that from a genuinely absent driver.
    """
    sysfs_root = SYSFS_ROOT if sysfs_root is None else sysfs_root
    base = os.path.join(sysfs_root, "events", SUBSYSTEM)
    return sorted(
        d for d in os.listdir(base)
        if os.path.isfile(os.path.join(base, d, "format"))
    )


def probe(sysfs_root=None):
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
    sysfs_root = SYSFS_ROOT if sysfs_root is None else sysfs_root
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
    field_drift = check_fields(formats)
    if field_drift:
        raise TracepointDrift(
            "tracepoint field drift on kernel "
            + os.uname().release + " — parser-required fields missing: "
            + "; ".join(field_drift)
        )
    fmt_drift = check_fmts(formats)
    if fmt_drift:
        raise TracepointDrift(
            "tracepoint print-fmt drift on kernel "
            + os.uname().release + " — the format strings the text "
            "parser keys on have changed: " + "; ".join(fmt_drift)
        )
    return formats, unknown


# The print-fmt substrings the TEXT parser keys on (parse.py). Field
# presence alone does not guard the parser: trace-cmd renders the
# TP_printk string, and a changed string silently drops every event
# into the fallback branch. Normalized whitespace on both sides.
#
# Kernel 7.3.9 dropped the msg_id/opcode arguments from the mailbox
# IRQ/worker print fmts (now just "%s.%d": mailbox name + irq). The
# parser only needs the channel prefix, so both the legacy and current
# formats are accepted; any other fmt is still drift.
EXPECTED_FMTS = {
    "xdna_job": (
        'fence=(context:%llu, seqno:%llu), %s seq#:%llu %s, op=%u',
    ),
    "amdxdna_debug_point": ("%s:%llu %s",),
    "mbox_irq_handle": ("%s.%d id 0x%x opcode 0x%x", "%s.%d"),
    "mbox_rx_worker": ("%s.%d id 0x%x opcode 0x%x", "%s.%d"),
    "mbox_set_head": ("%s.%d id 0x%x opcode 0x%x",),
    "mbox_set_tail": ("%s.%d id 0x%x opcode 0x%x",),
}


def format_text(name, fields="field:hwctx u32;\n"):
    """A realistic format-file body for one event: name line, field
    lines, and the print fmt line the text parser keys on. Used by
    tests to build fixture sysfs trees that mirror the real files."""
    return ('name: %s\n%s' % (name, fields)
            + 'print fmt: "%s"\n' % EXPECTED_FMTS[name][0])


def check_fmts(formats):
    """Return drift messages where a format file's print fmt no longer
    contains any accepted substring the parser depends on. Empty list = OK."""
    drift = []
    for name, accepted in EXPECTED_FMTS.items():
        text = formats.get(name, "")
        m = re.search(r'print fmt:\s*"(.*)"', text)
        actual = re.sub(r"\s+", " ", m.group(1)) if m else ""
        if not any(expected in actual for expected in accepted):
            drift.append(f"{name}.print_fmt")
    return drift


def check_fields(formats):
    """Return a list of drift messages for required fields absent
    from an event's format text. Empty list = no field drift."""
    drift = []
    for name, fields in REQUIRED_FIELDS.items():
        text = formats.get(name, "")
        # Any-of: at least one acceptable field name must be
        # present (e.g. xdna_job hwctx pre-7.3.8, name after).
        # Real format lines look like
        # "field:__data_loc char[] name;" — the field NAME is
        # the last token before ';', not the token after
        # "field:". (Synthetic fixtures write
        # "field:hwctx u32;"; both shapes must match.)
        if not any(
            re.search(
                r"field:(?:%s\b|[^\n;]*\b%s\s*;)"
                % (re.escape(f), re.escape(f)),
                text,
            )
            for f in fields
        ):
            drift.append(f"{name}.{fields[0]}")
    return drift
