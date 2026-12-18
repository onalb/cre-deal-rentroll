# Gold eval

Two cases. Each start uploads La Cordoba Rent Roll 04-20-21 (2) 164.xlsx, then runs Planless and With Plan. The figures in the tables are one example session of 3 runs, so the layout can be read before a live pass.

G, C, and R are the live judge. Accuracy is this page: the answer hit every gold fact. Tool calls is this page: each best-case tool ran once, and no other work tool ran. Plan is this page: Planless never calls create_plan, update_plan, or update_plan_status. With Plan calls create_plan once, before any work tool. `score_gcr` is ignored.

## Summary

| Case | Scored | G mean/Std | C mean/Std | R mean/Std | Accuracy | Tool calls | Plan |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Planless | 3/3 | 5.00 ±0.00 | 5.00 ±0.00 | 5.00 ±0.00 | 3/3 | 3/3 | 3/3 |
| With Plan | 3/3 | 4.67 ±0.58 | 4.67 ±0.58 | 5.00 ±0.00 | 2/3 | 2/3 | 2/3 |

Accuracy `2/3` means two runs stated every gold fact. Tool calls `2/3` means two runs matched the best-case tool budget. Plan `2/3` means two runs opened with one create_plan.

## Run log

| Case | Run | G | C | R | Accuracy | Tool calls | Plan | Time | Tokens |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Planless | 1 of 3 | 5 | 5 | 5 | pass | query_units 1/1 | pass | 8.4s | in 4200 · out 220 |
| Planless | 2 of 3 | 5 | 5 | 5 | pass | query_units 1/1 | pass | 8.1s | in 4180 · out 210 |
| Planless | 3 of 3 | 5 | 5 | 5 | pass | query_units 1/1 | pass | 9.0s | in 4310 · out 240 |
| With Plan | 1 of 3 | 5 | 5 | 5 | pass | query_units 1/1 · compute_income 1/1 · compute_noi 1/1 · compute_cap_rate 1/1 | pass | 22.4s | in 9100 · out 880 |
| With Plan | 2 of 3 | 5 | 4 | 5 | miss | query_units 1/1 · compute_income 1/1 · compute_noi 1/1 · compute_cap_rate 0/1 | pass | 19.1s | in 8700 · out 740 |
| With Plan | 3 of 3 | 4 | 5 | 5 | pass | query_units 1/1 · compute_income 1/1 · compute_noi 1/1 · compute_cap_rate 1/1 | pass | 23.0s | in 9400 · out 910 |

## Planless · run 1

| Field | Record |
| --- | --- |
| Prompt | What's the unit count? |
| Gold answer | unit count 10 |
| Plan check | No checklist. The work tool ran on its own. |
| Tools | `query_units` ×1 |
| Tool calls | query_units 1/1 |

## With Plan · run 2

| Field | Record |
| --- | --- |
| Prompt | Give me the average unit size, the in-place monthly income, NOI with $400,000 of annual operating expenses, and the implied cap rate at a $12,000,000 ask. |
| Gold answer | average unit size · in-place monthly · NOI · implied cap |
| Plan check | create_plan ran once, before the work tools. |
| Tools | `query_units` ×1 · `compute_income` ×1 · `compute_noi` ×1 |
| Tool calls | query_units 1/1 · compute_income 1/1 · compute_noi 1/1 · compute_cap_rate 0/1 |

## Gold responses

The runner fills roll fields from the upload. NOI is annualized in-place income minus $400,000. Implied cap is that NOI divided by $12,000,000.

### Planless

What's the unit count?

| Check | Gold |
| --- | --- |
| Facts from the roll | unit count |
| Best-case tool calls | `query_units` ×1 |
| Checklist | none. `create_plan`, `update_plan`, and `update_plan_status` fail the run |
| Off the path | `osm_geocode`, `web_search`, `compute_income`, `compute_noi`, `compute_cap_rate`, `ask_prediction_agent` |

### With Plan

Give me the average unit size, the in-place monthly income, NOI with $400,000 of annual operating expenses, and the implied cap rate at a $12,000,000 ask.

| Check | Gold |
| --- | --- |
| Facts from the roll | average unit size, in-place monthly income |
| Computed | NOI = annualized in-place income − $400,000; implied cap = NOI / $12,000,000 |
| Best-case tool calls | `query_units` ×1, `compute_income` ×1, `compute_noi` ×1, `compute_cap_rate` ×1 |
| Checklist | `create_plan` once, before any work tool |
| Off the path | `osm_geocode`, `web_search`, `ask_prediction_agent` |
