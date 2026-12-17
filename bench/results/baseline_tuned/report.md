# Benchmark: baseline_tuned

agent: baseline | model: openai/gpt-oss-120b | reasoning: low | max tool calls: 15 | traffic: 3 rps | started: 2026-12-13T04:16:09

## Summary

| metric | value |
|---|---|
| scenarios_total | 5 |
| scenarios_counted | 5 |
| excluded | {} |
| success_% | 40 |
| root_cause_service_% | 80 |
| root_cause_exact_% | 40 |
| outcome_% | 40 |
| avg_wrong_actions | 0.4 |
| avg_tool_calls | 8.2 |
| avg_tokens | 24402 |
| avg_seconds | 101 |

## Per scenario

| id | difficulty | status | success | root cause (got / truth) | recovered | wrong actions | tool calls | tokens | sec | retries | wait s |
|---|---|---|---|---|---|---|---|---|---|---|---|
| S01 | easy | ok | True | payments:bad_config / payments:latency | True | 0 | 8 | 25376 | 131 | 5 | 102 |
| S02 | easy | ok | True | payments:crash / payments:crash | True | 0 | 5 | 11501 | 36 | 2 | 9 |
| S03 | medium | ok | False | - / orders:memory_leak | True | 0 | 9 | 24870 | 92 | 4 | 66 |
| S04 | medium | ok | False | orders:db_slow / orders:bad_deploy | False | 1 | 10 | 30145 | 141 | 9 | 88 |
| S05 | hard | ok | False | payments:db_slow / payments:db_slow | False | 1 | 9 | 30120 | 106 | 6 | 79 |