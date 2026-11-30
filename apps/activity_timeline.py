from typing import Any


_TOOL_ACTIVITIES = {
    "get_current_price": "latest closing price",
    "get_historical_volatility": "historical volatility",
    "analyze_technical_indicators": "technical indicators",
    "get_options_chain": "option quotes",
    "analyze_cash_secured_put": "put payoff",
}


def describe_activity_event(
    event_name: str,
    event_data: dict[str, Any],
) -> str | None:
    if event_name == "start":
        return "Starting your analysis…"

    if event_name == "thought" and event_data["action_type"] == "final_answer":
        return "Writing up the results…"

    if event_name in {"tool_call", "tool_result"}:
        subject = _TOOL_ACTIVITIES.get(event_data["tool_name"], "market data")
        if event_name == "tool_call":
            return f"Checking {subject}…"
        if event_data["success"]:
            return f"Checked {subject}."
        return f"Couldn’t check {subject}."

    if event_name == "final_answer":
        return "Analysis complete."

    if event_name == "error":
        return "Analysis interrupted."

    return None
