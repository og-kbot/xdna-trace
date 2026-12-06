"""Adapter registry (M-A2 Task 2): name -> parse callable.

Correlation is post-processing in v1 (`xdna-trace correlate`);
adapters never run during capture. New sources (proxy, eBPF) plug in
here, gated on a real consumer (SPEC A.2).

Uniform contract: each callable takes a path (or text-equivalent
parse function in the module) and returns adapter-native output;
wall->monotonic conversion is done by the caller via the trace's
clock metadata (see lemonade_journal.journal_spans_monotonic*).
"""
from . import lemonade_journal, sse_workload

# name -> callable(path) -> parsed, adapter-native records
REGISTRY = {
    "lemonade_journal": lemonade_journal.parse_journal_file,
    "sse_workload": sse_workload.parse_sse_file,
}

__all__ = ["REGISTRY", "lemonade_journal", "sse_workload"]
