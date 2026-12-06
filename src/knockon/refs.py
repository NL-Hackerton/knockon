"""Parsing of A1-style references that appear as formula operands."""

from __future__ import annotations

import re
from dataclasses import dataclass

_CELL = re.compile(r"^\$?([A-Za-z]{1,3})\$?(\d+)$")
_COLS = re.compile(r"^\$?([A-Za-z]{1,3}):\$?([A-Za-z]{1,3})$")
_ROWS = re.compile(r"^\$?(\d+):\$?(\d+)$")
_EXTERNAL = re.compile(r"^'?\[(?P<book>[^\]]+)\](?P<sheet>[^!]*?)'?!(?P<ref>.+)$")
_PATH_EXTERNAL = re.compile(r"^'?(?P<dir>[^\[']*)\[(?P<book>[^\]]+)\](?P<sheet>[^!]*?)'?!(?P<ref>.+)$")
_STRUCTURED = re.compile(r"^(?P<table>[A-Za-z_\\][\w.]*)?\[(?P<spec>.*)\]$")
_NAME = re.compile(r"^[A-Za-z_\\][\w.\\?]*$")

MAX_COL = 16384
MAX_ROW = 1048576


def col_to_num(col: str) -> int:
    n = 0
    for ch in col.upper():
        n = n * 26 + (ord(ch) - 64)
    return n


def num_to_col(n: int) -> str:
    out = ""
    while n:
        n, rem = divmod(n - 1, 26)
        out = chr(65 + rem) + out
    return out


def addr(row: int, col: int) -> str:
    return f"{num_to_col(col)}{row}"


def cell_key(sheet: str, row: int, col: int) -> str:
    return f"{sheet}!{addr(row, col)}"


def range_key(sheet: str, r1: int, c1: int, r2: int, c2: int) -> str:
    return f"{sheet}!{addr(r1, c1)}:{addr(r2, c2)}"


@dataclass(frozen=True)
class Area:
    """A rectangular block of cells on one sheet (1-based, inclusive)."""

    sheet: str
    r1: int
    c1: int
    r2: int
    c2: int

    @property
    def is_cell(self) -> bool:
        return self.r1 == self.r2 and self.c1 == self.c2

    @property
    def key(self) -> str:
        if self.is_cell:
            return cell_key(self.sheet, self.r1, self.c1)
        return range_key(self.sheet, self.r1, self.c1, self.r2, self.c2)

    @property
    def size(self) -> int:
        return (self.r2 - self.r1 + 1) * (self.c2 - self.c1 + 1)


@dataclass(frozen=True)
class Ref:
    """One classified formula operand.

    kind is one of: area, name, external, structured, error, sheet3d, unknown.
    """

    kind: str
    text: str
    area: Area | None = None
    name: str | None = None
    book: str | None = None


def _split_sheet(text: str) -> tuple[str | None, str]:
    if "!" not in text:
        return None, text
    sheet, ref = text.rsplit("!", 1)
    if sheet.startswith("'") and sheet.endswith("'"):
        sheet = sheet[1:-1].replace("''", "'")
    return sheet, ref


def parse_area(sheet: str, ref: str) -> Area | None:
    """Parse 'A1', '$A$1:B5', 'A:C', '3:5' on a given sheet."""
    ref = ref.strip()
    if ":" in ref:
        left, right = ref.split(":", 1)
        a = _CELL.match(left)
        b = _CELL.match(right)
        if a and b:
            r1, c1 = int(a.group(2)), col_to_num(a.group(1))
            r2, c2 = int(b.group(2)), col_to_num(b.group(1))
            return Area(sheet, min(r1, r2), min(c1, c2), max(r1, r2), max(c1, c2))
        m = _COLS.match(ref)
        if m:
            c1, c2 = col_to_num(m.group(1)), col_to_num(m.group(2))
            return Area(sheet, 1, min(c1, c2), MAX_ROW, max(c1, c2))
        m = _ROWS.match(ref)
        if m:
            r1, r2 = int(m.group(1)), int(m.group(2))
            return Area(sheet, min(r1, r2), 1, max(r1, r2), MAX_COL)
        return None
    m = _CELL.match(ref)
    if m:
        r, c = int(m.group(2)), col_to_num(m.group(1))
        return Area(sheet, r, c, r, c)
    return None


