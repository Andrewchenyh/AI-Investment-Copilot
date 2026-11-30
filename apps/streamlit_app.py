import os
import re
from dataclasses import dataclass, field
from html import escape
from pathlib import Path

import requests
import streamlit as st
from dotenv import load_dotenv

from apps.activity_timeline import describe_activity_event
from apps.charts import build_csp_payoff_figure, build_technical_snapshot_figure
from apps.csp_payoff import build_csp_payoff_series
from apps.grounded_evidence import build_grounded_evidence
from apps.options_charts import build_options_liquidity_figure
from apps.options_liquidity import build_options_liquidity_snapshot, format_selection_basis
from apps.sse_client import (
    SSEProtocolError,
    parse_sse_lines,
    require_terminal_event,
    validate_event_payloads,
)
from apps.technical_snapshot import build_technical_snapshot

load_dotenv()

API_BASE_URL = os.getenv("API_BASE_URL", "http://127.0.0.1:8000")
API_KEY = os.getenv("COPILOT_API_KEY", "")
STYLE_PATH = Path(__file__).parent / "assets" / "styles.css"

_DOLLAR_AMOUNT_START = r"[^\S\r\n]*[+\-−]?(?:\d|\.\d)"
_ANSWER_MARKDOWN_SPANS = re.compile(
    # Preserve code spans and fences.
    r"(?<![`~])(?P<delimiter>`+|~{3,})(?![`~])"
    r"[\s\S]*?(?<![`~])(?P=delimiter)(?![`~])"
    # Preserve display math and inline math with a distinct closing delimiter.
    r"|(?<![\\$])\$\$(?!\$)[\s\S]*?(?<![\\$])\$\$(?!\$)"
    r"|(?<![\\$])\$(?![\s$])(?:\\.|[^\\$\r\n])*?(?<!\s)\$"
    rf"(?![\w$]|{_DOLLAR_AMOUNT_START})"
    rf"|(?P<currency>(?<![\\$])\$(?={_DOLLAR_AMOUNT_START}))"
)

EXAMPLES = {
    "Amazon $220 put": "Is it a good time to write a $220 cash-secured put on AMZN?",
    "Apple’s moving average": "Analyze AAPL using RSI 14 and a 50-day moving average.",
    "TSLA volatility": "How volatile has TSLA been recently?",
    "NVDA put options": "Is it a good time to write a cash-secured put on NVDA?",
}


@dataclass
class Analysis:
    question: str
    answer: str = ""
    error: str = ""
    trace_id: str = ""
    trace: list[dict] = field(default_factory=list)
    activity: list[str] = field(default_factory=list)


def stream_sse_events(query: str, session_id: str | None = None):
    with requests.post(
        f"{API_BASE_URL}/analyze/stream",
        json={"query": query, "session_id": session_id},
        headers={"X-API-Key": API_KEY},
        stream=True,
        timeout=180,
    ) as response:
        response.raise_for_status()
        yield from require_terminal_event(
            validate_event_payloads(parse_sse_lines(response.iter_lines(decode_unicode=True)))
        )


def set_question(question: str):
    st.session_state.question = question
    st.session_state.pop("question_error", None)


def submit_question():
    question = st.session_state.question.strip()
    if not question:
        st.session_state.question_error = "Enter a question first."
        return
    st.session_state.pending_question = question
    st.session_state.pop("question_error", None)


def return_to_editor(question: str):
    st.session_state.pop("analysis", None)
    set_question(question)


def question_editor():
    st.title("What are you researching?", anchor=False)
    editor, examples = st.columns([1.9, 1], gap="large")
    with editor:
        with st.form("question_form", border=False):
            st.text_area(
                "Your question",
                key="question",
                placeholder="Ask about a stock, an option, or a price trend…",
                height=120,
                label_visibility="collapsed",
            )
            if st.session_state.get("question_error"):
                st.error(st.session_state.question_error)
            st.form_submit_button("Analyze", type="primary", on_click=submit_question)

    with examples, st.container(key="examples", gap=None):
        st.subheader("Start with a topic", anchor=False)
        for label, question in EXAMPLES.items():
            st.button(label, on_click=set_question, args=(question,), type="tertiary")


def figures_table(rows):
    st.dataframe(
        rows,
        hide_index=True,
        width="stretch",
        column_config={"Evidence": "Source or calculation"},
    )


