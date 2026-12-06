"""Every Cypher example in README.md runs on the demo store and returns the rows shown under it."""

from __future__ import annotations

import os
import re
import sys

import pytest

from knockon.parse import read_workbook
from knockon.store import Store

HERE = os.path.dirname(os.path.abspath(__file__))
README = os.path.join(HERE, "..", "README.md")
sys.path.insert(0, os.path.join(HERE, "..", "examples"))
import make_demo  # noqa: E402

_BLOCK = re.compile(r"```cypher\n(.*?)```\n(?:\n[^`]*?)?(?:```text\n(.*?)```)?", re.S)


def _examples() -> list[tuple[str, str | None]]:
    text = open(README, encoding="utf-8").read()
    section = text.split("### The questions, in Cypher", 1)[1].split("\n## ", 1)[0]
    return [(m.group(1).strip(), m.group(2)) for m in _BLOCK.finditer(section)]


@pytest.fixture(scope="module")
def store(tmp_path_factory):
    d = tmp_path_factory.mktemp("readme")
    make_demo.build(str(d / "saas_plan.xlsx"))
    s = Store.create(str(d / "saas_plan.rl"))
    s.load(read_workbook(str(d / "saas_plan.xlsx")))
    return s


def test_readme_has_six_queries():
    assert len(_examples()) == 6


@pytest.mark.parametrize("query,expected", _examples())
def test_readme_query_output(store, query, expected):
    rows = store.run(query)
    assert rows, "query returned nothing"
    if expected is None:
        return
    lines = [ln for ln in expected.strip().splitlines()[1:] if ln.strip()]
    got = [" ".join(str(v) for v in r.values()) for r in rows]
    assert len(got) == len(lines)
    for want, have in zip(lines, got):
        assert want.split() == have.split()