def classify(text: str, current_sheet: str) -> Ref:
    """Classify a tokenizer OPERAND/RANGE token."""
    t = text.strip()
    if t.startswith("#") or "!#" in t:  # #REF! or Other!#REF!: the reference was deleted
        return Ref("error", t)
    ext = _EXTERNAL.match(t) or _PATH_EXTERNAL.match(t)
    if ext and "[" in t.split("!")[0]:
        return Ref("external", t, book=ext.group("book"))
    if "[" in t and "!" not in t:
        m = _STRUCTURED.match(t)
        if m:
            return Ref("structured", t, name=m.group("table"))
        return Ref("unknown", t)
    sheet, ref = _split_sheet(t)
    if sheet is not None and ":" in sheet:
        return Ref("sheet3d", t)
    area = parse_area(sheet if sheet is not None else current_sheet, ref)
    if area is not None:
        return Ref("area", t, area=area)
    if sheet is None and _NAME.match(t):
        return Ref("name", t, name=t)
    if sheet is not None and _NAME.match(ref):
        return Ref("name", t, name=ref)
    return Ref("unknown", t)


_SIG_REF = re.compile(r"(?<![A-Za-z0-9_.])(\$?)([A-Z]{1,3})(\$?)(\d+)(?![\w(!])")
_QUOTED = re.compile(r"\"(?:[^\"]|\"\")*\"|'(?:[^']|'')*'")


def _outside_quotes(text: str, fn) -> str:
    """Apply fn to the parts of a formula outside string literals and quoted sheet names, so a sheet called
    'Q1' or 'FY24' is never read as a cell address."""
    out, last = [], 0
    for m in _QUOTED.finditer(text):
        out.append(fn(text[last:m.start()]))
        out.append(m.group(0))
        last = m.end()
    out.append(fn(text[last:]))
    return "".join(out)


def relative_signature(formula: str, row: int, col: int) -> str:
    """R1C1-style signature: copies of one formula along a row or column share it."""

    def sub(m: re.Match[str]) -> str:
        cabs, cname, rabs, rnum = m.groups()
        c = col_to_num(cname)
        r = int(rnum)
        cs = f"C{c}" if cabs else f"C[{c - col}]"
        rs = f"R{r}" if rabs else f"R[{r - row}]"
        return rs + cs

    return _outside_quotes(formula, lambda part: _SIG_REF.sub(sub, part))


def shift(text: str, dr: int, dc: int) -> str:
    """Move the relative parts of every A1 reference in text by (dr, dc), as Excel does when copying."""

    def sub(m: re.Match[str]) -> str:
        cabs, cname, rabs, rnum = m.groups()
        c = col_to_num(cname) + (0 if cabs else dc)
        r = int(rnum) + (0 if rabs else dr)
        return f"{cabs}{num_to_col(max(c, 1))}{rabs}{max(r, 1)}"

    return _outside_quotes(text, lambda part: _SIG_REF.sub(sub, part))


def number_key(v: float) -> str:
    """Key of a Constant node: the number's shortest text, so 0.21 and 21% share one node."""
    s = repr(float(v))
    return s[:-2] if s.endswith(".0") else s


def operands(formula: str) -> list[tuple[str, object]]:
    """The parts of a formula the graph needs, in order: ("func", NAME), ("number", value), ("range", text),
    ("error", "#REF!"). A number followed by % is divided by 100. Raises on text the tokenizer rejects."""
    from openpyxl.formula.tokenizer import Token, Tokenizer

    toks = [t for t in Tokenizer(formula).items if t.type != Token.WSPACE]
    out: list[tuple[str, object]] = []
    for i, tok in enumerate(toks):
        if tok.type == Token.FUNC and tok.subtype == Token.OPEN:
            out.append(("func", tok.value.rstrip("(").upper().replace("_XLFN.", "")))
        elif tok.type == Token.OPERAND:
            if tok.subtype == Token.NUMBER:
                v = float(tok.value)
                nxt = toks[i + 1] if i + 1 < len(toks) else None
                if nxt is not None and nxt.type == Token.OP_POST and nxt.value == "%":
                    v /= 100
                out.append(("number", v))
            elif tok.subtype == Token.ERROR:
                if tok.value.upper() == "#REF!":
                    out.append(("error", tok.value))
            elif tok.subtype == Token.RANGE:
                out.append(("range", tok.value))
    return out
