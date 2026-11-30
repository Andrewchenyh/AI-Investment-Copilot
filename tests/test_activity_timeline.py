import pytest

from apps.activity_timeline import describe_activity_event


@pytest.mark.parametrize(
    ("event_name", "event_data", "expected_description"),
    [
        (
            "start",
            {"trace_id": "trace-123"},
            "Starting your analysis…",
        ),
        (
            "tool_call",
            {
                "step": 2,
                "tool_name": "get_options_chain",
            },
            "Checking option quotes…",
        ),
        (
            "tool_result",
            {
                "tool_name": "get_options_chain",
                "success": True,
            },
            "Checked option quotes.",
        ),
        (
            "final_answer",
            {"answer": "Complete."},
            "Analysis complete.",
        ),
        (
            "error",
            {"message": "Analysis failed."},
            "Analysis interrupted.",
        ),
    ],
)
def test_describe_activity_event_returns_observable_status(
    event_name: str,
    event_data: dict,
    expected_description: str,
) -> None:
    assert (
        describe_activity_event(event_name, event_data)
        == expected_description
    )


def test_describe_activity_event_reports_final_synthesis_without_thought(
) -> None:
    private_thought = "Unstructured model-generated reasoning."

    description = describe_activity_event(
        "thought",
        {
            "step": 3,
            "action_type": "final_answer",
            "thought": private_thought,
        },
    )

    assert description == "Writing up the results…"
    assert private_thought not in description


def test_describe_activity_event_hides_tool_call_thought() -> None:
    description = describe_activity_event(
        "thought",
        {
            "step": 1,
            "action_type": "tool_call",
            "thought": "I should inspect ORCL's latest price.",
        },
    )

    assert description is None


def test_describe_activity_event_hides_raw_tool_failure() -> None:
    raw_error = "Provider secret or implementation detail"

    description = describe_activity_event(
        "tool_result",
        {
            "tool_name": "get_current_price",
            "success": False,
            "error": raw_error,
        },
    )

    assert description == "Couldn’t check latest closing price."
    assert raw_error not in description


def test_describe_activity_event_ignores_unknown_event() -> None:
    assert describe_activity_event("unknown", {}) is None
