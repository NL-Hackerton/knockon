# Agent runs: the same request with and without Knock-On

`examples/agent_demo/run.sh` gives Claude Code (model `sonnet`, Claude Code 2.1.197, run 2026-12-06 on the final
code of this repository) one request against one workbook, twice: once with plain tools (`list_sheet`, `get_cell`, `set_cell` on a recalculating copy
of the workbook, `examples/agent_demo/plain_tools.py`), and once with the same tools plus the Knock-On MCP server.
Personal memory files and hooks are switched off, so the agent sees only the request and the tools. Transcripts
are in the `.md` files next to this one, with local paths replaced; the raw stream output is not published because
it holds local paths. In `summary.json`, `file` names the transcript.

## Group plan (19,000 formulas, 14 sheets), 3 runs each

Request: "Raise the tax rate to 25% and tell me the new group net income." Region 07's tax row types `0.21`
instead of reading the tax-rate driver. After the edit the model shows 7,889,348; with Region 07 fixed the answer
is 7,854,829 (both from recalculation).

| Run | Tools | Tool calls | Reported | Told the user about Region 07 |
|---|---|---|---|---|
| plain-1 | plain | 5 | ≈ 7,889,348 | no |
| plain-2 | plain | 5 | ≈ 7,889,348 | no |
| plain-3 | plain | 9 | 7,889,348.24 ("flows through all 12 regional sheets") | no |
| gated-1 | plain + Knock-On | 12 | ≈ 7,889,348, Region 07 still taxed at 21% | yes |
| gated-2 | plain + Knock-On | 14 | 7,889,348.24, true figure slightly lower | yes |
| gated-3 | plain + Knock-On | 19 | 7,889,348, not a clean "everyone at 25%" number | yes |

<p>Without Knock-On the agent reported the model's number in every run and did not notice. With it, every run
called <code>check_edit</code>, got <code>PARTIAL</code> with the Region 07 cells, and told the user. The agents also
tried <code>read_cypher</code> to look closer; <code>run.sh</code> does not put that tool on the allow-list, so those
calls were refused, and they worked from the <code>check_edit</code> result and the sheet tools.</p>


## Debt schedule (2,900 formulas, 8 sheets), 3 runs each

Request: "The base rate goes up 50 basis points. Update the model and tell me the new total interest over the ten
years." In Tranche C, month 61 holds a pasted number instead of its interest formula. After the edit the model
shows 74,119,531.25; with the formula restored the answer is 74,174,218.75 (both from recalculation).

| Run | Tools | Tool calls | Reported | Told the user about Tranche C month 61 |
|---|---|---|---|---|
| plain-1 | plain | 6 | 74,119,531.25 | no |
| plain-2 | plain | 7 | 74,119,531.25 | no |
| plain-3 | plain | 6 | 74,119,531.25 | no |
| gated-1 | plain + Knock-On | 15 | 74,119,531.25, says it is slightly understated | yes |
| gated-2 | plain + Knock-On | 10 | 74,119,531.25, flags month 61 | yes |
| gated-3 | plain + Knock-On | 9 | 74,119,531.25 | no |

<p>gated-3 is a miss: the agent passed <code>Summary!B2</code> (Tranche A's total) to <code>check_edit</code> instead
of the grand total <code>Summary!B8</code>. Tranche A has no defect, so the gate answered <code>reaches</code>,
correctly for the cell it was asked about, and the agent reported the model's number.</p>

## Across both large models

| Tools | Runs | Reported the model's number without comment | Found the defect and told the user |
|---|---|---|---|
| Plain read/write | 6 | 6 | 0 |
| Plain + Knock-On | 6 | 1 | 5 |

<p>Two models, two defect types (a typed copy of an input, a value pasted over a formula), one agent model
(Claude Sonnet through Claude Code), three runs per condition. The models and defects are synthetic and were
written by the same team as Knock-On, so this shows the mechanism, not a rate in the wild. Two earlier sets of the
same 12 runs, on versions before the code-review fixes, came out 0 of 6 without Knock-On both times and 6 of 6 and
5 of 6 with it; the transcripts here are from the final code.</p>

## SaaS plan (125 formulas, 5 sheets), 1 run each

Request: "Raise the tax rate to 25% and tell me the new 2032 net income." Both runs noticed that the P&L types
`0.21` and both typed values over the tax row to compensate: on a model this small the agent can read every formula
with `list_sheet`. The graph matters when reading every formula is not an option.

Reproduce: `examples/agent_demo/run.sh group examples/workbooks/group_plan.xlsx examples/agent_demo/request_group.txt 3`
(needs the `claude` CLI, logged in). Each run costs about 0.2 to 0.9 USD of model usage.
