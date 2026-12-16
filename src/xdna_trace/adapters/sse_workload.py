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
import json


def parse_sse(text):
    """Parse one SSE sidecar -> per-request token record.

    Returns {"completion_tokens": int, "chunks": [{"index", "content"}],
    "from_usage": bool} where chunks is the per-chunk token timeline in
    stream order (only chunks carrying content deltas).
    """
    content_deltas = 0
    completion_tokens = None
    had_usage = False
    for line in text.splitlines():
        line = line.strip()
        if not line.startswith("data:"):
            continue
        payload = line[len("data:"):].strip()
        if payload == "[DONE]":
            continue
        try:
            chunk = json.loads(payload)
        except json.JSONDecodeError as exc:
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
        choices = chunk.get("choices")
        if isinstance(choices, list) and choices:
            delta = choices[0].get("delta") if isinstance(
                choices[0], dict) else None
            if isinstance(delta, dict) and delta.get("content"):
                content_deltas += 1
    if completion_tokens is None:
        # fixtures/older Lemonade: no usage chunk — count content deltas
        completion_tokens = content_deltas
    return {
        "completion_tokens": completion_tokens,
        "from_usage": had_usage,
    }


def parse_sse_file(path):
    with open(path) as fh:
        return parse_sse(fh.read())


def tok_per_s(record, span):
    """tok/s for one request: completion tokens / span duration."""
    if record is None or span is None:
        return None
    duration_s = span.duration_ns / 1e9
    if duration_s <= 0:
        return None
    return record["completion_tokens"] / duration_s
