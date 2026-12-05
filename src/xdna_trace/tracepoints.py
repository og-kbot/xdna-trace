"""Tracepoint capability probe — see SPEC A.1.5.

Stub; live probe embedded in Task 2's record flow.
"""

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


def probe(sysfs_root=SYSFS_ROOT):
    raise NotImplementedError("probe is implemented with Task 2")
