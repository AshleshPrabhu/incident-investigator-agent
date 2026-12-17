# Benchmark: baseline_heldout

agent: baseline | model: openai/gpt-oss-120b | reasoning: low | max tool calls: 15 | traffic: 3 rps | started: 2026-12-13T03:23:51

## Summary

| metric | value |
|---|---|
| scenarios_total | 5 |
| scenarios_counted | 5 |
| excluded | {} |
| success_% | 60 |
| root_cause_service_% | 80 |
| root_cause_exact_% | 60 |
| outcome_% | 60 |
| avg_wrong_actions | 0.0 |
| avg_tool_calls | 8.6 |
| avg_tokens | 24628 |
| avg_seconds | 70 |

## Per scenario

| id | difficulty | status | success | root cause (got / truth) | recovered | wrong actions | tool calls | tokens | sec | retries | wait s |
|---|---|---|---|---|---|---|---|---|---|---|---|
| S06 | medium | ok | True | orders:bad_config / orders:bad_config | True | 0 | 12 | 33573 | 145 | 8 | 115 |
| S07 | hard | ok | True | orders:bad_config / orders:bad_config | True | 0 | 8 | 24369 | 60 | 4 | 34 |
| S08 | medium | ok | True | worker:crash / worker:stalled | True | 0 | 9 | 22564 | 62 | 4 | 38 |
| S09 | hard | ok | False | orders:bad_config / orders:bad_config | False | 0 | 7 | 23409 | 60 | 3 | 16 |
| S10 | hard | ok | False | payments:crash / orders:memory_leak,payments:error_spike | True | 0 | 7 | 19225 | 24 | 0 | 0 |