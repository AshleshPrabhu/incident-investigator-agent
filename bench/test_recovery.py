"""Regression tests for benchmark recovery event matching.

Run with:
    uv run python -m bench.test_recovery
"""

from bench import environment


def test_resolved_incident_is_not_hidden_by_a_later_alert() -> None:
    events = [
        {"type": "incident_opened", "incident_id": "inc_s02"},
        {"type": "incident_resolved", "incident_id": "inc_s02"},
        {"type": "incident_opened", "incident_id": "inc_other"},
    ]
    original_read_events = environment.read_events
    try:
        environment.read_events = lambda: events
        assert environment.Environment().recovered(
            timeout=0.1, incident_id="inc_s02"
        ) is True
        assert environment.Environment().recovered(
            timeout=0, incident_id="inc_missing"
        ) is False
    finally:
        environment.read_events = original_read_events


if __name__ == "__main__":
    test_resolved_incident_is_not_hidden_by_a_later_alert()
    print("recovery regression: PASS")
