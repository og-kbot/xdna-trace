"""SSE workload sidecar adapter (M-A2 Task 2) — the gate's tok/s source.

Parses an OpenAI-style streaming `.jsonl` sidecar: one `data: {...}`
line per chunk, terminated by `data: [DONE]`. The final chunk's
`usage.completion_tokens` is authoritative when present (Lemonade
emits it when the client asked for stream usage). The baseline
sidecars predate that and carry no usage chunk, so the fallback —
documented deliberately — counts content chunks (one delta token
each for these single-word completions).

The per-chunk token timeline is the ordered list of chunk contents;
tok/s is computed against a request span's duration by the caller
(`tok_per_s`).
"""
import math

from .. import jsonio

# Input bounds (documented in SECURITY.md); module-level aliases are
# inspectable/monkeypatchable by callers and tests.
MAX_SSE_BYTES = jsonio.MAX_SSE_BYTES
MAX_SSE_LINE_CHARS = jsonio.MAX_SSE_LINE_CHARS


def parse_sse(text):
    """Parse one SSE sidecar -> per-request token record.

    Returns {"completion_tokens": int, "chunks": [{"index", "content"}],
    "from_usage": bool} where chunks is the per-chunk token timeline in
    stream order (only chunks carrying content deltas).
    """
    if len(text) > MAX_SSE_BYTES:
        raise ValueError(
            f"SSE sidecar too large (max {MAX_SSE_BYTES} bytes)"
        )
    content_deltas = 0
    completion_tokens = None
    had_usage = False
    prompt_tokens = None
    decode_duration_s = None
    prefill_duration_s = None
    for line in text.splitlines():
        if len(line) > MAX_SSE_LINE_CHARS:
            raise ValueError(
                f"SSE sidecar: line too long "
                f"(max {MAX_SSE_LINE_CHARS} chars)"
            )
        line = line.strip()
        if not line.startswith("data:"):
            continue
        payload = line[len("data:"):].strip()
        if payload == "[DONE]":
            continue
        try:
            chunk = jsonio.loads_strict(payload)
        except (ValueError, OverflowError, RecursionError) as exc:
            raise ValueError(f"SSE sidecar: bad JSON line: {exc}") from exc
        if not isinstance(chunk, dict):
            raise ValueError(
                "SSE sidecar: non-object JSON line (expected a chat "
                "completion chunk)")
        usage = chunk.get("usage")
        if not isinstance(usage, dict):
            usage = {}
        tokens = usage.get("completion_tokens")
        if tokens is None:
            pass  # absent/null: fall back to counting content deltas
        elif isinstance(tokens, bool) or not isinstance(tokens, int):
            # a wrong-type token count would poison tok/s downstream;
            # refuse at the edge rather than export garbage
            raise ValueError(
                f"SSE sidecar: usage.completion_tokens must be an int, "
                f"got {tokens!r}")
        elif tokens >= 0:
            had_usage = True
            completion_tokens = tokens
        pt = usage.get("prompt_tokens")
        if pt is not None:
            if isinstance(pt, bool) or not isinstance(pt, int) or pt < 0:
                raise ValueError(
                    "SSE sidecar: usage.prompt_tokens must be a "
                    f"non-negative int, got {pt!r}")
            prompt_tokens = pt
        for key, out_name in (
            ("decoding_duration", "decode_duration_s"),
            ("prefill_duration_ttft", "prefill_duration_s"),
        ):
            val = usage.get(key)
            if val is None:
                continue
            if (isinstance(val, bool)
                    or not isinstance(val, (int, float))
                    or not math.isfinite(val)
                    or val <= 0):
                raise ValueError(
                    f"SSE sidecar: usage.{key} must be a finite "
                    f"positive number, got {val!r}")
            if out_name == "decode_duration_s":
                decode_duration_s = float(val)
            else:
                prefill_duration_s = float(val)
        choices = chunk.get("choices")
        if isinstance(choices, list) and choices:
            delta = choices[0].get("delta") if isinstance(
                choices[0], dict) else None
            if isinstance(delta, dict) and delta.get("content"):
                content_deltas += 1
    if completion_tokens is None:
        # fixtures/older Lemonade: no usage chunk — count content deltas
        completion_tokens = content_deltas
    record = {
        "completion_tokens": completion_tokens,
        "from_usage": had_usage,
    }
    # FLM usage telemetry (CAND-2 amendment v1.2): absent fields stay
    # absent, never zero-filled
    if prompt_tokens is not None:
        record["prompt_tokens"] = prompt_tokens
    if decode_duration_s is not None:
        record["decode_duration_s"] = decode_duration_s
    if prefill_duration_s is not None:
        record["prefill_duration_s"] = prefill_duration_s
    return record


def parse_sse_file(path):
    text = jsonio.read_text_bounded(
        path, MAX_SSE_BYTES,
        max_line_chars=MAX_SSE_LINE_CHARS,
        desc="SSE sidecar",
    )
    return parse_sse(text)


def tok_per_s(record, span):
    """tok/s for one request: completion tokens / span duration."""
    if record is None or span is None:
        return None
    duration_s = span.duration_ns / 1e9
    if duration_s <= 0:
        return None
    return record["completion_tokens"] / duration_s
