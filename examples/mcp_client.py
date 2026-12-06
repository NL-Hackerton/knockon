"""Drive the Knock-On MCP server over stdio the way an agent would (no LLM needed).

    uv run python examples/mcp_client.py examples/workbooks/saas_plan.xlsx
"""

from __future__ import annotations

import asyncio
import json
import sys

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


def _show(title: str, result) -> None:
    print(f"\n== {title}")
    data = getattr(result, "structuredContent", None)
    if data is None:
        data = [getattr(c, "text", c) for c in result.content]
    text = json.dumps(data, indent=1, default=str)
    print(text if len(text) < 2500 else text[:2500] + "\n...")


async def main(workbook: str) -> None:
    params = StdioServerParameters(command=sys.executable, args=["-m", "knockon.cli", "mcp", workbook])
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            tools = await session.list_tools()
            print("tools:", ", ".join(t.name for t in tools.tools))
            _show("find_cell('tax rate')", await session.call_tool("find_cell", {"text": "tax rate", "limit": 3}))
            _show("check_edit(tax rate -> net income 2032)",
                  await session.call_tool("check_edit", {"input": "tax rate", "expect": ["net income 2032"]}))
            _show("whatif(P&L!H14 reads TaxRate)",
                  await session.call_tool("whatif", {"cell": "P&L!H14", "new": "=MAX(0,H12*TaxRate)"}))
            _show("read_cypher(typed constants)", await session.call_tool("read_cypher", {
                "query": "MATCH (c:Cell)-[:USES_CONSTANT]->(k:Constant) RETURN k.value AS constant, "
                         "count(c) AS cells ORDER BY cells DESC LIMIT 5"}))


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1] if len(sys.argv) > 1 else "examples/workbooks/saas_plan.xlsx"))
