# Benchmark: multi-tuned

agent: multi | model: openai/gpt-oss-120b | reasoning: low | max tool calls: 11 | traffic: 3 rps | started: 2026-12-13T05:06:44

## Summary

| metric | value |
|---|---|
| scenarios_total | 5 |
| scenarios_counted | 5 |
| excluded | {} |
| success_% | 100 |
| root_cause_service_% | 100 |
| root_cause_exact_% | 60 |
| outcome_% | 100 |
| avg_wrong_actions | 0.4 |
| avg_tool_calls | 11.6 |
| avg_tokens | 19980 |
| avg_seconds | 146 |

## Per scenario

| id | difficulty | status | success | root cause (got / truth) | recovered | wrong actions | tool calls | tokens | sec | retries | wait s |
|---|---|---|---|---|---|---|---|---|---|---|---|
| S01 | easy | ok | True | payments:db_slow / payments:latency | True | 0 | 14 | 21479 | 137 | 9 | 67 |
| S02 | easy | ok | True | payments:crash / payments:crash | True | 0 | 13 | 20308 | 110 | 9 | 39 |
| S03 | medium | ok | True | orders:memory_leak / orders:memory_leak | True | 0 | 8 | 13522 | 86 | 4 | 25 |
| S04 | medium | ok | True | orders:bad_deploy / orders:bad_deploy | True | 0 | 11 | 20463 | 133 | 13 | 76 |
| S05 | hard | ok | True | payments:bad_deploy / payments:db_slow | False | 2 | 12 | 24130 | 265 | 13 | 85 |