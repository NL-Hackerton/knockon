#!/usr/bin/env bash
# Give a Claude Code agent the same request twice: with plain read/write tools only, and with Knock-On added.
# Requires the `claude` CLI, logged in. Personal memory files and hooks are switched off for these runs so the
# agent sees only the request and the tools.
#   examples/agent_demo/run.sh <name> <workbook.xlsx> <request.txt> [runs]
#   examples/agent_demo/run.sh group examples/workbooks/group_plan.xlsx examples/agent_demo/request_group.txt 3
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
root="$(cd "$here/../.." && pwd)"
name="$1"
book="$(cd "$(dirname "$2")" && pwd)/$(basename "$2")"
request="$3"
runs="${4:-3}"
out="$root/results/agent_demo/$name"
mkdir -p "$out"
work="$(mktemp -d)"

cat > "$work/plain.json" <<EOF
{"mcpServers": {"sheet": {"command": "uv", "args": ["--directory", "$root", "run", "python", "$here/plain_tools.py", "$book"]}}}
EOF
cat > "$work/gated.json" <<EOF
{"mcpServers": {
  "sheet": {"command": "uv", "args": ["--directory", "$root", "run", "python", "$here/plain_tools.py", "$book"]},
  "knockon": {"command": "uv", "args": ["--directory", "$root", "run", "knockon", "mcp", "$book"]}}}
EOF

prompt="$(cat "$request")"
plain_tools="mcp__sheet__list_sheet,mcp__sheet__get_cell,mcp__sheet__set_cell"
gated_tools="$plain_tools,mcp__knockon__find_cell,mcp__knockon__check_edit,mcp__knockon__whatif,mcp__knockon__impact,mcp__knockon__lineage,mcp__knockon__explain_path,mcp__knockon__risks"

for i in $(seq 1 "$runs"); do
  for mode in plain gated; do
    tools="$plain_tools"; [ "$mode" = gated ] && tools="$gated_tools"
    (cd "$work" && CLAUDE_CODE_DISABLE_CLAUDE_MDS=1 CLAUDE_CODE_DISABLE_AUTO_MEMORY=1 \
      claude -p "$prompt" --model sonnet --settings '{"disableAllHooks": true}' --strict-mcp-config \
      --mcp-config "$work/$mode.json" --allowedTools "$tools" --output-format stream-json --verbose) \
      > "$out/$mode-$i.jsonl" || true
  done
done
uv --directory "$root" run python "$here/summarize.py" "$out"
