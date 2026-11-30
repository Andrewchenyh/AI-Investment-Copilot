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
    final = {"trace_id": "test-run", "answer": "Analysis finished.", "trace": []}
    response.iter_lines.return_value = ["event: final_answer", f"data: {json.dumps(final)}", ""]

    page = AppTest.from_file(str(APP)).run()
    assert page.text_area[0].value == ""
    query = "How volatile has MSFT been?"
    page.text_area[0].input(query)
    button(page, "Analyze").click().run()
    assert post.call_args.kwargs["json"]["query"] == query
    page.text_input[0].input("another-session").run()
    assert not page.exception
    assert any(item.value == final["answer"] for item in page.markdown)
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
