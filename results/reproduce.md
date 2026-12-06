# Clean-environment check

2026-12-06, macOS 26.7 (Apple silicon), uv 0.13.10, fresh clone of the final code:

```text
$ git clone https://github.com/NL-Hackerton/knockon && cd knockon && uv sync --all-extras
$ uv run knockon check examples/workbooks/saas_plan.xlsx "tax rate" --expect "net income 2032"
Assumptions!C12 (Tax rate | TaxRate) = 0.21: 1 cell(s) downstream
  -> P&L!H15 (Net income | 2032): NO_EFFECT
  ! changing Assumptions!C12 will not move P&L!H15 (Net income | 2032): P&L!H14 type the input's value instead of reading it
NOT OK
$ uv run python -m pytest -q tests
29 passed
```

With an empty uv cache (an earlier run the same day), clone and install took 9 s and the first result came 11 s
after the clone started; with a warm cache, 5 s. Installed: Python 3.13.14, relate-db 1.5.0, openpyxl 3.1.5,
mcp 2.3.0, formualizer 0.17.0. Running the commands left the committed `.rl` stores unchanged (`git status` clean).
