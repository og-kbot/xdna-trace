"""Unit tests for the overhead benchmark's tok/s math — offline,
against recorded chunk fixtures (no network, no live host).

The live protocol (paired Lemonade runs) is executed by the
orchestrator, per MA1-TASKS Task 4.
"""
import importlib.util
import json
from pathlib import Path

import pytest

BENCH = Path(__file__).parents[1] / "benchmarks" / "overhead.py"


def _load_overhead():
    spec = importlib.util.spec_from_file_location("overhead", BENCH)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(scope="module")
def ov():
    return _load_overhead()


FIXTURE = Path(__file__).parent / "fixtures" / "bench-chunks.json"
SSE = Path(__file__).parent / "fixtures" / "bench-sse.txt"


def test_toks_per_second_against_chunk_fixture(ov):
    data = json.loads(FIXTURE.read_text())
    rate = ov.toks_per_second(data["chunks"])
    assert rate == pytest.approx(data["expected_tok_s"])


def test_toks_per_second_degenerate(ov):
    assert ov.toks_per_second([]) is None
    assert ov.toks_per_second([{"ts": 1.0, "tokens": 5}]) is None
    # zero decode span (all chunks at one instant) is not a rate
    assert ov.toks_per_second(
        [{"ts": 1.0, "tokens": 5}, {"ts": 1.0, "tokens": 5}]
    ) is None


def test_parse_sse_data_line(ov):
    tok, usage = ov.parse_sse_data_line(
        'data: {"choices":[{"delta":{"content":"x"}}]}'
    )
    assert tok == 1 and usage is None
    # role-only / empty-delta chunks carry no tokens but are parsed
    tok, usage = ov.parse_sse_data_line(
        'data: {"choices":[{"delta":{"role":"assistant"}}]}'
    )
    assert tok == 0 and usage is None
    # final chunk may carry usage
    tok, usage = ov.parse_sse_data_line(
        'data: {"choices":[{"delta":{}}],'
        '"usage":{"completion_tokens":7}}'
    )
    assert tok == 0 and usage == {"completion_tokens": 7}
    # non-data, [DONE] and comments are ignored
    assert ov.parse_sse_data_line(": keepalive") == (None, None)
    assert ov.parse_sse_data_line("data: [DONE]") == (None, None)
    assert ov.parse_sse_data_line("data: not-json") == (None, None)


class _FakeResponse:
    """Iterable of SSE fixture lines, like urllib's response."""

    def __init__(self, lines):
        self._lines = lines

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def __iter__(self):
        return iter(l.encode() for l in self._lines)


def test_stream_completion_math_against_sse_fixture(ov, monkeypatch):
    lines = SSE.read_text().splitlines(keepends=True)
    ticks = iter(t * 0.05 for t in range(10))
    clock = lambda: next(ticks)  # noqa: E731
    monkeypatch.setattr(
        ov.urllib.request,
        "urlopen",
        lambda req, timeout=None: _FakeResponse(lines),
    )
    chunks = ov.stream_completion(
        "http://x/", "m", "p", 16, clock=clock
    )
    # 7 parseable data lines -> 7 clock ticks at 50 ms spacing
    assert len(chunks) == 7
    # 4 content chunks + 3 usage-top-up on the final chunk
    assert sum(c["tokens"] for c in chunks) == 7
    assert ov.toks_per_second(chunks) == pytest.approx(7 / 0.3)


def test_summarize_runs_math_and_verdict(ov):
    s = ov.summarize_runs([20.0, 22.0], [19.0, 21.0], threshold=5.0)
    assert s["off_mean"] == pytest.approx(21.0)
    assert s["on_mean"] == pytest.approx(20.0)
    assert s["off_stdev"] == pytest.approx(2 ** 0.5)
    assert s["on_stdev"] == pytest.approx(2 ** 0.5)
    assert s["overhead_pct"] == pytest.approx(100 * 1 / 21)
    assert s["verdict"] == "PASS"
    tighter = ov.summarize_runs([20.0, 22.0], [19.0, 21.0], threshold=4.0)
    assert tighter["verdict"] == "FAIL"
    # a speedup (negative overhead) also passes
    assert (
        ov.summarize_runs([20.0], [21.0], threshold=5.0)["verdict"] == "PASS"
    )
    with pytest.raises(ValueError):
        ov.summarize_runs([], [20.0])


def test_render_markdown_shape(ov):
    s = ov.summarize_runs([20.0, 22.0], [19.0, 21.0], threshold=5.0)
    md = ov.render_markdown(
        s,
        [("off", 20.0), ("on", 19.0), ("off", 22.0), ("on", 21.0)],
        {
            "date": "2026-11-01",
            "kernel": "7.3.6-arch1-2",
            "model": "gemma3-1b-FLM",
            "url": "http://127.0.0.1:13305/v1/chat/completions",
            "max_tokens": 900,
        },
    )
    assert "## Overhead benchmark results" in md
    assert "- date: 2026-11-01" in md
    assert "- kernel: 7.3.6-arch1-2" in md
    assert "| 1 | off | 20.00 |" in md
    assert "- verdict: **PASS**" in md
