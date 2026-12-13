"""Docs conformance: the README Usage section must document every
command it lists, in order, with a subsection each; referenced
images must carry a capture-date caption; example outputs with
implausible-looking numbers (>=100%) must be explained at first
occurrence. SPEC A.1.5 spirit: never a silent gap."""

import re
from pathlib import Path

README = Path(__file__).parent.parent / "README.md"


def _read():
    return README.read_text()


def usage_commands(text):
    """Commands listed in the Usage ```bash block, in listed order."""
    m = re.search(r"## Usage\n.*?```bash\n(.*?)```", text, re.S)
    assert m, "Usage bash block not found"
    cmds = []
    for line in m.group(1).splitlines():
        mm = re.match(r"(?:sudo )?\.?venv/bin/(?:python )?xdna-trace (\w+)", line.strip())
        if mm and mm.group(1) not in cmds:
            cmds.append(mm.group(1))
    return cmds


def test_usage_documents_every_listed_command_in_order():
    text = _read()
    cmds = usage_commands(text)
    assert cmds, "no commands found in Usage block"
    heads = re.findall(r"^### `(\w+)`", text, re.M)
    # 'A typical session' has no backticked name; skip it
    assert heads, "no command subsections found"
    for c in cmds:
        assert c in heads, f"command '{c}' listed in Usage but has no ### subsection"
    # order conformance: documented subset appears in listed order
    doc_order = [h for h in heads if h in cmds]
    listed_order = [c for c in cmds if c in heads]
    assert doc_order == listed_order, (
        f"subsection order {doc_order} != Usage order {listed_order}"
    )


def test_referenced_images_have_capture_provenance():
    text = _read()
    for img in re.findall(r"!\[[^\]]*\]\(([^)]+)\)", text):
        p = README.parent / img
        assert p.exists(), f"referenced image missing: {img}"
        # caption within 3 lines after must state when it was captured
        after = text[text.index(img) : text.index(img) + 400]
        assert re.search(r"[Cc]aptured \d{4}-\d{2}-\d{2}", after), (
            f"image {img} has no capture-date caption"
        )


def test_example_outputs_over_100pct_are_explained_first():
    text = _read()
    for m in re.finditer(r"^\w[^:\n]*:\s+(\d{3}\.\d)%", text, re.M):
        window = text[max(0, m.start() - 400) : m.start()]
        assert re.search(r"exceed 100%|can legitimately exceed", window), (
            f"example shows {m.group(0)!r} without an exceeds-100% explanation before it"
        )
