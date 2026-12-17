# Benchmark: multi-heldout

agent: multi | model: openai/gpt-oss-120b | reasoning: low | max tool calls: 11 | traffic: 3 rps | started: 2026-12-13T06:00:03

## Summary

| metric | value |
|---|---|
| scenarios_total | 5 |
| scenarios_counted | 5 |
| excluded | {} |
| success_% | 80 |
| root_cause_service_% | 100 |
| root_cause_exact_% | 40 |
| outcome_% | 80 |
| avg_wrong_actions | 0.0 |
| avg_tool_calls | 13.2 |
| avg_tokens | 24698 |
| avg_seconds | 183 |

## Per scenario

| id | difficulty | status | success | root cause (got / truth) | recovered | wrong actions | tool calls | tokens | sec | retries | wait s |
|---|---|---|---|---|---|---|---|---|---|---|---|
| S06 | medium | ok | True | orders:bad_config / orders:bad_config | True | 0 | 11 | 20392 | 117 | 10 | 60 |
| S07 | hard | ok | True | orders:db_slow / orders:bad_config | True | 0 | 11 | 21701 | 236 | 11 | 77 |
| S08 | medium | ok | True | worker:crash / worker:stalled | True | 0 | 10 | 16959 | 95 | 5 | 43 |
| S09 | hard | ok | True | orders:bad_config / orders:bad_config | True | 0 | 13 | 21852 | 210 | 11 | 67 |
| S10 | hard | ok | False | payments:bad_deploy,orders:latency / orders:memory_leak,payments:error_spike | True | 0 | 21 | 42585 | 255 | 34 | 211 |