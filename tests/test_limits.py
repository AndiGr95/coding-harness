import pytest

from harness.limits import LimitExceeded, Limits, LimitTracker, truncate_output


def test_action_limit_stops_after_max():
    tracker = LimitTracker(Limits(max_actions=3))
    for _ in range(3):
        tracker.record_action()

    with pytest.raises(LimitExceeded) as error:
        tracker.record_action()

    assert error.value.reason == "action_limit"
    assert tracker.actions == 3  # the 4th action was not counted or run


def test_denied_limit():
    tracker = LimitTracker(Limits(max_denied=2))
    tracker.record_denied()
    with pytest.raises(LimitExceeded) as error:
        tracker.record_denied()
    assert error.value.reason == "denied_limit"


def test_retry_limit():
    tracker = LimitTracker(Limits(max_retries=2))
    tracker.record_retry()
    with pytest.raises(LimitExceeded) as error:
        tracker.record_retry()
    assert error.value.reason == "retry_limit"


def test_summary_counts():
    tracker = LimitTracker()
    tracker.record_action()
    tracker.record_denied()
    assert tracker.summary() == {"actions": 1, "denied": 1, "retries": 0}


def test_short_output_unchanged():
    assert truncate_output("hello", 100) == "hello"


def test_long_output_is_bounded_and_marked():
    text = "START" + "x" * 10_000 + "END"
    result = truncate_output(text, 200)

    assert "[output shortened" in result
    assert result.startswith("START")
    assert result.endswith("END")
    assert len(result) < 300  # 200 kept characters + the marker
