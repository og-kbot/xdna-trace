"""Strict, bounded JSON/text input and strict JSON output helpers.

User-supplied trace/summary/sidecar/journal files are untrusted input.
All readers enforce an explicit byte cap before parsing, reject
non-standard JSON constants (NaN, Infinity, -Infinity), and decode as
UTF-8 with UnicodeDecodeError propagated to the caller as a clean
input error. Writers always use allow_nan=False so a non-finite float
can never be silently serialized.

The caps are generous relative to real captures (the largest in-tree
trace fixture is ~31 MiB) while still bounding memory use; tests and
callers may monkeypatch the module constants if needed.
"""
import json
import math
import os
import stat

# Whole-file caps (bytes)
MAX_JSON_BYTES = 256 * 1024 * 1024       # trace / merged / correlated JSON
MAX_SSE_BYTES = 128 * 1024 * 1024        # one raw SSE sidecar
MAX_JOURNAL_BYTES = 64 * 1024 * 1024     # one journal dump
MAX_SIDECAR_BYTES = 128 * 1024 * 1024    # one power sidecar

# Per-line caps (characters after UTF-8 decode)
MAX_SSE_LINE_CHARS = 1024 * 1024         # one data: JSON payload line
MAX_JOURNAL_LINE_CHARS = 64 * 1024       # one lemond journal line
MAX_SIDECAR_LINE_CHARS = 1024 * 1024     # one power sidecar JSONL line


def _reject_constant(value):
    raise ValueError(
        f"non-standard JSON constant {value!r} is not allowed "
        "(NaN/Infinity are not valid JSON)"
    )


def _reject_nonfinite_float(value):
    try:
        parsed = float(value)
    except (ValueError, OverflowError) as exc:
        raise ValueError(f"invalid JSON number {value!r}") from exc
    if not math.isfinite(parsed):
        raise ValueError(
            f"non-finite JSON number {value!r} is not allowed "
            "(overflow or NaN/Infinity)"
        )
    return parsed


def loads_strict(text):
    return json.loads(
        text,
        parse_constant=_reject_constant,
        parse_float=_reject_nonfinite_float,
    )


def dumps_strict(obj, **kwargs):
    kwargs.setdefault("allow_nan", False)
    return json.dumps(obj, **kwargs)


def dump_strict(obj, fh, **kwargs):
    kwargs.setdefault("allow_nan", False)
    return json.dump(obj, fh, **kwargs)


def read_text_bounded(path, max_bytes, *, max_line_chars=None,
                      encoding="utf-8", desc="input"):
    """Read a regular file as text with hard total/line bounds.

    Raises OSError (open/fstat/read), ValueError (not a regular file,
    too large, line too long), or UnicodeDecodeError (bad UTF-8).
    """
    fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_CLOEXEC)
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise ValueError(f"{desc} {path}: not a regular file")
        if st.st_size > max_bytes:
            raise ValueError(
                f"{desc} {path} too large ({st.st_size} bytes; "
                f"max {max_bytes})"
            )
        chunks = []
        total = 0
        while True:
            want = min(65536, max_bytes + 1 - total)
            if want <= 0:
                break
            chunk = os.read(fd, want)
            if not chunk:
                break
            chunks.append(chunk)
            total += len(chunk)
            if total > max_bytes:
                raise ValueError(
                    f"{desc} {path} too large (max {max_bytes} bytes)"
                )
        data = b"".join(chunks)
    finally:
        os.close(fd)
    text = data.decode(encoding)
    if max_line_chars is not None:
        for line in text.splitlines():
            if len(line) > max_line_chars:
                raise ValueError(
                    f"{desc} {path}: line too long "
                    f"(max {max_line_chars} chars)"
                )
    return text


def load_json_path(path, max_bytes=MAX_JSON_BYTES, *, desc="JSON input"):
    text = read_text_bounded(path, max_bytes, desc=desc)
    return loads_strict(text)
