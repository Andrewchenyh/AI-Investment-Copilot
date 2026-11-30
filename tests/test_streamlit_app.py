import json
from pathlib import Path

import requests
from streamlit.testing.v1 import AppTest


APP = Path(__file__).resolve().parents[1] / "apps" / "streamlit_app.py"


def button(page, label):
    return next(widget for widget in page.button if widget.label == label)


def test_custom_question_keeps_its_answer_across_reruns(mocker):
    post = mocker.patch("requests.post")
    response = post.return_value.__enter__.return_value
    answer = (
        "## Prices\n\n- **Latest close** $149.69 versus a 20-day SMA of $166.57.\n"
        "- The previous close was \\$150.00.\n\n"
        "Math $200 - 1 = 199$ and code `echo $166.57`."
    )
    final = {"trace_id": "test-run", "answer": answer, "trace": []}
    expected_markdown = answer.replace("$149.69", r"\$149.69").replace(
        "of $166.57", r"of \$166.57"
    )
    response.iter_lines.return_value = ["event: final_answer", f"data: {json.dumps(final)}", ""]

    page = AppTest.from_file(str(APP)).run()
    assert page.text_area[0].value == ""
    query = "Analyze NVDA's moving averages."
    page.text_area[0].input(query)
    button(page, "Analyze").click().run()
    assert post.call_args.kwargs["json"]["query"] == query
    assert any(item.value == expected_markdown for item in page.markdown)
    page.text_input[0].input("another-session").run()
    assert not page.exception
    assert any(item.value == expected_markdown for item in page.markdown)
    assert page.session_state.analysis.answer == answer
    post.assert_called_once()


def test_example_is_editable_after_a_failed_request(mocker):
    post = mocker.patch("requests.post", side_effect=requests.Timeout)
    page = AppTest.from_file(str(APP)).run()
    button(page, "Amazon $220 put").click().run()
    example = page.text_area[0].value
    assert "$220" in example and "AMZN" in example
    post.assert_not_called()
    button(page, "Analyze").click().run()
    assert "timed out" in page.error[0].value
    button(page, "Edit question").click().run()
    assert page.text_area[0].value == example
    post.assert_called_once()
