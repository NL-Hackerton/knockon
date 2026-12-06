"""A plain spreadsheet tool server: read and write cells, with recalculation. No dependency graph.

This is the toolset an agent typically has when it edits a workbook. examples/agent_demo/run.sh gives an
agent this server alone, then this server plus Knock-On, and records both transcripts.

    python examples/agent_demo/plain_tools.py <workbook.xlsx>
"""

from __future__ import annotations

import sys

import formualizer
from mcp.server.mcpserver import MCPServer

from knockon import refs


def build(path: str) -> MCPServer:
    wb = formualizer.Workbook.load_path(path)
    wb.evaluate_all()
    sheets = {}
    import openpyxl

    for ws in openpyxl.load_workbook(path, data_only=False).worksheets:
        sheets[ws.title] = [[c.value for c in row] for row in ws.iter_rows()]
    app = MCPServer(name="sheet", instructions="Read and write cells of one workbook. Values recalculate on write.")

    def _area(cell: str):
        sheet, addr = cell.rsplit("!", 1)
        a = refs.parse_area(sheet.strip("'"), addr)
        if a is None:
            raise ValueError(f"not a cell reference: {cell}")
        return a

    @app.tool()
    def list_sheet(sheet: str) -> list[list]:
        """The cells of a sheet as rows of [address, content], where content is the formula or typed value."""
        rows = sheets.get(sheet)
        if rows is None:
            raise ValueError(f"no sheet named {sheet}; sheets: {', '.join(sheets)}")
        out = []
        for r, row in enumerate(rows, start=1):
            for c, v in enumerate(row, start=1):
                if v is not None:
                    out.append([refs.addr(r, c), str(v)])
        return out

    @app.tool()
    def get_cell(cell: str) -> dict:
        """Current (recalculated) value of a cell like 'P&L!H15'."""
        a = _area(cell)
        return {"cell": cell, "value": wb.get_value(a.sheet, a.r1, a.c1)}

    @app.tool()
    def set_cell(cell: str, value: float) -> dict:
        """Type a number into a cell and recalculate the workbook."""
        a = _area(cell)
        wb.set_value(a.sheet, a.r1, a.c1, value)
        wb.evaluate_all()
        return {"cell": cell, "value": value, "recalculated": True}

    return app


if __name__ == "__main__":
    build(sys.argv[1]).run(transport="stdio")