def run_analysis(result: Analysis, session_id: str):
    progress = st.empty()
    preview = st.empty()
    progress.caption("Starting your analysis…")
    try:
        for event, data in stream_sse_events(result.question, session_id):
            result.trace_id = data.get("trace_id", result.trace_id)
            description = describe_activity_event(event, data)
            if description:
                result.activity.append(description)
                progress.caption(description)

            if event in {"thought", "tool_result"}:
                result.trace.append(data)
            if event == "tool_result" and data["success"]:
                rows = build_grounded_evidence(result.trace)
                if rows:
                    with preview.container():
                        figures_table(rows)
            elif event == "final_answer":
                result.answer = data["answer"]
                result.trace = data["trace"]
            elif event == "error":
                result.error = data["message"]
                result.trace = data.get("trace", result.trace)
    except requests.Timeout:
        result.error = "The request timed out. Try asking again."
    except requests.RequestException:
        result.error = "The analysis service is unavailable. Try again in a moment."
    except SSEProtocolError:
        result.error = "The response was interrupted. Try asking again."
    finally:
        progress.empty()
        preview.empty()


def plot(figure):
    # Plotly's SVG title cannot wrap its source line on narrow viewports.
    st.html(
        '<div class="chart-heading" role="heading" aria-level="2">'
        f'{figure.layout.title.text}</div>'
    )
    figure.update_layout(
        title_text=None,
        height=figure.layout.height - figure.layout.margin.t + 35,
        margin_t=35,
    )
    st.plotly_chart(figure, width="stretch", theme=None, config={"displayModeBar": False})


def show_analysis(result: Analysis):
    if result.error or not result.answer:
        st.error(result.error or "The analysis was interrupted. Try asking again.")
        st.button("Edit question", on_click=return_to_editor, args=(result.question,))

    payoff = build_csp_payoff_series(result.trace)
    if payoff:
        plot(build_csp_payoff_figure(payoff))
        st.caption(
            f"One {payoff.contract_size}-share contract at a premium of "
            f"${payoff.premium:,.2f} per share. Excludes fees, taxes and early assignment."
        )

    if result.answer:
        with st.container(key="answer"):
            # Streamlit can interpret text between two prices as LaTeX.
            answer_markdown = _ANSWER_MARKDOWN_SPANS.sub(
                lambda match: r"\$" if match.lastgroup == "currency" else match[0],
                result.answer,
            )
            st.markdown(answer_markdown)

    options = build_options_liquidity_snapshot(result.trace)
    if options:
        options_figure = build_options_liquidity_figure(options)
        if options_figure is not None:
            plot(options_figure)
            st.caption(f"Contracts selected by {format_selection_basis(options.selection_basis)}.")

    technicals = build_technical_snapshot(result.trace)
    if technicals:
        plot(build_technical_snapshot_figure(technicals))
        st.caption(f"Daily indicators as of {technicals.as_of}.")

    rows = build_grounded_evidence(result.trace)
    if rows:
        st.subheader("Figures and sources", anchor=False)
        figures_table(rows)

    if result.activity or result.trace_id or result.trace:
        with st.expander("Activity"):
            for message in result.activity:
                st.text(message)
            if result.trace_id:
                st.caption(f"Trace ID · {result.trace_id}")
            if result.trace:
                st.json(result.trace, expanded=False)


st.set_page_config(page_title="AI Investment Copilot", layout="wide")
st.html(STYLE_PATH)
pending_question = st.session_state.pop("pending_question", None)
if pending_question:
    st.session_state.analysis = Analysis(pending_question)
result = st.session_state.get("analysis")

with st.container(key="masthead", horizontal=True, vertical_alignment="center"):
    st.markdown("AI Investment Copilot", width="stretch")
    if result:
        st.button("New question", type="tertiary", on_click=return_to_editor, args=("",))
    with st.popover("Session", type="tertiary"):
        session_id = st.text_input("Session ID", value="demo-session")
        st.caption("Questions with the same ID are grouped in your history.")

if result:
    st.html(f'<h1 class="result-question">{escape(result.question)}</h1>')
    if pending_question:
        run_analysis(result, session_id)
    show_analysis(result)
else:
    question_editor()

with st.container(key="footnote"):
    st.caption("For investment research only.")
