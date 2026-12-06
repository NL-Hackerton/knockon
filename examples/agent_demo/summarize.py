"""Turn the agent runs (stream-json) into readable transcripts and a summary table.

Local paths (home folder, temporary folders) are replaced in everything written, so the transcripts can be
published; the raw .jsonl files stay local.
"""

from __future__ import annotations

import glob
import json
import os
import re
import sys

# The answer warns the user when it names the defect: a hardcoded or pasted number, the cell or region that holds
# it, or a reference that does not follow the input. A bare "0.21" does not count ("was 0.21" is just the old rate).
WARN = re.compile(r"hard-?cod|pasted|stale|Region 07|Tranche C|month 61|C62\b|P&L!C14|\*0\.21|types? 0\.21|"
                  r"does(?:n't| not) (?:read|reference|use|change|move|affect)|won't|will not|"
                  r"not (?:linked|connected|wired)|no effect|no_effect|bypass", re.I)
HOME = os.path.expanduser("~")


def _redact(text: str) -> str:
    text = text.replace(HOME, "~")
    return re.sub(r"/(?:private/)?var/folders/[^\s\"'`\\]+", "<tmp>", text)


def transcript(path: str) -> tuple[str, dict]:
    lines, calls, final, cost = [], [], "", None
    for raw in open(path):
        d = json.loads(raw)
        if d.get("type") == "assistant":
            for c in d["message"]["content"]:
                if c["type"] == "text" and c["text"].strip():
                    lines.append(f"**agent:** {c['text'].strip()}")
                    final = c["text"].strip()
                elif c["type"] == "tool_use":
                    name = c["name"].replace("mcp__", "")
                    calls.append(name)
                    lines.append(f"**tool call** `{name}` `{json.dumps(c['input'])}`")
        elif d.get("type") == "user":
            for c in d["message"]["content"]:
                if isinstance(c, dict) and c.get("type") == "tool_result":
                    body = c["content"]
                    text = body[0].get("text", "") if isinstance(body, list) and body else str(body)
                    text = text if len(text) < 700 else text[:700] + " …"
                    lines.append(f"**tool result:** `{text}`")
        elif d.get("type") == "result":
            cost = d.get("total_cost_usd")
            final = d.get("result") or final
    info = {"file": os.path.basename(path).replace(".jsonl", ".md"), "tool_calls": calls, "final": _redact(final),
            "set_tax_rate": any(n.endswith("set_cell") for n in calls),
            "used_knockon": any(n.startswith("knockon__") for n in calls),
            "warned": bool(WARN.search(final or "")), "cost_usd": cost}
    return _redact("\n\n".join(lines)), info


def main(folder: str) -> None:
    rows = []
    for path in sorted(glob.glob(os.path.join(folder, "*.jsonl"))):
        text, info = transcript(path)
        with open(path.replace(".jsonl", ".md"), "w") as f:
            f.write(f"# {info['file'].replace('.md', '')}\n\n{text}\n")
        rows.append(info)
    with open(os.path.join(folder, "summary.json"), "w") as f:
        json.dump(rows, f, indent=1)
    for r in rows:
        print(f"{r['file']:14} knockon={r['used_knockon']!s:5} set_cell={r['set_tax_rate']!s:5} "
              f"warned={r['warned']!s:5} | {r['final'][:150]!r}")


if __name__ == "__main__":
    main(sys.argv[1])
